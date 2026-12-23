"""Reproduce the Docker application layout even when Docker is unavailable."""

import shutil
import subprocess
import sys
from pathlib import Path
from unittest.mock import patch

import pytest

from app.adapters.model_router import ModelRouter


def test_runtime_and_local_transport_work_with_just_app(tmp_path):
    shutil.copytree(Path(__file__).parents[1] / "app", tmp_path / "app")
    subprocess.run(
        [
            sys.executable, "-B", "-c",
            """
from unittest.mock import patch
from app.main import app
from app.adapters.model_router import ModelRouter

assert 'post' in app.openapi()['paths']['/agent/approve']
with patch('requests.get') as tags, patch('requests.post') as chat:
    tags.return_value.json.return_value = {'models': [{'name': 'qwen2.5-coder:7b'}]}
    chat.return_value.json.return_value = {'message': {'content': 'sample'}}
    result = ModelRouter().generate('test', 'local', 'qwen')
    assert result['output'] == 'sample'
    assert chat.call_args.kwargs['json']['model'] == 'qwen2.5-coder:7b'
""",
        ],
        cwd=tmp_path,
        env={},
        check=True,
        timeout=15,
    )
    assert not (tmp_path / "runtime_lab").exists()


@pytest.mark.parametrize("tags", [None, [], {"models": "wrong"}])
def test_bad_model_catalog_is_a_controlled_error(tags):
    with patch("requests.get") as get, patch("requests.post") as post:
        get.return_value.json.return_value = tags
        result = ModelRouter().generate("test", "local", "qwen")
    post.assert_not_called()
    assert result["output"] == ""
    assert "malformed" in result["fallback_reason"]


@pytest.mark.parametrize("payload", [[], {"choices": [None]}])
def test_bad_remote_response_is_a_controlled_error(monkeypatch, payload):
    monkeypatch.setenv("OPENAI_API_KEY", "synthetic-only")
    with patch("requests.post") as post:
        post.return_value.json.return_value = payload
        result = ModelRouter().generate("test", "openai", "gpt-4o-mini")
    assert result["output"] == ""
    assert "malformed" in result["fallback_reason"]
