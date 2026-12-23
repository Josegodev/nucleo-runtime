"""
NUCLEO - AGENT RUNTIME (ORCHESTRATOR)

Motor central de ejecución de agentes.

Responsable de:
- Transformar una solicitud (AgentRequest) en un plan ejecutable
- Validar la ejecución mediante políticas (PolicyEngine)
- Resolver la herramienta adecuada (ToolRegistry)
- Ejecutar la acción correspondiente (Tool)
- Propagar el ExecutionContext a policy y tools
- Devolver una respuesta estructurada (AgentResponse)

Flujo:
AgentRequest
    → Planner (create_plan)
    → PolicyEngine (evaluate)
    → ToolRegistry (get tool)
    → Tool (run)
    → AgentResponse

Componentes:
- Planner: propone una acción candidata determinista
- ToolRegistry: mantiene catálogo de herramientas ejecutables
- PolicyEngine: controla permisos y seguridad
- Tools: implementaciones concretas de ejecución

Notas:
- Soporta modo 'dry_run' para simulación sin ejecución real
- Todas las acciones pasan por validación de políticas
- Diseñado para ser extensible (nuevas tools, nuevas policies)

Arquitectura:
Command Execution Pipeline con control de políticas.
"""

from pydantic import ValidationError

from app.schemas.approval import ApprovalResponse, ExecutionState
from app.schemas.context import ExecutionContext
from app.schemas.execution import PlannedAction
from app.schemas.requests import AgentMode, AgentRequest
from app.schemas.responses import (
    AgentResponse,
    ExecutionError,
    ExecutionErrorCode,
    ExecutionStatus,
)
from app.runtime.augmentation_service import (
    AugmentationResult,
    AugmentationService,
    serialize_tool_catalog,
)
from app.runtime.planner import Planner
from app.runtime.tracing import ExecutionStep, ExecutionTrace, InMemoryTracer, Tracer
from app.tools.registry import registry
from app.policies.engine import PolicyEngine
from app.policies.models import PolicyDecision, PolicyDecisionValue
from app.services.approval.approval_store import ApprovalProposalRecord, ApprovalStore

augmentation_service = AugmentationService()
tracer = InMemoryTracer()
approval_store = ApprovalStore()


