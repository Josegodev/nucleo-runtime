import os
import stat

import pytest

from app.tools.local import source_files as source
from app.tools.local.project_inventory_tool import ProjectInventoryTool


PATH = "app/tools/local/echo_tool.py"
BEFORE = '# áéí\r\nraise AssertionError("never run")\r\n'
AFTER = BEFORE.replace("áéí", "code review")


@pytest.fixture
def repo(tmp_path):
    root = tmp_path / "project"
    path = root / PATH
    path.parent.mkdir(parents=True)
    path.write_bytes(BEFORE.encode())
    path.chmod(0o750)
    tool = ProjectInventoryTool(root)
    return tool, tool.root_identity(), path, tmp_path / "recovery"


def test_read_check_and_apply_preserve_bytes_permissions_and_backup(repo):
    tool, identity, path, backup = repo
    assert source.read_source(tool, identity, PATH) == BEFORE
    source.check_edit(PATH, BEFORE, AFTER)
    assert not backup.exists()
    assert path.read_bytes() == BEFORE.encode()
    source.apply_source(tool, identity, PATH, BEFORE, AFTER, backup)
    assert path.read_bytes() == AFTER.encode()
    assert stat.S_IMODE(path.stat().st_mode) == 0o750
    assert backup.read_bytes() == BEFORE.encode()
    assert stat.S_IMODE(backup.stat().st_mode) == 0o600
    assert list(path.parent.iterdir()) == [path]


def test_analyzable_runtime_is_not_an_edit_target(repo):
    tool, identity, _, backup = repo
    name = "app/runtime/orchestrator.py"
    path = tool.project_root / name
    path.parent.mkdir()
    path.write_bytes(BEFORE.encode())
    assert source.read_source(tool, identity, name) == BEFORE
    assert not source.is_editable(name)
    with pytest.raises(ValueError, match="edit_not_allowed"):
        source.apply_source(tool, identity, name, BEFORE, AFTER, backup)
    assert source.is_editable("app/tools/local/disk_info_tool.py")
    assert source.is_editable("app/tools/local/system_info_tool.py")
    assert source.is_editable("tests/test_tools.py")
    assert not source.is_editable("tests/sub/test_tools.py")
    assert not source.is_editable("app/tools/local/source_files.py")
    assert not backup.exists()


@pytest.mark.parametrize(
    "name",
    [
        "app/../outside.py",
        "/app/module.py",
        "app//module.py",
        "app/.hidden/module.py",
        "app/core/config.py",
        "tests/test_secrets.py",
        "app/credentials.py",
        "tests/test_private_key.py",
        "app/__pycache__/module.py",
        "app/venv/module.py",
        "app/file.pyc",
        "tests/test_a\\b.py",
    ],
)
def test_untrusted_or_sensitive_names_are_rejected(repo, name):
    tool, identity, _, _ = repo
    assert not source.is_editable(name)
    with pytest.raises(ValueError, match="path_not_allowed"):
        source.read_source(tool, identity, name)


def test_literal_keys_encoding_and_size_are_checked_before_returning_source(repo, monkeypatch):
    tool, identity, path, _ = repo
    monkeypatch.setattr(source, "API_KEYS", {"fixture-credential": object()})
    for content, error in [
        (b"example='fixture-credential'", "source_sensitive"),
        (b"MY_API_KEY = 'example'", "source_sensitive"),
        (b"# coding: latin-1\n", "source_encoding"),
        (b"#\xff", "source_encoding"),
        (b"#\x00", "source_encoding"),
        (b"#" * (source.MAX_SOURCE_BYTES + 1), "source_too_large"),
    ]:
        path.write_bytes(content)
        with pytest.raises(ValueError, match=error):
            source.read_source(tool, identity, PATH)
    path.write_bytes(b"#" * source.MAX_SOURCE_BYTES)
    assert len(source.read_source(tool, identity, PATH)) == source.MAX_SOURCE_BYTES


