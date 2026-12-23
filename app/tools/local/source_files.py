"""Access to one inventoried Python source. Never import or execute the target."""

import os
import re
import stat
from contextlib import ExitStack, contextmanager, suppress
from difflib import SequenceMatcher
from pathlib import Path

from app.core.config import API_KEYS
from app.tools.local.project_inventory_tool import ProjectInventoryTool, _directory, _identity

MAX_SOURCE_BYTES = 32_768
MAX_CHANGED_LINES = 120
MAX_CHANGED_BYTES = 8_192
_EDITABLE = {
    "app/tools/local/echo_tool.py",
    "app/tools/local/disk_info_tool.py",
    "app/tools/local/system_info_tool.py",
}
_SENSITIVE_NAME = re.compile(
    r"(?:^|_)(?:config|settings|auth|credentials?|secrets?|tokens?|passwords?|(?:private_|api_)?keys?)(?:_|$)",
    re.I,
)
_SENSITIVE_TEXT = re.compile(
    r"-----BEGIN [\w ]*PRIVATE KEY-----|"
    r"""(?:api[_-]?key|password|secret|token|private_key)["']?\s*[:=]\s*["'][^\n"']+|"""
    r"\bBearer\s+[a-z0-9._~+/-]{8,}|\bsk-[a-z0-9_-]{16,}",
    re.I,
)


def _parts(path: str) -> list[str]:
    parts = path.split("/")
    if (
        not 2 <= len(parts) <= 5
        or parts[0] not in {"app", "tests"}
        or not path.endswith(".py")
        or len(path) > 512
    ):
        raise ValueError("path_not_allowed")
    for name in [*parts[:-1], parts[-1][:-3]]:
        if not name.isidentifier() or _SENSITIVE_NAME.search(name):
            raise ValueError("path_not_allowed")
    return parts


def is_editable(path: str) -> bool:
    try:
        parts = _parts(path)
    except ValueError:
        return False
    return path in _EDITABLE or (len(parts) == 2 and parts[0] == "tests" and parts[1].startswith("test_"))


def _validate_text(text: str) -> None:
    try:
        if len(text.encode("utf-8")) > MAX_SOURCE_BYTES:
            raise ValueError("source_too_large")
    except UnicodeError:
        raise ValueError("source_encoding") from None
    if any(not c.isprintable() and c not in "\n\r\t" for c in text):
        raise ValueError("source_encoding")
    for line in text.splitlines()[:2]:
        cookie = re.match(r"^\s*#.*?coding[:=]\s*([-\w.]+)", line)
        if cookie and cookie[1].lower().replace("_", "-") not in {"utf8", "utf-8"}:
            raise ValueError("source_encoding")
    if _SENSITIVE_TEXT.search(text) or any(key and key in text for key in API_KEYS):
        raise ValueError("source_sensitive")


@contextmanager
def _parent(tool: ProjectInventoryTool, identity: tuple[int, int], path: str):
    parts = _parts(path)
    if any(tool._excluded(name) for name in parts):
        raise ValueError("path_not_allowed")
    with ExitStack() as stack:
        parent = stack.enter_context(tool._open_root())
        if _identity(parent) != identity:
            raise ValueError("source_changed")
        for part in parts[:-1]:
            parent = stack.enter_context(_directory(part, parent))
            if _identity(parent)[0] != identity[0]:
                raise ValueError("path_not_allowed")
        yield parent, parts[-1]


def _signature(info):
    return info.st_dev, info.st_ino, info.st_ctime_ns, info.st_mtime_ns, info.st_size


def _read(parent, name):
    info = os.stat(name, dir_fd=parent, follow_symlinks=False)
    if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or info.st_dev != _identity(parent)[0]:
        raise ValueError("path_not_allowed")
    if info.st_size > MAX_SOURCE_BYTES:
        raise ValueError("source_too_large")
    fd = os.open(name, os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW, dir_fd=parent)
    with os.fdopen(fd, "rb") as stream:
        if _signature(info) != _signature(os.fstat(fd)):
            raise ValueError("source_changed")
        data = stream.read(MAX_SOURCE_BYTES + 1)
        if len(data) != info.st_size or _signature(info) != _signature(os.fstat(fd)):
            raise ValueError("source_changed")
    try:
        text = data.decode("utf-8")
    except UnicodeError:
        raise ValueError("source_encoding") from None
    _validate_text(text)
    return text, info


