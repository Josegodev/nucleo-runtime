"""Adaptador local de inventario v1. Se monta solo por configuración explícita."""

import os
from pathlib import Path
from threading import Lock
from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import JSONResponse
from pydantic import ValidationError

from app.api.deps.auth import get_execution_context
from app.schemas.approval import ApprovalRequest
from app.schemas.artifacts import ProjectInventoryPayload
from app.schemas.context import ExecutionContext
from app.services.inventory import Inventory, InventoryError


class Preparation(ProjectInventoryPayload):
    resource: Literal["NUCLEO"]


_instance = None
_init_lock = Lock()
_ERRORS = {
    "unknown_request": (404, "Solicitud desconocida o de otra sesión."),
    "request_conflict": (409, "La referencia no coincide con la propuesta."),
    "resource_unavailable": (503, "Raíz o registro de aprobaciones no disponible."),
    "invalid_request": (422, "Datos del inventario no válidos."),
    "too_large": (413, "Solicitud demasiado grande."),
    "invalid_response": (500, "No se pudo validar la respuesta."),
    "capacity": (429, "Se alcanzó el límite de solicitudes del proceso."),
    "local_only": (403, "Solo se permite el cliente local."),
}


def _error(code):
    status, message = _ERRORS[code]
    return HTTPException(status, detail={"code": code, "message": message})


def _uuid(value):
    try:
        identifier = UUID(value)
        if str(identifier) == value and identifier.version == 4:
            return value
    except (ValueError, TypeError, AttributeError):
        pass
    raise _error("invalid_request")


def _service():
    global _instance
    with _init_lock:
        if _instance is None:
            base = os.getenv("XDG_STATE_HOME") or Path.home() / ".local/state"
            try:
                _instance = Inventory(Path(base) / "nucleo/inventory")
            except (OSError, InventoryError):
                raise _error("resource_unavailable") from None
        return _instance


async def _local(request: Request):
    if not request.client or request.client.host != "127.0.0.1" or "origin" in request.headers:
        raise _error("local_only")
    if request.query_params:
        raise _error("invalid_request")
    request.state.session = _uuid(request.headers.get("x-nucleo-session"))
    if request.method == "GET" and (
        "transfer-encoding" in request.headers or request.headers.get("content-length", "0") != "0"
    ):
        raise _error("invalid_request")


async def _body(request: Request, schema):
    if request.headers.get("content-type", "").split(";")[0] != "application/json":
        raise _error("invalid_request")
    data = bytearray()
    async for chunk in request.stream():
        if len(data) + len(chunk) > 4096:
            raise _error("too_large")
        data.extend(chunk)
    try:
        return schema.model_validate_json(data, strict=True)
    except ValidationError:
        raise _error("invalid_request") from None


async def _preparation(request: Request):
    return await _body(request, Preparation)


async def _decision(request: Request):
    return await _body(request, ApprovalRequest)


def _reply(operation, *args):
    try:
        response = JSONResponse(operation(*args), headers={"Cache-Control": "no-store"})
    except InventoryError as exc:
        raise _error(str(exc)) from None
    except (OSError, ValueError, TypeError):
        raise _error("invalid_response") from None
    if len(response.body) > 128 * 1024:
        raise _error("invalid_response")
    return response


router = APIRouter(dependencies=[Depends(_local)])
Principal = Annotated[ExecutionContext, Depends(get_execution_context)]
Service = Annotated[Inventory, Depends(_service)]


@router.get("")
def capabilities(context: Principal, service: Service):
    return _reply(service.capabilities)


@router.post("")
def prepare(
    request: Request,
    context: Principal,
    service: Service,
    body: Annotated[Preparation, Depends(_preparation)],
):
    key = _uuid(request.headers.get("x-idempotency-key"))
    return _reply(service.prepare, context, request.state.session, key, body.max_depth)


@router.get("/{request_id}")
def status(request_id: str, request: Request, context: Principal, service: Service):
    return _reply(service.status, context, request.state.session, _uuid(request_id))


@router.post("/{request_id}")
def decide(
    request_id: str,
    request: Request,
    context: Principal,
    service: Service,
    body: Annotated[ApprovalRequest, Depends(_decision)],
):
    return _reply(service.decide, context, request.state.session, _uuid(request_id), body)
