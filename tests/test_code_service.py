from concurrent.futures import ThreadPoolExecutor
import json
from unittest.mock import patch
from uuid import uuid4

import pytest
from pydantic import ValidationError

from app.policies.engine import PolicyEngine
from app.schemas.approval import ApprovalRequest
from app.schemas.context import ExecutionContext
from app.services.code_review import CodeReview, ReviewRequest
from app.services.inventory import Inventory, InventoryError
from app.tools.local.project_inventory_tool import ProjectInventoryTool
from app.tools.registry import ToolRegistry


@pytest.fixture
def project(tmp_path):
    root = tmp_path / "NUCLEO"
    directory = root / "app/tools/local"
    directory.mkdir(parents=True)
    (directory / "echo_tool.py").write_text("value = 1\n")
    (root / "app/main.py").write_text("value = 2\n")
    tools = ToolRegistry()
    tools.register(ProjectInventoryTool(root))
    return Inventory(tmp_path / "state", tools)


def start(project, role="admin", editing=True):
    context = ExecutionContext(user_id="user", username="user", roles=[role], request_id=str(uuid4()))
    session = str(uuid4())
    ref = str(uuid4())
    snapshot = project.prepare(context, session, ref, 4)
    approved = ApprovalRequest(trace_id=snapshot["trace_id"], approved=True)
    assert project.decide(context, session, ref, approved)["state"] == "EXECUTED"
    request = ReviewRequest(
        inventory_id=ref,
        path="app/tools/local/echo_tool.py",
        model="local",
        instruction="Cambia el valor por dos.",
        propose=True,
    )
    return CodeReview(project, editing), (context, session, str(uuid4())), request


def decision(view, approved=True):
    return ApprovalRequest(trace_id=view["trace_id"], approved=approved)


def test_analysis_for_reader_returns_text_without_source_or_write(project):
    reviews, client, request = start(project, "reader", False)
    request.propose = False
    with patch("app.services.code_review.review_code", return_value=("Análisis del modelo", None)) as model:
        view = reviews.prepare(*client, request)
        assert reviews.prepare(*client, request) == view
        model.assert_called_once_with(request.path, "value = 1\n", request.instruction, request.model, False)
    assert view["state"] == "ANALYZED" and not view["diff"]
    assert reviews.decide(*client, decision(view)) == view
    assert (project.tool.project_root / request.path).read_text() == "value = 1\n"
    events = next(reviews.directory.glob("*.code.jsonl")).read_text()
    for private in (client[1], request.instruction, view["analysis"], "value = 1"):
        assert private not in events


@pytest.mark.parametrize(
    "role,editing,path",
    [
        ("reader", True, "app/tools/local/echo_tool.py"),
        ("admin", False, "app/tools/local/echo_tool.py"),
        ("admin", True, "app/main.py"),
        ("admin", True, "tests/test_missing.py"),
        ("admin", True, "../outside.py"),
    ],
)
def test_unapproved_or_protected_files_never_go_to_ollama(project, role, editing, path):
    reviews, client, request = start(project, role, editing)
    request.path = path
    with patch("app.services.code_review.review_code") as model:
        view = reviews.prepare(*client, request)
        assert view["state"] == "DENIED"
        assert reviews.decide(*client, decision(view)) == view
        model.assert_not_called()


def test_supplied_content_and_different_sessions_are_rejected(project):
    reviews, client, request = start(project)
    with pytest.raises(ValidationError):
        ReviewRequest.model_validate({**request.model_dump(), "content": "print(2)"})
    with patch("app.services.code_review.review_code") as model:
        denied = reviews.prepare(client[0], str(uuid4()), client[2], request)
        assert denied["state"] == "DENIED"
        model.assert_not_called()


def test_edit_requires_unchanged_review_and_is_consumed_once(project):
    reviews, client, request = start(project)
    source = project.tool.project_root / request.path
    with patch(
        "app.services.code_review.review_code", return_value=("Cambio pequeño", "value = 2\n")
    ) as model:
        view = reviews.prepare(*client, request)
        assert view["state"] == "PROPOSED" and "-value = 1\n+value = 2" in view["diff"]
        assert source.read_text() == "value = 1\n"
        assert not list(reviews.directory.glob("*.original"))
        assert reviews.status(*client) == view
        with pytest.raises(InventoryError, match="unknown_request"):
            reviews.decide(client[0], str(uuid4()), client[2], decision(view))
        with pytest.raises(InventoryError, match="request_conflict"):
            reviews.decide(*client, ApprovalRequest(trace_id="other", approved=True))
        with pytest.raises(InventoryError, match="request_conflict"):
            reviews.prepare(*client, request.model_copy(update={"instruction": "different"}))
        with ThreadPoolExecutor(2) as pool:
            outcomes = list(pool.map(lambda _: reviews.decide(*client, decision(view)), range(2)))
        assert outcomes[0] == outcomes[1] == reviews.status(*client)
        assert outcomes[0]["state"] == "APPLIED"
        assert source.read_text() == "value = 2\n"
        (backup,) = reviews.directory.glob("*.original")
        assert backup.read_text() == "value = 1\n"
        events = next(reviews.directory.glob("*.code.jsonl")).read_text()
        assert [json.loads(e)["state"] for e in events.splitlines()] == [
            "ANALYZING",
            "PROPOSED",
            "APPLYING",
            "APPLIED",
        ]
        assert "value = " not in events
        model.assert_called_once()


@pytest.mark.parametrize(
    "case,state",
    [
        ("changed", "CONFLICT"),
        ("expired", "EXPIRED"),
        ("policy", "DENIED"),
        ("discard", "REJECTED"),
        ("invalid", "ERROR"),
        ("disable", "DENIED"),
    ],
)
def test_expired_denied_invalid_or_modified_does_not_write(project, case, state, monkeypatch):
    reviews, client, request = start(project)
    source = project.tool.project_root / request.path
    replacement = "value =\n" if case == "invalid" else "value = 2\n"
    with patch("app.services.code_review.review_code", return_value=("review", replacement)):
        view = reviews.prepare(*client, request)
    if case == "changed":
        source.write_text("value = 3\n")
    if case == "expired":
        monkeypatch.setattr("app.services.code_review.monotonic", lambda: float("inf"))
    if case == "policy":
        monkeypatch.setattr(PolicyEngine, "ALLOWED_TOOL_NAMES", set())
    if case == "disable":
        reviews.editing_enabled = False
    result = reviews.decide(*client, decision(view, case != "discard"))
    assert result["state"] == state
    assert reviews.decide(*client, decision(view)) == result
    assert source.read_text() == ("value = 3\n" if case == "changed" else "value = 1\n")
    assert not list(reviews.directory.glob("*.original"))
