import json
import os
import stat
from contextlib import ExitStack, contextmanager
from contextvars import ContextVar
from fnmatch import fnmatchcase
from pathlib import Path
from time import monotonic

from app.schemas.artifacts import (
    ProjectInventoryEntry,
    ProjectInventoryErrorCode,
    ProjectInventoryOutput,
    ProjectInventoryPayload,
    ProjectInventoryStatus,
    ToolContractArtifact,
    ToolPostcondition,
    ToolPrecondition,
    ToolSideEffect,
)
from app.schemas.context import ExecutionContext
from app.tools.base import BaseTool


# Keep per-call diagnostics separate from the existing tool_contract.v1 result.
_observation = ContextVar("project_inventory_observation", default=None)


def _new_stats() -> dict:
    return dict(scanned=0, skipped=0, skipped_symlinks=0, limit_reason=None, duration_ms=0)


@contextmanager
def _directory(name: str, parent: int | None = None):
    fd = os.open(name, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=parent)
    try:
        yield fd
    finally:
        os.close(fd)


def _identity(fd: int) -> tuple[int, int]:
    info = os.fstat(fd)
    return info.st_dev, info.st_ino


class ProjectInventoryTool(BaseTool):
    """List regular files below the fixed local NUCLEO project root."""

    name = "project_inventory"
    description = "Lists relevant files in the fixed local project root."
    read_only = True
    risk_level = "low"
    MAX_FILES = 500
    MAX_SCANNED = 4096
    MAX_BYTES = 65536
    TIMEOUT_MS = 2000
    MAX_FILE_BYTES = 16 * 1024 * 1024
    EXCLUSIONS = (
        ".*", "__pycache__", "env", "venv", "node_modules", "vendor", "site-packages",
        "target", "dist", "build", "outputs", "logs", "approvals", "cache", "secret*",
        "credentials*", "password*", "id_rsa*", "id_ed25519*", "*.pem", "*.key", "*.p12", "*.pfx",
        "*.sqlite*", "*.db", "*.pyc", "*.exe", "*.so", "*.bin", "*.gguf", "*.onnx",
        "*.safetensors", "*.pt", "*.zip", "*.tar", "*.gz",
    )
    contract = ToolContractArtifact(
        name="project_inventory",
        input_schema=ProjectInventoryPayload.model_json_schema(),
        output_schema=ProjectInventoryOutput.model_json_schema(),
        preconditions=[
            ToolPrecondition.AUTHENTICATED_CONTEXT,
            ToolPrecondition.PAYLOAD_VALIDATED,
        ],
        postconditions=[
            ToolPostcondition.STRUCTURED_OUTPUT,
            ToolPostcondition.OUTPUT_SCHEMA_VALIDATED,
        ],
        side_effects=[ToolSideEffect.READ_PROJECT_INVENTORY],
    )

    def __init__(self, project_root: Path | None = None) -> None:
        root = project_root or Path(__file__).resolve().parents[3]
        self._project_root = Path(os.path.abspath(root))

    @property
    def project_root(self) -> Path:
        return self._project_root

    def limits(self) -> dict:
        return {
            "max_files": self.MAX_FILES,
            "max_scanned": self.MAX_SCANNED,
            "max_bytes": self.MAX_BYTES,
            "timeout_ms": self.TIMEOUT_MS,
            "exclusions": [*self.EXCLUSIONS, f"size_bytes>{self.MAX_FILE_BYTES}"],
        }

    def _excluded(self, name: str) -> bool:
        if not name or not name.isprintable() or "\\" in name:
            return True
        lower = name.casefold()
        return any(fnmatchcase(lower, pattern) for pattern in self.EXCLUSIONS)

    def validate_output(self, output: dict) -> dict:
        result = super().validate_output(output)
        files = result["files"]
        if result["project_root"] != str(self.project_root):
            raise ValueError("inventory root mismatch")
        if len(files) > self.MAX_FILES or len(json.dumps(result)) > self.MAX_BYTES:
            raise ValueError("inventory exceeds output budget")
        failed = result["status"] == "error"
        if failed != (result["error_code"] is not None) or (failed and files):
            raise ValueError("inconsistent inventory status")
        previous = ""
        for item in files:
            parts = item["path"].split("/")
            if (
                len(parts) != item["depth"]
                or len(parts) > result["max_depth"]
                or item["path"] <= previous
                or item["size_bytes"] > self.MAX_FILE_BYTES
                or any(self._excluded(part) for part in parts)
            ):
                raise ValueError("invalid inventory entry")
            previous = item["path"]
        return result

    @contextmanager
    def _open_root(self):
        # O_NOFOLLOW applies only to the last path component. Open each one separately.
        with ExitStack() as stack:
            fd = None
            for part in self.project_root.parts:
                fd = stack.enter_context(_directory(part, fd))
            yield fd

    def root_identity(self) -> tuple[int, int]:
        with self._open_root() as fd:
            return _identity(fd)

    @contextmanager
    def observe(self, expected_identity: tuple[int, int]):
        stats = _new_stats()
        token = _observation.set((expected_identity, stats))
        try:
            yield stats
        finally:
            _observation.reset(token)

    def run(
        self,
        payload: dict,
        context: ExecutionContext | None = None,
    ) -> dict:
        max_depth = payload["max_depth"]
        expected, stats = _observation.get() or (None, _new_stats())
        started = monotonic()
        result = {
            "status": ProjectInventoryStatus.OK,
            "message": "Project inventory retrieved successfully.",
            "project_root": str(self.project_root),
            "max_depth": max_depth,
            "files": [],
            "truncated": False,
            "error_code": None,
        }
        try:
            with self._open_root() as root:
                if expected is not None and _identity(root) != expected:
                    return self._error_response(max_depth)
                stats["limit_reason"] = self._scan(
                    root, result, stats, started + self.TIMEOUT_MS / 1000
                )
        except OSError:
            return self._error_response(max_depth)
        finally:
            stats["duration_ms"] = int((monotonic() - started) * 1000)

        result["files"].sort(key=lambda entry: entry["path"])
        result["truncated"] = stats["limit_reason"] is not None
        return result

    def _scan(self, root: int, result: dict, stats: dict, deadline: float) -> str | None:
        # ASCII escaping and default JSON separators give a conservative byte budget.
        remaining = self.MAX_BYTES - len(json.dumps(result))
        files = result["files"]
        device = os.fstat(root).st_dev

        def visit(fd: int, prefix: str, depth: int) -> str | None:
            nonlocal remaining
            names = []
            with os.scandir(fd) as entries:
                for entry in entries:
                    if monotonic() >= deadline:
                        return "timeout_ms"
                    if stats["scanned"] >= self.MAX_SCANNED:
                        # An incomplete directory has arbitrary iteration order. Omit it.
                        return "max_scanned"
                    stats["scanned"] += 1
                    names.append(entry.name)

            for name in sorted(names):
                if monotonic() >= deadline:
                    return "timeout_ms"
                if self._excluded(name):
                    stats["skipped"] += 1
                    continue
                path = prefix + name
                try:
                    info = os.stat(name, dir_fd=fd, follow_symlinks=False)
                    if stat.S_ISLNK(info.st_mode):
                        stats["skipped_symlinks"] += 1
                        continue
                    if info.st_dev != device:
                        stats["skipped"] += 1
                        continue
                    if stat.S_ISDIR(info.st_mode) and depth < result["max_depth"]:
                        with _directory(name, fd) as child:
                            if _identity(child) != (info.st_dev, info.st_ino):
                                stats["skipped"] += 1
                                continue
                            reason = visit(child, path + "/", depth + 1)
                            if reason:
                                return reason
                        continue
                except OSError:
                    stats["skipped"] += 1
                    continue
                if not stat.S_ISREG(info.st_mode) or info.st_size > self.MAX_FILE_BYTES:
                    stats["skipped"] += 1
                    continue
                item = ProjectInventoryEntry(
                    path=path, depth=depth, size_bytes=info.st_size
                ).model_dump(mode="json")
                remaining -= len(json.dumps(item)) + 2
                if remaining < 0:
                    return "max_bytes"
                files.append(item)
                if len(files) >= self.MAX_FILES:
                    return "max_files"
            return None

        return visit(root, "", 1)

    def _error_response(self, max_depth: int) -> dict:
        return {
            "status": ProjectInventoryStatus.ERROR,
            "message": "Configured project root is not an accessible directory.",
            "project_root": str(self._project_root),
            "max_depth": max_depth,
            "files": [],
            "truncated": False,
            "error_code": ProjectInventoryErrorCode.PROJECT_ROOT_NOT_FOUND,
        }
