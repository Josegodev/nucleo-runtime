import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from app.policies.engine import PolicyEngine
from app.policies.models import PolicyDecisionValue
from app.schemas.artifacts import validate_tool_output, validate_tool_payload
from app.schemas.context import ExecutionContext
from app.tools.local.project_inventory_tool import ProjectInventoryTool
from app.tools.registry import ToolRegistry


def context() -> ExecutionContext:
    return ExecutionContext(
        user_id="u1",
        username="tester",
        roles=["admin"],
        authenticated=True,
        request_id="project-inventory-tool",
    )


class ProjectInventoryToolTests(unittest.TestCase):
    def test_payload_defaults_and_rejects_unknown_project_path(self) -> None:
        self.assertEqual(
            validate_tool_payload("project_inventory", {}),
            {"max_depth": 3},
        )

        with self.assertRaises(ValueError):
            validate_tool_payload(
                "project_inventory",
                {"project_path": "/tmp", "max_depth": 3},
            )

    def test_inventory_is_bounded_to_root_and_deterministic(self) -> None:
        with tempfile.TemporaryDirectory() as temporary_directory:
            project_root = Path(temporary_directory) / "project"
            outside_root = Path(temporary_directory) / "outside"
            (project_root / "nested" / "deeper").mkdir(parents=True)
            (project_root / ".git").mkdir()
            outside_root.mkdir()
            (project_root / "root.py").write_text("root", encoding="utf-8")
            (project_root / "nested" / "child.py").write_text("child", encoding="utf-8")
            (project_root / "nested" / "deeper" / "deep.py").write_text(
                "deep",
                encoding="utf-8",
            )
            (project_root / ".git" / "config").write_text("ignored", encoding="utf-8")
            (outside_root / "secret.txt").write_text("outside", encoding="utf-8")
            (project_root / "outside-link").symlink_to(outside_root, target_is_directory=True)

            tool = ProjectInventoryTool(project_root=project_root)
            result = tool.run({"max_depth": 2}, context())

        validated_result = validate_tool_output("project_inventory", result)
        self.assertEqual(validated_result["status"], "ok")
        self.assertEqual(
            [entry["path"] for entry in validated_result["files"]],
            ["nested/child.py", "root.py"],
        )
        self.assertFalse(validated_result["truncated"])

    def test_inventory_lists_only_regular_metadata_and_leaves_the_tree_unchanged(self):
        with tempfile.TemporaryDirectory() as work:
            root = Path(work) / "project"
            root.mkdir()
            outside = Path(work) / "outside"
            outside.mkdir()
            (outside / "secret.txt").write_text("outside")
            (root / "link").symlink_to(outside, target_is_directory=True)
            (root / "file-link").symlink_to(outside / "secret.txt")
            (root / "dangling").symlink_to("missing")
            os.mkfifo(root / "pipe")
            with (root / "oversized").open("wb") as file:
                file.truncate(ProjectInventoryTool.MAX_FILE_BYTES + 1)
            (root / "node_modules").mkdir()
            (root / "node_modules" / "pkg.js").touch()
            for name in (".env", "private.key", "model.gguf", "bad\nname", "bad\udcff"):
                (root / name).touch()
            script = root / "run.sh"
            script.write_text("#!/bin/sh\ntouch " + str(root / "unexpected"))
            script.chmod(0o700)

            def snapshot():
                return {p: p.lstat().st_mtime_ns for p in root.rglob("*")}

            before = snapshot()
            tool = ProjectInventoryTool(root)
            with tool.observe(tool.root_identity()) as stats:
                result = tool.validate_output(tool.run({"max_depth": 3}, context()))

            self.assertEqual(snapshot(), before)
            self.assertEqual(result["files"], [
                {"path": "run.sh", "depth": 1, "size_bytes": script.stat().st_size},
            ])
            self.assertEqual(stats["skipped_symlinks"], 3)
            self.assertEqual(stats["skipped"], 8)
            self.assertIsNone(stats["limit_reason"])

    def test_replaced_root_and_symlinked_ancestor_are_refused(self):
        with tempfile.TemporaryDirectory() as work:
            root = Path(work) / "project"
            root.mkdir()
            tool = ProjectInventoryTool(root)
            expected = tool.root_identity()
            root.rename(Path(work) / "old")
            root.mkdir()
            (root / "not-authorized").touch()
            with tool.observe(expected):
                result = tool.validate_output(tool.run({"max_depth": 2}, context()))
            self.assertEqual(result["status"], "error")
            self.assertEqual(result["files"], [])

            link = Path(work) / "link"
            link.symlink_to(work, target_is_directory=True)
            linked_tool = ProjectInventoryTool(link / "project")
            self.assertEqual(linked_tool.run({"max_depth": 1})["status"], "error")

    def test_link_substituted_during_descent_never_exposes_external_files(self):
        with tempfile.TemporaryDirectory() as work:
            root = Path(work) / "project"
            child = root / "child"
            child.mkdir(parents=True)
            outside = Path(work) / "external"
            outside.mkdir()
            (outside / "not-authorized").touch()
            real_open = os.open

            def swap_and_open(name, *args, **kwargs):
                if name == "child":
                    child.rename(root / "old")
                    child.symlink_to(outside, target_is_directory=True)
                return real_open(name, *args, **kwargs)

            tool = ProjectInventoryTool(root)
            with tool.observe(tool.root_identity()) as stats, patch("os.open", swap_and_open):
                result = tool.validate_output(tool.run({"max_depth": 2}))
            self.assertTrue(child.is_symlink())
            self.assertEqual(result["files"], [])
            self.assertEqual(stats["skipped"], 1)

    def test_each_budget_returns_a_bounded_explicitly_partial_inventory(self):
        with tempfile.TemporaryDirectory() as work:
            root = Path(work)
            for letter in "dcba":
                (root / (letter + "ñ" * 80)).touch()
            tool = ProjectInventoryTool(root)
            for limit, value, count in [
                ("MAX_FILES", 2, 2),
                ("MAX_BYTES", 900, 1),
                ("MAX_SCANNED", 3, 0),
                ("TIMEOUT_MS", 0, 0),
            ]:
                with self.subTest(limit=limit), patch.object(tool, limit, value):
                    with tool.observe(tool.root_identity()) as stats:
                        result = tool.validate_output(tool.run({"max_depth": 2}, context()))
                    self.assertTrue(result["truncated"])
                    self.assertEqual(stats["limit_reason"], limit.lower())
                    self.assertLessEqual(stats["scanned"], tool.limits()["max_scanned"])
                    self.assertLessEqual(len(json.dumps(result)), tool.limits()["max_bytes"])
                    self.assertEqual([f["path"][0] for f in result["files"]], list("ab"[:count]))

    def test_schema_correct_but_out_of_scope_or_duplicate_paths_are_rejected(self):
        with tempfile.TemporaryDirectory() as work:
            tool = ProjectInventoryTool(Path(work))
            output = tool.run({"max_depth": 2})
            for paths in [
                ["/external"],
                ["../other"],
                [".git/config"],
                ["node_modules/pkg"],
                ["a/b/c"],
                ["a.py", "a.py"],
                ["z.py", "a.py"],
            ]:
                with self.subTest(paths=paths), self.assertRaises(ValueError):
                    tool.validate_output({
                        **output,
                        "files": [
                            {"path": path, "depth": len(path.split("/")), "size_bytes": 1}
                            for path in paths
                        ],
                    })

    def test_policy_allows_registered_project_inventory_with_valid_payload(self) -> None:
        registry = ToolRegistry()
        registry.register(ProjectInventoryTool())

        decision = PolicyEngine(tool_registry=registry).evaluate(
            tool_name="project_inventory",
            payload={"max_depth": 2},
            dry_run=True,
            context=context(),
        )

        self.assertEqual(decision.decision, PolicyDecisionValue.ALLOW)


if __name__ == "__main__":
    unittest.main()
