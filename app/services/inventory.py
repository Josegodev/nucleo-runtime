"""Una propuesta guiada y vinculada al escritorio. Solo AgentRuntime ejecuta."""

from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
from threading import Lock
from time import monotonic
from uuid import uuid4

from app.runtime.orchestrator import AgentRuntime
from app.runtime.planner import Planner
from app.schemas.approval import ApprovalRequest, ExecutionState
from app.schemas.context import ExecutionContext
from app.schemas.requests import AgentRequest, AgentRunOptions, AgentBackend
from app.services.agent_service import AgentService
from app.services.approval.approval_store import ApprovalStore
from app.tools.local.project_inventory_tool import ProjectInventoryTool
from app.tools.registry import ToolRegistry, registry

VERSION = "inventory.v1"
TTL_SECONDS = 300


class InventoryError(Exception):
    """Only these public codes cross the HTTP boundary."""


@dataclass
class Proposal:
    owner: tuple
    roles: tuple
    identity: tuple[int, int]
    deadline: float
    view: dict


class Inventory:
    def __init__(self, state_dir: Path, tools: ToolRegistry = registry):
        self.tools = tools
        self.tool = tools.get(ProjectInventoryTool.name)
        if not isinstance(self.tool, ProjectInventoryTool):
            raise InventoryError("resource_unavailable")
        state_dir = state_dir.resolve()
        if state_dir.is_relative_to(self.tool.project_root.resolve()):
            raise InventoryError("resource_unavailable")
        directory = state_dir / str(uuid4())
        directory.mkdir(mode=0o700, parents=True)
        self.store = ApprovalStore(directory, session_only=True)
        # An explicit deterministic planner disables the runtime's default
        # augmentation service. Keep proposal_only for the real approval gate.
        self.service = AgentService(
            AgentRuntime(
                runtime_planner=Planner(tool_registry=tools),
                tool_registry=tools,
                runtime_approval_store=self.store,
            )
        )
        self.proposals: dict[str, Proposal] = {}
        self.lock = Lock()

    def _resource(self):
        if self.tools.get(self.tool.name) is not self.tool or not self.tool.read_only:
            raise InventoryError("resource_unavailable")
        try:
            identity = self.tool.root_identity()
        except OSError:
            raise InventoryError("resource_unavailable") from None
        return identity, {
            "version": VERSION,
            "tool": self.tool.name,
            "resource": "NUCLEO",
            "root": str(self.tool.project_root),
            "limits": self.tool.limits(),
            "ttl_seconds": TTL_SECONDS,
        }

    def capabilities(self):
        return self._resource()[1]

    @staticmethod
    def _owner(context, session):
        return context.user_id, context.api_key_name, session

    def _record(self, proposal, state, reason, *, metrics=None, **updates):
        # Replace the complete public snapshot, so a concurrent reader never
        # sees a half-written result. The session identifier stays in memory.
        view = {**proposal.view, "state": state, "reason": reason, **updates}
        event = {k: v for k, v in view.items() if k != "result"}
        event["user_id"] = proposal.owner[0]
        if metrics is not None:
            event["tool"] = view["tool"]
            event["duration_ms"] = metrics["duration_ms"]
        event["at"] = datetime.now(timezone.utc).isoformat()
        if view["result"] is not None:
            event["summary"] = {k: v for k, v in view["result"].items() if k != "files"}
        path = self.store.approvals_dir / (view["trace_id"] + ".events.jsonl")
        try:
            with path.open("a", encoding="utf-8") as stream:
                stream.write(json.dumps(event, ensure_ascii=False) + "\n")
        except OSError:
            # Fail closed before approval. After a read, never imply that the
            # tool did not run just because logging the outcome failed.
            view = {
                **view,
                "state": "ERROR",
                "result": None,
                "reason": "Fallo de auditoría. Comprueba la traza antes de continuar.",
            }
        proposal.view = view
        return view

    def prepare(self, context: ExecutionContext, session: str, request_id: str, depth: int):
        with self.lock:
            if request_id in self.proposals:
                proposal = self._lookup(context, session, request_id)
                if depth != proposal.view["max_depth"]:
                    raise InventoryError("request_conflict")
                return proposal.view
            if len(self.proposals) >= 256:
                # Do not evict an idempotency key and silently reuse it.
                raise InventoryError("capacity")
            identity, scope = self._resource()
            request = AgentRequest(
                tool=self.tool.name,
                payload={"max_depth": depth},
                options=AgentRunOptions(backend=AgentBackend.LOCAL),
            )
            response = self.service.run(request, context)
            expires = datetime.now(timezone.utc) + timedelta(seconds=TTL_SECONDS)
            view = {
                **scope,
                "request_id": request_id,
                "trace_id": response.trace_id,
                "max_depth": depth,
                "revision": VERSION,
                "approval_required": True,
                "expires_at": expires.isoformat(),
                "policy": "unknown",
                "result": None,
            }
            proposal = Proposal(
                self._owner(context, session),
                tuple(sorted(context.roles)),
                identity,
                monotonic() + TTL_SECONDS,
                view,
            )
            self.proposals[request_id] = proposal
            if response.status == "rejected":
                return self._record(proposal, "DENIED", "La política denegó el inventario.", policy="deny")
            result = response.result or {}
            if (
                response.status != "success"
                or result.get("executed") is not False
                or result.get("execution_state") != "PROPOSED"
                or result.get("tool") != self.tool.name
                or result.get("payload") != request.payload
            ):
                return self._record(proposal, "ERROR", "No se pudo validar la propuesta.")
            return self._record(
                proposal, "PROPOSED", "La política permite el inventario de solo lectura.", policy="allow"
            )

    def _lookup(self, context, session, request_id):
        proposal = self.proposals.get(request_id)
        if proposal is None or proposal.owner != self._owner(context, session):
            raise InventoryError("unknown_request")
        view = proposal.view
        if view["state"] != "PROPOSED":
            return proposal
        if monotonic() >= proposal.deadline:
            self._record(proposal, "EXPIRED", "La propuesta ha caducado. Prepara otra.")
        elif proposal.roles != tuple(sorted(context.roles)) or view["revision"] != VERSION:
            self._record(proposal, "DENIED", "Han cambiado los permisos o la revisión.", policy="deny")
        return proposal

    def source_scope(self, context, session, request_id, path):
        """Only files actually returned to the current principal can be reviewed."""
        with self.lock:
            proposal = self._lookup(context, session, request_id)
            view = proposal.view
            if (view["state"] != "EXECUTED" or tuple(sorted(context.roles)) != proposal.roles
                    or not any(item["path"] == path for item in view["result"]["files"])):
                raise InventoryError("invalid_request")
            identity, scope = self._resource()
            if identity != proposal.identity or any(scope[k] != view[k] for k in scope):
                raise InventoryError("request_conflict")
            return identity, view["max_depth"]

    def status(self, context, session, request_id):
        with self.lock:
            return self._lookup(context, session, request_id).view

    def decide(self, context, session, request_id, decision: ApprovalRequest):
        with self.lock:
            proposal = self._lookup(context, session, request_id)
            view = proposal.view
            if view["trace_id"] != decision.trace_id:
                raise InventoryError("request_conflict")
            if view["state"] != "PROPOSED":
                return view
            try:
                record = self.store.get(decision.trace_id)
                if (
                    not record
                    or record.execution_state != ExecutionState.PROPOSED
                    or record.trace_id != decision.trace_id
                    or record.proposed_tool != self.tool.name
                    or record.arguments != {"max_depth": view["max_depth"]}
                    or record.planned_action.get("tool_name") != self.tool.name
                    or record.planned_action.get("payload") != record.arguments
                    or record.policy_decision_initial.get("decision") != "allow"
                ):
                    raise InventoryError("invalid_proposal")
                if decision.approved:
                    identity, scope = self._resource()
                    if identity != proposal.identity or any(scope[k] != view[k] for k in scope):
                        raise InventoryError("invalid_proposal")
            except (InventoryError, OSError, ValueError):
                return self._record(proposal, "ERROR", "Cambió la propuesta o la raíz. Prepara otra.")
            if not decision.approved:
                response = self.service.approve(decision, context)
                if response.execution_state != ExecutionState.REJECTED:
                    return self._record(proposal, "ERROR", "No se pudo confirmar el descarte.")
                return self._record(proposal, "REJECTED", "Propuesta descartada.")
            claimed = self._record(
                proposal, "APPROVED", "Confirmación recibida. Verificando permisos y lectura."
            )
            if claimed["state"] != "APPROVED":
                return claimed

        # A concurrent GET can observe APPROVED. The store also atomically
        # claims PROPOSED before rechecking the policy and executing the tool.
        try:
            with self.tool.observe(proposal.identity) as stats:
                response = self.service.approve(decision, context)
            if response.execution_state == ExecutionState.DENIED:
                return self._record(
                    proposal, "DENIED", "La política actual denegó la lectura.", policy="deny"
                )
            result = response.result
            if (
                response.execution_state != ExecutionState.EXECUTED
                or not response.executed
                or response.tool != self.tool.name
                or result.get("status") != "ok"
                or result.get("project_root") != view["root"]
                or result.get("max_depth") != view["max_depth"]
                or len(result["files"]) > stats["scanned"]
                or result["truncated"] != (stats["limit_reason"] is not None)
            ):
                return self._record(
                    proposal, "ERROR", "La lectura falló o su resultado no es válido.", metrics=stats
                )
            inventory = {
                **stats,
                "files": result["files"],
                "count": len(result["files"]),
                "truncated": result["truncated"],
            }
            return self._record(proposal, "EXECUTED", "Lectura completada.", result=inventory)
        except (OSError, ValueError, KeyError, TypeError):
            return self._record(proposal, "ERROR", "No se pudo validar o registrar el resultado.")
