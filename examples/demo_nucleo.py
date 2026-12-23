"""Run four offline checks with python -m examples.demo_nucleo."""

import json
import sys
from tempfile import TemporaryDirectory
from unittest.mock import Mock, patch

from app.policies.models import PolicyDecisionValue, PolicyValidatedField
from app.runtime.augmentation_service import AugmentationService
from app.runtime.orchestrator import AgentRuntime
from app.runtime.tracing import InMemoryTracer
from app.schemas.approval import ExecutionState
from app.schemas.context import ExecutionContext
from app.schemas.requests import AgentBackend, AgentMode, AgentRequest, AgentRunOptions
from app.schemas.responses import ExecutionErrorCode, ExecutionStatus
from app.services.approval.approval_store import ApprovalStore
from app.tools.local.echo_tool import EchoTool
from app.tools.local.system_info_tool import SystemInfoTool
from app.tools.registry import ToolRegistry


def check(condition: bool, message: str) -> None:
    # Keep every check active even when Python runs with -O.
    if not condition:
        raise AssertionError(message)


def user(request_id: str, role: str = "reader") -> ExecutionContext:
    return ExecutionContext(user_id="demo-1", username="demo", roles=[role], request_id=request_id)


def request(goal: str) -> AgentRequest:
    # Proposal mode must enforce a dry run even if a caller requests execution.
    return AgentRequest(
        user_input=goal,
        options=AgentRunOptions(
            backend=AgentBackend.LOCAL, agent_mode=AgentMode.PROPOSAL_ONLY, dry_run=False
        ),
    )


def proposal(intent: str, action: str, **arguments: str) -> str:
    return json.dumps(
        {
            "intent": intent,
            "suggested_action": action,
            "arguments": arguments,
            "confidence": 0.95,
        }
    )


def run_demo(store: ApprovalStore) -> None:
    provider = Mock(
        side_effect=[
            proposal("Echo message", "echo", message="hola"),
            proposal("Echo message", "echo", text="hola"),
            proposal("Describe the host", "system_info"),
        ]
    )
    augmentation = AugmentationService(proposal_provider=provider)
    registry = ToolRegistry()
    echo, system = EchoTool(), SystemInfoTool()
    registry.register(echo)
    registry.register(system)
    # AgentRuntime builds the real Planner and PolicyEngine against this registry.
    runtime = AgentRuntime(
        tool_registry=registry,
        runtime_augmentation_service=augmentation,
        runtime_approval_store=store,
        runtime_tracer=InMemoryTracer(),
    )

    with (
        patch.object(echo, "run", wraps=echo.run) as echo_calls,
        patch.object(
            system, "run", side_effect=AssertionError("Unexpected host access")
        ) as host_calls,
    ):
        # A and B use the same goal. No deterministic rule matches this text.
        goal = "Please repeat hola"
        invalid = runtime.run(request(goal), user("proposal-a"))
        audit = augmentation.audit_records[-1]
        check(
            json.loads(audit.raw_output)["arguments"] == {"message": "hola"}, "Invalid JSON for A"
        )
        check(
            not audit.accepted and "tool contract" in audit.reason, "Expected a contract rejection"
        )
        check(provider.call_count == 1, "Expected one model call for A")
        check(invalid.status == ExecutionStatus.REJECTED, "Invalid proposal accepted")
        check(invalid.errors[0].code == ExecutionErrorCode.NO_PLAN, "Unexpected fallback action")
        check(invalid.result["fallback_used"] is True, "Missing deterministic fallback")
        check(store.get(invalid.trace_id) is None, "Invalid proposal persisted")
        check(not echo_calls.called and not host_calls.called, "Tool ran during fallback")
        print("[PASS] A | Valid JSON, invalid echo field 'message'. Fallback found no action.")

        valid = runtime.run(request(goal), user("proposal-b"))
        audit = augmentation.audit_records[-1]
        check(json.loads(audit.raw_output)["arguments"] == {"text": "hola"}, "Invalid JSON for B")
        check(audit.accepted and valid.status == ExecutionStatus.SUCCESS, "Valid proposal rejected")
        check(valid.result["fallback_used"] is False, "Unexpected fallback")
        check(valid.result["dry_run"] and not valid.result["executed"], "Expected a dry run")
        record = store.get(valid.trace_id)
        check(
            record is not None and record.execution_state == ExecutionState.PROPOSED,
            "Proposal missing",
        )
        check(
            record.proposed_tool == "echo" and record.arguments == {"text": "hola"},
            "Wrong proposal",
        )
        check(not echo_calls.called and not host_calls.called, "Tool ran during proposal")
        check(provider.call_count == 2, "Expected one model call per proposal")
        print("[PASS] B | Valid JSON, required field 'text'. PROPOSED with zero tool calls.")

        first = runtime.approve(valid.trace_id, approved=True, context=user("approval"))
        check(
            first.status == "success" and first.execution_state == ExecutionState.EXECUTED,
            "Approval failed",
        )
        check(first.executed and echo_calls.call_count == 1, "Expected one real echo call")
        check(first.result["echo"] == {"text": "hola"}, "Incorrect echo output")
        saved = store.get(valid.trace_id)
        check(
            saved.execution_state == ExecutionState.EXECUTED and saved.result == first.result,
            "Result missing",
        )
        retry = runtime.approve(valid.trace_id, approved=True, context=user("retry"))
        check(
            retry.status == "success" and retry.execution_state == ExecutionState.EXECUTED,
            "Retry failed",
        )
        check(retry.result == saved.result, "Stored result was not replayed")
        check(store.get(valid.trace_id) == saved, "Retry changed the approval record")
        check(echo_calls.call_count == 1 and not host_calls.called, "Retry ran a tool")
        check(provider.call_count == 2, "Approval called the model")
        print("[PASS] Sequential retry | Replayed 'hola' after one echo call. No new model calls.")

        admin = runtime.run(request("Describe this host"), user("privileged", role="admin"))
        record = store.get(admin.trace_id)
        check(
            admin.status == ExecutionStatus.SUCCESS and record is not None, "Admin proposal missing"
        )
        check(record.execution_state == ExecutionState.PROPOSED, "Admin proposal was not pending")
        check(record.proposed_tool == "system_info", "Wrong admin tool")
        check(
            record.policy_decision_initial["decision"] == PolicyDecisionValue.ALLOW, "Admin denied"
        )
        check(provider.call_count == 3 and not host_calls.called, "Expected a fresh proposal only")

        denied = runtime.approve(admin.trace_id, approved=True, context=user("demoted"))
        check(denied.status == "denied" and not denied.executed, "Expected a denial")
        record = store.get(admin.trace_id)
        check(
            record.execution_state == denied.execution_state == ExecutionState.DENIED,
            "Denial missing",
        )
        policy = record.transitions[-1].policy_decision_on_execution
        check(policy["decision"] == PolicyDecisionValue.DENY, "Missing updated policy decision")
        check(PolicyValidatedField.ROLE in policy["validated_fields"], "Role was not rechecked")
        check(not host_calls.called and echo_calls.call_count == 1, "Unexpected tool execution")
        check(provider.call_count == 3, "Permission check called the model")
        print("[PASS] Admin to reader | DENIED at approval. No system_info or new model calls.")


def main() -> int:
    print(
        "NUCLEO | Controlled AI Execution Demo\nOffline run with simulated model responses\n",
        flush=True,
    )
    try:
        with TemporaryDirectory() as directory:
            run_demo(ApprovalStore(directory))
    except Exception as exc:
        print(f"[FAIL] {type(exc).__name__}: {exc}", file=sys.stderr)
        return 1
    print("\n4/4 scenarios passed")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
