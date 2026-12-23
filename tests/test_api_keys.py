from unittest.mock import patch

import pytest

from app.core.config import load_api_keys


def test_profiles_require_explicit_keys(monkeypatch):
    monkeypatch.delenv("NUCLEO_ADMIN_KEY", raising=False)
    monkeypatch.setenv("NUCLEO_READER_KEY", "   ")
    assert load_api_keys() == {}


def test_key_enables_only_configured_profile():
    with patch.dict("os.environ", {"NUCLEO_READER_KEY": "synthetic-reader"}, clear=True):
        records = load_api_keys()
    assert list(records) == ["synthetic-reader"]
    assert records["synthetic-reader"].roles == ["reader"]
    assert "synthetic-reader" not in repr(records["synthetic-reader"])


def test_same_key_cannot_enable_two_roles(monkeypatch):
    monkeypatch.setenv("NUCLEO_ADMIN_KEY", "synthetic")
    monkeypatch.setenv("NUCLEO_READER_KEY", " synthetic ")
    with pytest.raises(ValueError, match="must differ"):
        load_api_keys()
