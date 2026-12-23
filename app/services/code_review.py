"""Supervised, single-file review of an existing, approved inventory."""

from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from difflib import unified_diff
from hashlib import sha256
import json
from threading import Lock
from time import monotonic
from uuid import uuid4

from pydantic import BaseModel, ConfigDict, Field

from app.adapters.code_review import CodeReviewError, review_code
from app.policies.engine import PolicyEngine
from app.policies.models import PolicyDecision, PolicyDecisionValue
from app.services.inventory import Inventory, InventoryError, TTL_SECONDS
from app.tools.local.source_files import apply_source, check_edit, is_editable, read_source


class ReviewRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, str_strip_whitespace=False)

    inventory_id: str = Field(min_length=36, max_length=36)
    path: str = Field(min_length=1, max_length=512)
    model: str = Field(min_length=1, max_length=256, pattern=r"^[a-zA-Z0-9._:/-]+$")
    instruction: str = Field(min_length=1, max_length=1000)
    propose: bool


@dataclass
class Review:
    owner: tuple
    signature: str
    view: dict
    deadline: float = 0
    original: str = ""
    edited: str = ""


_ERRORS = {
    "source_sensitive": "El archivo contiene posibles credenciales y queda protegido.",
    "source_changed": "El archivo cambió. Vuelve a analizarlo antes de aplicar.",
    "source_too_large": "El archivo supera el límite de 32 KiB.",
    "source_encoding": "Se requiere código Python UTF-8 sin controles ocultos.",
    "edit_unchanged": "El modelo no propuso cambios.",
    "edit_too_large": "El cambio supera el límite. Pide una modificación más pequeña.",
    "edit_newlines": "La propuesta altera los saltos de línea del archivo.",
    "edit_syntax": "La propuesta contiene errores de sintaxis. El archivo sigue intacto.",
    "edit_not_allowed": "Este archivo no admite edición.",
    "backup_failed": "No se pudo crear la copia de recuperación. Se detuvo la escritura.",
    "write_failed": "No se pudo reemplazar el archivo.",
    "path_not_allowed": "Selecciona un archivo Python permitido de app o tests.",
}


