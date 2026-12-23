import json
from concurrent.futures import ThreadPoolExecutor
from threading import Event
from unittest.mock import patch
from uuid import uuid4

import pytest

from app.policies.engine import PolicyEngine
from app.schemas.approval import ApprovalRequest
from app.schemas.context import ExecutionContext
from app.services.inventory import Inventory, InventoryError
from app.tools.local.project_inventory_tool import ProjectInventoryTool
from app.tools.registry import ToolRegistry


@pytest.fixture
def inventory(tmp_path):
    root = tmp_path / "repo"
    root.mkdir()
    (root / "file.py").write_text("raise AssertionError()", encoding="utf-8")
    (root / "link").symlink_to(tmp_path)
    tools = ToolRegistry()
    tools.register(ProjectInventoryTool(root))
    return Inventory(tmp_path / "state", tools)


@pytest.fixture
def client():
    context = ExecutionContext(user_id="reader", username="reader", roles=["reader"], request_id=str(uuid4()))
    return context, str(uuid4()), str(uuid4())


def decision(view, approve=True):
    return ApprovalRequest(trace_id=view["trace_id"], approved=approve)


def test_guided_read_has_no_inference_and_requires_approval(inventory, client, monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", "not-a-credential")
    with (
        patch(
            "requests.sessions.Session.send", side_effect=AssertionError("provider transport")
        ) as transport,
        patch.object(inventory.tool, "run", wraps=inventory.tool.run) as run,
    ):
        view = inventory.prepare(*client, 2)
        assert view["state"] == "PROPOSED" and view["policy"] == "allow"
        assert inventory.prepare(*client, 2) == inventory.status(*client) == view
        assert run.call_count == 0
        result = inventory.decide(*client, decision(view))
        assert inventory.status(*client) == inventory.decide(*client, decision(view)) == result
        assert result["trace_id"] == view["trace_id"]
        assert result["state"] == "EXECUTED"
        assert result["result"]["skipped_symlinks"] == 1
        assert [f["path"] for f in result["result"]["files"]] == ["file.py"]
        assert run.call_count == 1
        transport.assert_not_called()
    events = next(inventory.store.approvals_dir.glob("*.events.jsonl")).read_text()
    assert [json.loads(e)["state"] for e in events.splitlines()] == ["PROPOSED", "APPROVED", "EXECUTED"]
    assert client[1] not in events and "file.py" not in events


def test_decisions_are_atomic_and_progress_can_be_queried(inventory, client):
    view = inventory.prepare(*client, 2)
    run = inventory.tool.run
    started, release = Event(), Event()

    def slow(*args, **kwargs):
        started.set()
        assert release.wait(5)
        return run(*args, **kwargs)

    with patch.object(inventory.tool, "run", side_effect=slow) as calls, ThreadPoolExecutor(4) as pool:
        first = pool.submit(inventory.decide, *client, decision(view))
        try:
            assert started.wait(3)
            second = pool.submit(inventory.decide, *client, decision(view))
            assert second.result(timeout=2)["state"] == "APPROVED"
            assert inventory.status(*client)["state"] == "APPROVED"
            assert inventory.decide(*client, decision(view, False))["state"] == "APPROVED"
        finally:
            release.set()
        assert first.result()["state"] == "EXECUTED"
        assert calls.call_count == 1


def test_mismatched_identity_request_and_reboot_cannot_approve(inventory, client, tmp_path):
    context, session, key = client
    view = inventory.prepare(*client, 3)
    with patch.object(inventory.tool, "run") as run:
        with pytest.raises(InventoryError, match="request_conflict"):
            inventory.prepare(*client, 4)
        with pytest.raises(InventoryError, match="request_conflict"):
            inventory.decide(*client, ApprovalRequest(trace_id="other", approved=True))
        with pytest.raises(InventoryError, match="unknown_request"):
            inventory.decide(context, "other", key, decision(view))
        with pytest.raises(InventoryError, match="unknown_request"):
            inventory.decide(context.model_copy(update={"user_id": "other"}), session, key, decision(view))
        restarted = Inventory(tmp_path / "state", inventory.tools)
        with pytest.raises(InventoryError, match="unknown_request"):
            restarted.decide(*client, decision(view))
        assert inventory.status(*client) == view
        run.assert_not_called()


@pytest.mark.parametrize(
    "change", ["discard", "expired", "role", "policy", "root", "args", "limits", "revision"]
)
def test_stale_reference_never_runs(inventory, client, change, monkeypatch):
    context, session, key = client
    view = inventory.prepare(*client, 2)
    with patch.object(inventory.tool, "run") as run:
        if change == "discard":
            assert inventory.decide(*client, decision(view, False))["state"] == "REJECTED"
        elif change == "expired":
            monkeypatch.setattr("app.services.inventory.monotonic", lambda: float("inf"))
        elif change == "role":
            other = context.model_copy(update={"roles": ["other"]})
            assert inventory.decide(other, session, key, decision(view))["state"] == "DENIED"
        elif change == "policy":
            monkeypatch.setattr(PolicyEngine, "ALLOWED_TOOL_NAMES", set())
        elif change == "revision":
            monkeypatch.setattr("app.services.inventory.VERSION", "future")
        elif change == "root":
            root = inventory.tool.project_root
            root.rename(root.with_name("old"))
            root.mkdir()
        elif change == "limits":
            monkeypatch.setattr(inventory.tool, "MAX_FILES", 1)
        elif change == "args":
            path = inventory.store.approvals_dir / (view["trace_id"] + ".json")
            record = json.loads(path.read_text())
            record["planned_action"]["payload"]["max_depth"] = 5
            record["arguments"]["max_depth"] = 5
            path.write_text(json.dumps(record))
        response = inventory.decide(*client, decision(view))
        expected = {
            "discard": "REJECTED",
            "expired": "EXPIRED",
            "role": "DENIED",
            "policy": "DENIED",
            "revision": "DENIED",
        }.get(change, "ERROR")
        assert response["state"] == expected
        assert inventory.decide(*client, decision(view)) == response
        run.assert_not_called()


def test_denial_at_preparation_cannot_be_overridden(inventory, client, monkeypatch):
    monkeypatch.setattr(PolicyEngine, "ALLOWED_TOOL_NAMES", set())
    with patch.object(inventory.tool, "run") as run:
        view = inventory.prepare(*client, 2)
        assert view["state"] == "DENIED" and view["policy"] == "deny"
        assert inventory.decide(*client, decision(view)) == view
        run.assert_not_called()


def test_invalid_tool_output_never_becomes_a_success(inventory, client):
    view = inventory.prepare(*client, 2)
    with patch.object(inventory.tool, "run", return_value={"status": "ok"}):
        result = inventory.decide(*client, decision(view))
    assert result["state"] == "ERROR" and result["result"] is None


def test_logging_failure_does_not_authorize_or_hang(inventory, client):
    view = inventory.prepare(*client, 2)
    events = next(inventory.store.approvals_dir.glob("*.events.jsonl"))
    events.rename(events.with_suffix(".before"))
    events.mkdir()
    with patch.object(inventory.tool, "run") as run:
        result = inventory.decide(*client, decision(view))
        assert result["state"] == "ERROR" and result["result"] is None
        assert inventory.status(*client) == result
        run.assert_not_called()