class AgentRuntime:
    def __init__(
        self,
        runtime_planner: Planner | None = None,
        runtime_policy_engine: PolicyEngine | None = None,
        tool_registry=registry,
        runtime_tracer: Tracer | None = None,
        runtime_approval_store: ApprovalStore | None = None,
        runtime_augmentation_service: AugmentationService | None = None,
    ) -> None:
        using_default_planner = runtime_planner is None
        self._registry = tool_registry
        self._planner = Planner(tool_registry=self._registry) if using_default_planner else runtime_planner
        self._policy_engine = runtime_policy_engine or PolicyEngine(
            tool_registry=self._registry
        )
        self._tracer = runtime_tracer or tracer
        self._approval_store = runtime_approval_store or approval_store
        self._augmentation_service = (
            runtime_augmentation_service
            if runtime_augmentation_service is not None
            else augmentation_service if using_default_planner else None
        )

    def run(self, request: AgentRequest, context: ExecutionContext) -> AgentResponse:
        trace = self._safe_start_trace(context.request_id)
        trace_id = trace.trace_id
        try:
            augmentation_result = self._run_augmentation(request, context)
            plan = self._create_plan(request, augmentation_result)
            self._validate_planner_result(plan)
        except ValidationError as exc:
            self._safe_record_step(
                trace=trace,
                phase="planner",
                input={"user_input": request.user_input},
                output={},
                status="error",
                error=str(exc),
            )
            return self._error_response(
                status=ExecutionStatus.REJECTED,
                code=ExecutionErrorCode.TOOL_INPUT_INVALID,
                message=f"Planner rejected invalid action input: {exc}",
                trace_id=trace_id,
            )
        except Exception as exc:
            self._safe_record_step(
                trace=trace,
                phase="planner",
                input={"user_input": request.user_input},
                output={},
                status="error",
                error=str(exc),
            )
            return self._error_response(
                status=ExecutionStatus.ERROR,
                code=ExecutionErrorCode.PLANNER_INVALID_RESULT,
                message=f"Planner failed to produce a valid result: {exc}",
                trace_id=trace_id,
            )

        self._safe_record_step(
            trace=trace,
            phase="planner",
            input={"user_input": request.user_input},
            output=plan.model_dump(mode="json"),
            status="success",
        )

        if plan.status == "no_plan":
            return self._error_response(
                status=ExecutionStatus.REJECTED,
                code=ExecutionErrorCode.NO_PLAN,
                message=plan.reason,
                trace_id=trace_id,
                result=self._plan_metadata_result(plan),
            )

        tool_name = plan.tool_name
        tool_payload = plan.payload

        try:
            policy_decision = self._policy_engine.evaluate(
                tool_name=tool_name,
                payload=tool_payload,
                dry_run=request.dry_run,
                context=context,
            )
            policy_decision = self._validate_policy_result(policy_decision)
        except Exception as exc:
            self._safe_record_step(
                trace=trace,
                phase="policy",
                input={
                    "tool": tool_name,
                    "payload": tool_payload,
                    "dry_run": request.dry_run,
                },
                output={},
                status="error",
                error=str(exc),
            )
            return self._error_response(
                status=ExecutionStatus.ERROR,
                code=ExecutionErrorCode.POLICY_INVALID_RESULT,
                message=f"PolicyEngine failed to produce a valid result: {exc}",
                trace_id=trace_id,
            )

        self._safe_record_step(
            trace=trace,
            phase="policy",
            input={
                "tool": tool_name,
                "payload": tool_payload,
                "dry_run": request.dry_run,
                "context": {
                    "request_id": context.request_id,
                    "username": context.username,
                    "roles": context.roles,
                    "authenticated": context.authenticated,
                },
            },
            output=policy_decision.model_dump(mode="json"),
            status=(
                "denied"
                if policy_decision.decision == PolicyDecisionValue.DENY
                else "success"
            ),
            error=(
                policy_decision.reason
                if policy_decision.decision == PolicyDecisionValue.DENY
                else None
            ),
        )

        if policy_decision.decision == PolicyDecisionValue.DENY:
            return self._error_response(
                status=ExecutionStatus.REJECTED,
                code=ExecutionErrorCode.POLICY_DENIED,
                message=policy_decision.reason,
                trace_id=trace_id,
            )

        tool = self._registry.get(tool_name)
        self._safe_record_step(
            trace=trace,
            phase="registry",
            input={"tool": tool_name},
            output={
                "found": tool is not None,
                "tool": getattr(tool, "name", None),
            },
            status="success" if tool else "error",
            error=None if tool else f"Planner proposed unknown tool: {tool_name}",
        )
        if not tool:
            return self._error_response(
                status=ExecutionStatus.ERROR,
                code=ExecutionErrorCode.TOOL_NOT_FOUND,
                message=f"Planner proposed unknown tool: {tool_name}",
                trace_id=trace_id,
            )

        try:
            tool_payload = tool.validate_input(tool_payload)
        except Exception as exc:
            self._safe_record_step(
                trace=trace,
                phase="tool",
                input={
                    "tool": tool_name,
                    "payload": plan.payload,
                    "dry_run": request.dry_run,
                },
                output={},
                status="error",
                error=str(exc),
            )
            return self._error_response(
                status=ExecutionStatus.REJECTED,
                code=ExecutionErrorCode.TOOL_INPUT_INVALID,
                message=f"Tool input does not match contract: {exc}",
                trace_id=trace_id,
            )

        if request.dry_run:
            result = {
                "dry_run": True,
                "executed": False,
                "execution_allowed": False,
                "tool": tool_name,
                "payload": tool_payload,
            }
            result.update(plan.metadata)
            result["metadata"] = plan.metadata
            if self._should_persist_approval_proposal(request):
                try:
                    self._approval_store.save_proposal(
                        trace_id=trace_id,
                        owner_id=context.user_id,
                        user_input=request.user_input,
                        planned_action=plan,
                        policy_decision_initial=policy_decision,
                    )
                except (OSError, ValueError):
                    message = "Cannot store proposal. Check the trace ID and approval store."
                    self._safe_record_step(
                        trace=trace, phase="tool", input={"tool": tool_name},
                        output={}, status="error", error=message,
                    )
                    return self._error_response(
                        status=ExecutionStatus.ERROR,
                        code=ExecutionErrorCode.APPROVAL_STORE_ERROR,
                        message=message,
                        trace_id=trace_id,
                    )
                result["execution_state"] = ExecutionState.PROPOSED.value
            self._safe_record_step(
                trace=trace,
                phase="tool",
                input={"tool": tool_name, "payload": tool_payload, "dry_run": True},
                output={**result, "reason": "dry_run"},
                status="skipped",
            )
            return AgentResponse(
                status=ExecutionStatus.SUCCESS,
                result=result,
                trace_id=trace_id,
            )

        try:
            raw_result = tool.run(tool_payload, context=context)
        except Exception as exc:
            self._safe_record_step(
                trace=trace,
                phase="tool",
                input={"tool": tool_name, "payload": tool_payload, "dry_run": False},
                output={},
                status="error",
                error=str(exc),
            )
            return self._error_response(
                status=ExecutionStatus.ERROR,
                code=ExecutionErrorCode.TOOL_EXECUTION_FAILED,
                message=f"Tool execution failed: {exc}",
                trace_id=trace_id,
            )

        try:
            result = tool.validate_output(raw_result)
        except Exception as exc:
            self._safe_record_step(
                trace=trace,
                phase="tool",
                input={"tool": tool_name, "payload": tool_payload, "dry_run": False},
                output=raw_result if isinstance(raw_result, dict) else {},
                status="error",
                error=str(exc),
            )
            return self._error_response(
                status=ExecutionStatus.ERROR,
                code=ExecutionErrorCode.TOOL_OUTPUT_INVALID,
                message=f"Tool output does not match contract: {exc}",
                trace_id=trace_id,
            )

        tool_error = (
            str(result.get("message", "tool reported error"))
            if result.get("status") == "error"
            else None
        )
        self._safe_record_step(
            trace=trace,
            phase="tool",
            input={"tool": tool_name, "payload": tool_payload, "dry_run": False},
            output=result,
            status="error" if tool_error is not None else "success",
            error=tool_error,
        )

        if tool_error is not None:
            return self._error_response(
                status=ExecutionStatus.ERROR,
                code=ExecutionErrorCode.TOOL_REPORTED_ERROR,
                message=tool_error,
                trace_id=trace_id,
                result=result,
            )

        return AgentResponse(
            status=ExecutionStatus.SUCCESS,
            result=result,
            trace_id=trace_id,
        )

    def approve(
        self,
        trace_id: str,
        approved: bool,
        context: ExecutionContext,
    ) -> ApprovalResponse:
        try:
            record = self._approval_store.get(trace_id)
        except (ValueError, OSError):
            return ApprovalResponse(
                status="error", trace_id=trace_id, execution_state=ExecutionState.ERROR,
                executed=False, reason="cannot read or validate approval record",
            )
        if (
            record is None
            or not context.authenticated
            or record.owner_id != context.user_id
            or type(approved) is not bool
        ):
            return ApprovalResponse(
                status="error",
                trace_id=trace_id,
                execution_state=ExecutionState.ERROR,
                executed=False,
                reason="approval proposal not found",
            )

        if record.execution_state == ExecutionState.EXECUTED or (
            not approved and record.execution_state == ExecutionState.REJECTED
        ):
            return self._approval_response_from_record(record, status="success")

        try:
            approved_record, claimed = self._approval_store.transition_if_state(
                trace_id=trace_id,
                expected_state=ExecutionState.PROPOSED,
                expected_record=record,
                new_state=ExecutionState.APPROVED if approved else ExecutionState.REJECTED,
                approval_decision=approved,
                tool=record.proposed_tool,
                executed=False,
                reason="proposal approved by approver" if approved else "proposal rejected by approver",
            )
        except (OSError, ValueError):
            approved_record, claimed = None, False
        if approved_record is None:
            return ApprovalResponse(
                status="error",
                trace_id=trace_id,
                execution_state=ExecutionState.ERROR,
                executed=False,
                reason="cannot confirm or persist approval decision",
            )
        if not claimed:
            return self._approval_response_from_record(
                approved_record,
                status=(
                    "denied"
                    if approved_record.execution_state
                    in {ExecutionState.REJECTED, ExecutionState.DENIED}
                    else "error"
                ),
                reason=approved_record.reason or "approval proposal is not executable",
            )
        if not approved:
            return self._approval_response_from_record(approved_record, status="success")

        try:
            plan = PlannedAction.model_validate(approved_record.planned_action)
            self._validate_planner_result(plan)
        except Exception as exc:
            return self._finish_approval(
                record=approved_record,
                new_state=ExecutionState.ERROR,
                executed=False,
                reason=f"persisted proposal is invalid: {exc}",
            )

        tool_name = plan.tool_name
        tool_payload = plan.payload

        try:
            policy_decision = self._policy_engine.evaluate(
                tool_name=tool_name,
                payload=tool_payload,
                dry_run=False,
                context=context,
            )
            policy_decision = self._validate_policy_result(policy_decision)
        except Exception as exc:
            return self._finish_approval(
                record=approved_record,
                new_state=ExecutionState.ERROR,
                executed=False,
                reason=f"PolicyEngine failed during approval: {exc}",
            )

        policy_payload = policy_decision.model_dump(mode="json")
        if policy_decision.decision == PolicyDecisionValue.DENY:
            return self._finish_approval(
                record=approved_record,
                new_state=ExecutionState.DENIED,
                policy_decision_on_execution=policy_payload,
                executed=False,
                reason=policy_decision.reason,
            )

        tool = self._registry.get(tool_name)
        if not tool:
            return self._finish_approval(
                record=approved_record,
                new_state=ExecutionState.ERROR,
                policy_decision_on_execution=policy_payload,
                executed=False,
                reason=f"approved proposal references unknown tool: {tool_name}",
            )

        try:
            validated_payload = tool.validate_input(tool_payload)
        except Exception as exc:
            return self._finish_approval(
                record=approved_record,
                new_state=ExecutionState.ERROR,
                policy_decision_on_execution=policy_payload,
                executed=False,
                reason=f"Tool input does not match contract: {exc}",
            )

        try:
            raw_result = tool.run(validated_payload, context=context)
            result = tool.validate_output(raw_result)
        except Exception as exc:
            return self._finish_approval(
                record=approved_record,
                new_state=ExecutionState.ERROR,
                policy_decision_on_execution=policy_payload,
                executed=True,
                reason=f"Tool execution failed during approval: {exc}",
            )

        if result.get("status") == "error":
            return self._finish_approval(
                record=approved_record,
                new_state=ExecutionState.ERROR,
                policy_decision_on_execution=policy_payload,
                executed=True,
                result=result,
                reason=str(result.get("message", "tool reported error")),
            )

        return self._finish_approval(
            record=approved_record,
            new_state=ExecutionState.EXECUTED,
            policy_decision_on_execution=policy_payload,
            executed=True,
            result=result,
            reason=None,
        )

    def _finish_approval(
        self,
        *,
        record: ApprovalProposalRecord,
        new_state: ExecutionState,
        executed: bool,
        reason: str | None,
        policy_decision_on_execution: dict | None = None,
        result: dict | None = None,
    ) -> ApprovalResponse:
        try:
            updated, saved = self._approval_store.transition_if_state(
                trace_id=record.trace_id,
                expected_state=ExecutionState.APPROVED,
                expected_record=record,
                new_state=new_state,
                approval_decision=True,
                policy_decision_on_execution=policy_decision_on_execution,
                tool=record.proposed_tool,
                executed=executed,
                result=result,
                reason=reason,
            )
        except (OSError, ValueError):
            updated, saved = None, False
        if not saved or updated is None:
            return ApprovalResponse(
                status="error",
                trace_id=record.trace_id,
                execution_state=ExecutionState.ERROR,
                tool=record.proposed_tool,
                executed=executed,
                reason=(
                    "tool invocation attempted but outcome not saved; check before retrying"
                    if executed else "cannot persist approval outcome"
                ),
            )

        status = {
            ExecutionState.EXECUTED: "success",
            ExecutionState.DENIED: "denied",
            ExecutionState.ERROR: "error",
        }[new_state]
        return self._approval_response_from_record(updated, status=status)

    def _validate_planner_result(self, plan: PlannedAction) -> None:
        if not isinstance(plan, PlannedAction):
            raise TypeError("Planner must return PlannedAction")

    def _run_augmentation(
        self,
        request: AgentRequest,
        context: ExecutionContext,
    ) -> AugmentationResult | None:
        if not self._should_attempt_augmentation(request):
            return None

        if self._augmentation_service is None:
            return None

        tool_catalog = serialize_tool_catalog(self._registry)
        return self._augmentation_service.run(
            request=request,
            context=context,
            tool_catalog=tool_catalog,
        )

    def _create_plan(
        self,
        request: AgentRequest,
        augmentation_result: AugmentationResult | None,
    ) -> PlannedAction:
        if augmentation_result is None:
            return self._planner.create_plan(request)

        create_plan = self._planner.create_plan
        if "augmentation_result" not in create_plan.__annotations__:
            return create_plan(request)

        return create_plan(request, augmentation_result=augmentation_result)

    def _validate_policy_result(self, decision: PolicyDecision) -> PolicyDecision:
        if not isinstance(decision, PolicyDecision):
            raise TypeError("PolicyEngine must return PolicyDecision")
        # A previously validated instance can still have a mutated validated_fields list.
        return PolicyDecision.model_validate(decision.model_dump(mode="python", warnings="error"))

    def _error_response(
        self,
        status: ExecutionStatus,
        code: ExecutionErrorCode,
        message: str,
        trace_id: str,
        result: dict | None = None,
    ) -> AgentResponse:
        return AgentResponse(
            status=status,
            result=result,
            errors=[ExecutionError(code=code, message=message)],
            trace_id=trace_id,
        )

    @staticmethod
    def _plan_metadata_result(plan: PlannedAction) -> dict | None:
        if not plan.metadata:
            return None
        return {
            **plan.metadata,
            "metadata": plan.metadata,
        }

    def _safe_start_trace(self, request_id: str | None) -> ExecutionTrace:
        try:
            return self._tracer.start_trace(request_id=request_id)
        except Exception:
            return ExecutionTrace(
                trace_id=f"trace-{request_id or 'unavailable'}",
                request_id=request_id,
            )

    def _safe_record_step(
        self,
        trace: ExecutionTrace | None,
        phase: str,
        input: dict,
        output: dict,
        status: str,
        error: str | None = None,
    ) -> None:
        if trace is None:
            return

        try:
            step = ExecutionStep(
                step_id="",
                phase=phase,
                input=input,
                output=output,
                status=status,
                error=error,
                timestamp="",
            )
            self._tracer.record_step(
                trace=trace,
                step=step,
            )
        except Exception:
            return

    @staticmethod
    def _should_persist_approval_proposal(request: AgentRequest) -> bool:
        return (
            request.options is not None
            and request.agent_mode == AgentMode.PROPOSAL_ONLY
            and request.dry_run
        )

    @staticmethod
    def _should_attempt_augmentation(request: AgentRequest) -> bool:
        return (
            request.options is not None
            and request.agent_mode == AgentMode.PROPOSAL_ONLY
        )

    @staticmethod
    def _approval_response_from_record(
        record,
        status: str,
        reason: str | None = None,
    ) -> ApprovalResponse:
        executed = record.execution_state == ExecutionState.EXECUTED
        if record.transitions:
            executed = record.transitions[-1].executed

        return ApprovalResponse(
            status=status,
            trace_id=record.trace_id,
            execution_state=record.execution_state,
            tool=record.proposed_tool,
            executed=executed,
            result=record.result,
            reason=reason if reason is not None else record.reason,
        )
