"""Versioned, desktop-only review of one inventoried file."""

from hmac import compare_digest
import os
from threading import Lock
from typing import Annotated

from fastapi import APIRouter, Depends, Request

from app.api.routes.inventory import (
    Principal,
    Service,
    _body,
    _decision,
    _error,
    _local,
    _reply,
    _uuid,
)
from app.schemas.approval import ApprovalRequest
from app.services.code_review import CodeReview, ReviewRequest


def _desktop(request: Request):
    # The managed launcher shares this ephemeral value only with the two processes.
    expected = os.getenv("NUCLEO_CODE_SESSION", "")
    supplied = request.headers.get("x-nucleo-code", "")
    if len(expected) < 32 or not compare_digest(expected.encode(), supplied.encode()):
        raise _error("local_only")


_init_lock = Lock()
_reviews = None


def _service(inventory: Service):
    global _reviews
    with _init_lock:
        if _reviews is None:
            _reviews = CodeReview(inventory, os.getenv("NUCLEO_EDIT_ENABLED") == "1")
        return _reviews


async def _review(request: Request):
    body = await _body(request, ReviewRequest)
    _uuid(body.inventory_id)
    if not body.instruction.strip():
        raise _error("invalid_request")
    return body


router = APIRouter(dependencies=[Depends(_local), Depends(_desktop)])
Reviews = Annotated[CodeReview, Depends(_service)]


@router.post("")
def prepare(
    request: Request, context: Principal, reviews: Reviews, body: Annotated[ReviewRequest, Depends(_review)]
):
    key = _uuid(request.headers.get("x-idempotency-key"))
    return _reply(reviews.prepare, context, request.state.session, key, body)


@router.get("/{request_id}")
def status(request_id: str, request: Request, context: Principal, reviews: Reviews):
    return _reply(reviews.status, context, request.state.session, _uuid(request_id))


@router.post("/{request_id}")
def decide(
    request_id: str,
    request: Request,
    context: Principal,
    reviews: Reviews,
    body: Annotated[ApprovalRequest, Depends(_decision)],
):
    return _reply(reviews.decide, context, request.state.session, _uuid(request_id), body)