def read_source(tool: ProjectInventoryTool, identity: tuple[int, int], path: str) -> str:
    try:
        with _parent(tool, identity, path) as (parent, name):
            return _read(parent, name)[0]
    except OSError:
        raise ValueError("source_unavailable") from None


def check_edit(path: str, original: str, edited: str) -> None:
    if not is_editable(path):
        raise ValueError("edit_not_allowed")
    _validate_text(original)
    _validate_text(edited)
    if not edited.strip():
        raise ValueError("edit_empty")
    if original == edited:
        raise ValueError("edit_unchanged")
    endings = set(re.findall(r"\r\n?|\n", original))
    if (
        len(endings) > 1
        or "\r" in endings
        or set(re.findall(r"\r\n?|\n", edited)) - (endings or {"\n"})
        or original.endswith("\n") != edited.endswith("\n")
    ):
        raise ValueError("edit_newlines")
    before, after = original.splitlines(True), edited.splitlines(True)
    lines = size = 0
    for op, i, j, k, end in SequenceMatcher(None, before, after).get_opcodes():
        if op != "equal":
            changed = before[i:j] + after[k:end]
            lines += len(changed)
            size += len("".join(changed).encode("utf-8"))
    if lines > MAX_CHANGED_LINES or size > MAX_CHANGED_BYTES:
        raise ValueError("edit_too_large")
    try:
        compile(edited, path, "exec", dont_inherit=True)
    except (SyntaxError, SyntaxWarning, ValueError, RecursionError, OverflowError):
        raise ValueError("edit_syntax") from None


def _write_exclusive(parent, name, data, mode):
    fd = os.open(name, os.O_CREAT | os.O_EXCL | os.O_WRONLY | os.O_NOFOLLOW, 0o600, dir_fd=parent)
    try:
        with os.fdopen(fd, "wb") as stream:
            stream.write(data.encode("utf-8"))
            stream.flush()
            os.fchmod(fd, mode)
            os.fsync(fd)
            return _signature(os.fstat(fd))
    except OSError:
        os.unlink(name, dir_fd=parent)
        raise


def _backup(tool, backup_path, original):
    if (
        not backup_path.is_absolute()
        or ".." in backup_path.parts
        or backup_path.is_relative_to(tool.project_root)
    ):
        raise ValueError("backup_failed")
    try:
        with ExitStack() as stack:
            fd = None
            for part in backup_path.parent.parts:
                fd = stack.enter_context(_directory(part, fd))
            _write_exclusive(fd, backup_path.name, original, 0o600)
            os.fsync(fd)
    except OSError:
        raise ValueError("backup_failed") from None


def apply_source(
    tool: ProjectInventoryTool,
    identity: tuple[int, int],
    path: str,
    original: str,
    edited: str,
    backup_path: Path,
) -> None:
    check_edit(path, original, edited)
    try:
        with _parent(tool, identity, path) as (parent, name):
            current, info = _read(parent, name)
            if current != original:
                raise ValueError("source_changed")
            if info.st_uid != os.geteuid() or not (info.st_mode & stat.S_IWUSR) or info.st_mode & 0o7000:
                raise ValueError("edit_not_allowed")
            _backup(tool, backup_path, original)
            temp = f".nucleo-{os.urandom(16).hex()}.tmp"
            written = _write_exclusive(parent, temp, edited, stat.S_IMODE(info.st_mode))
            try:
                # The caller serializes approvals. Check the directory and both names
                # again to catch external edits made while writing the backup or stage.
                with _parent(tool, identity, path) as (fresh, _):
                    if (
                        _identity(fresh) != _identity(parent)
                        or _signature(os.stat(name, dir_fd=fresh, follow_symlinks=False)) != _signature(info)
                        or _signature(os.stat(temp, dir_fd=fresh, follow_symlinks=False)) != written
                    ):
                        raise ValueError("source_changed")
                    os.replace(temp, name, src_dir_fd=parent, dst_dir_fd=parent)
            finally:
                with suppress(FileNotFoundError):
                    os.unlink(temp, dir_fd=parent)
    except OSError:
        raise ValueError("write_failed") from None