@pytest.mark.parametrize("replacement", ["symlink", "hardlink", "fifo", "parent-link", "different-root"])
def test_special_files_links_and_root_changes_are_rejected(repo, replacement):
    tool, identity, path, backup = repo
    external = backup.with_name("outside.py")
    external.write_bytes(BEFORE.encode())
    path.unlink()
    if replacement == "symlink":
        path.symlink_to(external)
    elif replacement == "hardlink":
        os.link(external, path)
    elif replacement == "fifo":
        os.mkfifo(path)
    elif replacement == "parent-link":
        path.parent.rmdir()
        path.parent.symlink_to(external.parent, target_is_directory=True)
        (external.parent / path.name).write_bytes(BEFORE.encode())
    elif replacement == "different-root":
        tool.project_root.rename(backup.with_name("old"))
        path.parent.mkdir(parents=True)
        path.write_bytes(BEFORE.encode())
    with pytest.raises(ValueError):
        source.read_source(tool, identity, PATH)
    with pytest.raises(ValueError):
        source.apply_source(tool, identity, PATH, BEFORE, AFTER, backup)
    assert not backup.exists()
    assert external.read_bytes() == BEFORE.encode()


@pytest.mark.parametrize(
    ("edited", "error"),
    [
        (BEFORE, "edit_unchanged"),
        ("\r\n", "edit_empty"),
        ("x =\r\n", "edit_syntax"),
        ("return 'x'\r\n", "edit_syntax"),
        ("x = 10\n", "edit_newlines"),
        ("x = 10", "edit_newlines"),
        ("pass\r\n" * 121, "edit_too_large"),
        ("#" * 8200 + "\r\n", "edit_too_large"),
        ("secret = 'visible'\r\n", "source_sensitive"),
    ],
)
def test_invalid_edits_never_touch_the_source(repo, edited, error):
    tool, identity, path, backup = repo
    with pytest.raises(ValueError, match=error):
        source.apply_source(tool, identity, PATH, BEFORE, edited, backup)
    assert not backup.exists() and path.read_bytes() == BEFORE.encode()


def test_a_stale_proposal_preserves_newer_edits(repo):
    tool, identity, path, backup = repo
    path.write_text("external = True\n")
    with pytest.raises(ValueError, match="source_changed"):
        source.apply_source(tool, identity, PATH, BEFORE, AFTER, backup)
    assert not backup.exists() and path.read_text() == "external = True\n"


def test_backup_must_be_exclusive_and_external(repo):
    tool, identity, path, backup = repo
    backup.write_text("earlier")
    fake = backup.with_name("alias")
    fake.symlink_to(tool.project_root, target_is_directory=True)
    for invalid in [
        backup,
        fake / "inside",
        tool.project_root / "inside",
        backup.with_name("missing") / "file",
    ]:
        with pytest.raises(ValueError, match="backup_failed"):
            source.apply_source(tool, identity, PATH, BEFORE, AFTER, invalid)
    assert backup.read_text() == "earlier"
    assert not (tool.project_root / "inside").exists()
    assert path.read_bytes() == BEFORE.encode()


def test_external_edit_before_final_replace_is_preserved(repo, monkeypatch):
    tool, identity, path, backup = repo
    real_write = source._write_exclusive

    def write_and_mutate(*args):
        result = real_write(*args)
        if args[1].endswith(".tmp"):
            path.write_text("external = True\n")
        return result

    monkeypatch.setattr(source, "_write_exclusive", write_and_mutate)
    with pytest.raises(ValueError, match="source_changed"):
        source.apply_source(tool, identity, PATH, BEFORE, AFTER, backup)
    assert list(path.parent.iterdir()) == [path]
    assert path.read_text() == "external = True\n"


def test_failed_replace_leaves_original_and_no_tempfile(repo, monkeypatch):
    tool, identity, path, backup = repo

    def failed(*args, **kwargs):
        raise OSError("test")

    monkeypatch.setattr(os, "replace", failed)
    with pytest.raises(ValueError, match="write_failed"):
        source.apply_source(tool, identity, PATH, BEFORE, AFTER, backup)
    assert list(path.parent.iterdir()) == [path]
    assert path.read_bytes() == backup.read_bytes() == BEFORE.encode()