class CodeReview:
    def __init__(self, inventory: Inventory, editing_enabled: bool):
        self.inventory = inventory
        self.policy = PolicyEngine(tool_registry=inventory.tools)
        self.editing_enabled = editing_enabled
        self.directory = inventory.store.approvals_dir
        self.jobs: dict[str, Review] = {}
        self.lock = Lock()

    @staticmethod
    def _owner(context, session):
        return context.user_id, context.api_key_name, session, tuple(sorted(context.roles))

    def _authorize(self, context, session, request_id, path, edit):
        identity, depth = self.inventory.source_scope(context, session, request_id, path)
        decision = self.policy.evaluate_source(
            context=context,
            depth=depth,
            edit=edit,
            editing_enabled=self.editing_enabled,
            editable=is_editable(path),
        )
        decision = PolicyDecision.model_validate(decision.model_dump(mode="python", warnings="error"))
        if decision.decision != PolicyDecisionValue.ALLOW:
            raise PermissionError(decision.reason)
        return identity

    def _record(self, job, state, reason, **changes):
        view = {**job.view, **changes, "state": state, "reason": reason}
        event = {k: v for k, v in view.items() if k not in ("analysis", "diff")}
        event["user_id"] = job.owner[0]
        event["at"] = datetime.now(timezone.utc).isoformat()
        if job.edited:
            event["before"] = sha256(job.original.encode()).hexdigest()
            event["after"] = sha256(job.edited.encode()).hexdigest()
        try:
            path = self.directory / (view["trace_id"] + ".code.jsonl")
            with path.open("a", encoding="utf-8") as stream:
                stream.write(json.dumps(event, ensure_ascii=False) + "\n")
        except OSError:
            if state == "APPLIED":
                view["reason"] = "Cambio aplicado. No se pudo registrar el evento final. Conserva la copia."
            else:
                view.update(state="ERROR", reason="No se pudo guardar la traza. Operación detenida.")
        if view["state"] not in {"PROPOSED", "APPLYING"}:
            job.original = job.edited = ""
        job.view = view
        return view

    def _failure(self, job, exc):
        if isinstance(exc, InventoryError):
            return self._record(
                job, "DENIED", "Revisa la sesión y selecciona un archivo del inventario aprobado."
            )
        if isinstance(exc, PermissionError):
            return self._record(job, "DENIED", str(exc))
        if isinstance(exc, CodeReviewError):
            return self._record(job, "ERROR", str(exc))
        code = str(exc)
        return self._record(
            job,
            "CONFLICT" if code == "source_changed" else "ERROR",
            _ERRORS.get(code, "No se pudo validar la operación sobre el archivo."),
        )

    def _lookup(self, context, session, request_id):
        job = self.jobs.get(request_id)
        if not job or job.owner != self._owner(context, session):
            raise InventoryError("unknown_request")
        if job.view["state"] == "PROPOSED" and monotonic() >= job.deadline:
            self._record(job, "EXPIRED", "La propuesta ha caducado. Solicita otra.")
        return job

    def status(self, context, session, request_id):
        with self.lock:
            return self._lookup(context, session, request_id).view

    def prepare(self, context, session, request_id, request: ReviewRequest):
        signature = sha256(request.model_dump_json().encode()).hexdigest()
        with self.lock:
            if request_id in self.jobs:
                job = self._lookup(context, session, request_id)
                if job.signature != signature:
                    raise InventoryError("request_conflict")
                return job.view
            if len(self.jobs) >= 128:
                raise InventoryError("capacity")
            job = Review(
                self._owner(context, session),
                signature,
                {
                    "version": "code.v1",
                    "request_id": request_id,
                    "inventory_id": request.inventory_id,
                    "trace_id": f"trace-{uuid4()}",
                    "path": request.path,
                    "model": request.model,
                    "analysis": "",
                    "diff": "",
                    "expires_at": None,
                    "backup": None,
                },
            )
            try:
                identity = self._authorize(
                    context, session, request.inventory_id, request.path, request.propose
                )
                source = read_source(self.inventory.tool, identity, request.path)
            except (InventoryError, ValueError, PermissionError) as exc:
                self.jobs[request_id] = job
                return self._failure(job, exc)
            self.jobs[request_id] = job
            if self._record(job, "ANALYZING", "Analizando con Ollama local.")["state"] != "ANALYZING":
                return job.view

        # No model call runs inside a lock. It receives data and has no filesystem or approval API.
        try:
            analysis, edited = review_code(
                request.path, source, request.instruction, request.model, request.propose
            )
            if request.propose:
                if not edited:
                    raise ValueError("edit_empty")
                check_edit(request.path, source, edited)
                diff = "\n".join(
                    unified_diff(
                        source.splitlines(),
                        edited.splitlines(),
                        fromfile="a/" + request.path,
                        tofile="b/" + request.path,
                        lineterm="",
                    )
                )
                if not diff or len(diff.encode()) > 49152:
                    raise ValueError("edit_too_large")
            with self.lock:
                if read_source(self.inventory.tool, identity, request.path) != source:
                    raise ValueError("source_changed")
                if not request.propose:
                    return self._record(
                        job, "ANALYZED", "Análisis terminado. Archivo sin cambios.", analysis=analysis
                    )
                job.original, job.edited = source, edited
                job.deadline = monotonic() + TTL_SECONDS
                expires = datetime.now(timezone.utc) + timedelta(seconds=TTL_SECONDS)
                return self._record(
                    job,
                    "PROPOSED",
                    "Revisa el cambio antes de aplicarlo.",
                    diff=diff,
                    analysis=analysis,
                    expires_at=expires.isoformat(),
                )
        except (CodeReviewError, ValueError, PermissionError) as exc:
            with self.lock:
                return self._failure(job, exc)

    def decide(self, context, session, request_id, decision):
        # Serialize checks and the atomic replacement across all reviews in this process.
        with self.lock:
            job = self._lookup(context, session, request_id)
            view = job.view
            if view["trace_id"] != decision.trace_id:
                raise InventoryError("request_conflict")
            if view["state"] != "PROPOSED":
                return view
            if not decision.approved:
                return self._record(job, "REJECTED", "Propuesta descartada. Archivo sin cambios.")
            try:
                identity = self._authorize(context, session, view["inventory_id"], view["path"], True)
                backup = self.directory / (decision.trace_id + ".original")
                if (
                    self._record(job, "APPLYING", "Cambio confirmado. Comprobando el archivo.")["state"]
                    != "APPLYING"
                ):
                    return job.view
                apply_source(self.inventory.tool, identity, view["path"], job.original, job.edited, backup)
                return self._record(
                    job, "APPLIED", "Cambio guardado. Reinicia NUCLEO para cargarlo.", backup=str(backup)
                )
            except (InventoryError, ValueError, PermissionError) as exc:
                return self._failure(job, exc)
