"""Defensive checks for unavailable or incomplete local Git evidence."""
from __future__ import annotations

import importlib.util
import io
import json
import subprocess
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest.mock import patch

SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "publish_actions_handoff.py"
SPEC = importlib.util.spec_from_file_location("publisher_git_evidence_boundary", SCRIPT)
assert SPEC and SPEC.loader
publisher = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(publisher)
REPO = "fixture/delivery"
BRANCH = "feat/local-regression"
HEAD = "a" * 40
BASE = "b" * 40


class PublisherGitEvidenceBoundary(unittest.TestCase):
    def test_failed_exact_fetch_blocks_cli_before_checkout_or_publication(self):
        with tempfile.TemporaryDirectory() as location:
            event = Path(location) / "event.json"
            event.write_text(json.dumps({
                "repository": {"full_name": REPO},
                "workflow_run": {
                    "id": 7, "status": "completed", "conclusion": "success", "event": "pull_request",
                    "path": ".github/workflows/handoff-evidence.yml", "head_sha": HEAD,
                    "pull_requests": [{"number": 99}],
                },
            }), encoding="utf-8")

            def api(repo, endpoint):
                self.assertEqual(repo, REPO)
                if endpoint == "pulls/99":
                    return {"state": "open",
                            "head": {"ref": BRANCH, "sha": HEAD, "repo": {"full_name": REPO}},
                            "base": {"ref": "develop", "sha": BASE}}
                self.assertEqual(endpoint, "actions/runs/7/artifacts?per_page=100")
                return {"artifacts": [{"name": f"handoff-evidence-99-{HEAD}", "expired": False}]}

            def command(*args, cwd=None):
                if args[:3] == ("gh", "run", "download"):
                    bundle = Path(args[-1])
                    certificate = bundle / publisher.CERTIFICATE
                    certificate.parent.mkdir(parents=True)
                    certificate.write_text("{}", encoding="utf-8")
                    (bundle / "handoff-certification-status.json").write_text(json.dumps({
                        "status": "certificate-generated", "material_head_sha": HEAD,
                        "terminal_ready": False, "certificate_published": False,
                    }), encoding="utf-8")
                    return ""
                self.assertEqual(args, ("git", "fetch", "--no-tags", "origin", HEAD))
                raise subprocess.CalledProcessError(128, args, stderr="synthetic transport unavailable")

            out = io.StringIO()
            with (
                patch.object(sys, "argv", ["publish", "--event", str(event), "--base-ref", "develop"]),
                patch.object(publisher, "api_get", side_effect=api),
                patch.object(publisher, "allowed_paths", return_value=[publisher.CERTIFICATE]),
                patch.object(publisher, "command", side_effect=command) as commands,
                redirect_stdout(out),
            ):
                self.assertEqual(publisher.main(), 2)
            self.assertEqual(commands.call_count, 2)
            self.assertIn("BLOCK: certified handoff publication aborted", out.getvalue())
            self.assertNotIn("READY:", out.getvalue())

    def test_material_scope_is_complete_before_certificate_validation(self):
        with tempfile.TemporaryDirectory() as location:
            repo = Path(location)

            def git(*args):
                return publisher.command("git", "-c", "user.name=Local Fixture",
                                         "-c", "user.email=fixture@example.invalid", *args, cwd=repo)

            git("init", "-q")
            paths = ["first.txt", "second.txt"]
            for path in paths:
                (repo / path).write_text("base\n", encoding="utf-8")
            git("add", "--", *paths)
            git("commit", "-qm", "base")
            base = git("rev-parse", "HEAD")
            for path in paths:
                (repo / path).write_text("updated\n", encoding="utf-8")
            git("commit", "-qam", "material")
            head = git("rev-parse", "HEAD")
            cert = {
                "subject": {"repository": REPO, "issue_number": 42, "pull_request_number": 99,
                            "work_item_kind": "pr", "work_item_number": 99,
                            "base_ref": "develop", "head_ref": BRANCH},
                "identity": {"material_head_sha": head, "base_sha": base},
                "scope": {"work_item_start_sha": base, "issue_changed_paths": paths[:1]},
            }
            real_command = publisher.command

            def command(*args, cwd=None):
                if args[0] == "python":
                    return ""
                self.assertEqual(args[0], "git")
                return real_command(*args, cwd=cwd)

            with patch.object(publisher, "command", side_effect=command) as commands:
                with self.assertRaisesRegex(ValueError, "material diff differs from the exact Git tree"):
                    publisher.validate_certificate(REPO, 99, head, base, repo, repo, cert, BRANCH)
                self.assertFalse(any(call.args[0] == "python" for call in commands.call_args_list))
                cert["scope"]["issue_changed_paths"] = paths
                publisher.validate_certificate(REPO, 99, head, base, repo, repo, cert, BRANCH)
                args = next(call.args for call in commands.call_args_list if call.args[0] == "python")
                self.assertEqual([args[i+1] for i,v in enumerate(args) if v=="--issue-changed-path"], paths)


if __name__ == "__main__":
    unittest.main()
