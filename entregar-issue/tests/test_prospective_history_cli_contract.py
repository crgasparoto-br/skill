"""Independent local CLI controls; no network, GitHub writes or receipts."""
import io
import json
import subprocess
import sys
import types
import unittest
from contextlib import redirect_stderr, redirect_stdout
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

import prospective_history_preflight as cli


class ProspectiveCliControls(unittest.TestCase):
    def invoke(self, with_policy):
        with TemporaryDirectory() as temp:
            where = Path(temp)
            root = where / "source"
            root.mkdir()
            event = where / "event.json"
            event.write_text("{}")
            def git(*args):
                return subprocess.check_output(
                    ["git", "-c", "user.name=Fixture", "-c", "user.email=fixture@example.invalid", *args],
                    cwd=root, text=True,
                ).strip()
            git("init", "-q")
            git("commit", "-qm", "initial", "--allow-empty")
            policy = {**cli.INVARIANTS, "repository": "fixture/local", "issue_number": 324,
                      "pull_request_number": 323, "base_ref": "develop",
                      "protected_obligations": ["OBL-011"]}
            policy_file = root / cli.POLICY_PATH
            policy_file.parent.mkdir(parents=True)
            if with_policy:
                policy_file.write_text(json.dumps(policy))
                git("add", cli.POLICY_PATH)
                git("commit", "-qm", "policy")
            base = git("rev-parse", "HEAD")
            git("commit", "-qm", "candidate", "--allow-empty")
            head = git("rev-parse", "HEAD")
            policy_file.write_text("untracked or modified working copy")
            preview = "f" * 40
            def snapshot():
                return (git("show-ref"), git("status", "--porcelain"),
                        sha256(policy_file.read_bytes()).hexdigest(),
                        sha256(event.read_bytes()).hexdigest())
            before = snapshot()
            fm = types.ModuleType("handoff_merge_preview")
            def event_identity(*_args):
                return ("e" * 40, "develop")

            def live_preview(*_args):
                return preview

            vars(fm).update({"_event_identity": event_identity, "_live_preview": live_preview})
            pm = types.ModuleType("prepare_actions_handoff")
            pm.read_event = lambda *a: ("fixture/local", 323, 324, head, base)
            def checkout_checked(candidate_root, candidate_head):
                self.assertEqual(candidate_root, root)
                self.assertEqual(candidate_head, git("rev-parse", "HEAD"))
            pm.check_checkout = checkout_checked
            stdout, stderr = io.StringIO(), io.StringIO()
            argv = ["prospective_history_preflight", "--root", str(root), "--event", str(event)]
            with patch.object(sys,"argv",argv), patch.dict(sys.modules,{fm.__name__:fm,pm.__name__:pm}), redirect_stdout(stdout), redirect_stderr(stderr):
                code = cli.main()
            return code, stdout.getvalue(), stderr.getvalue(), before == snapshot(), (base,head,preview)

    def test_cli_output_is_diagnostic_and_preserves_git_and_event(self):
        code, stdout, stderr, unchanged, hashes = self.invoke(True)
        self.assertEqual((code,stderr,unchanged),(0,"",True))
        value = json.loads(stdout)
        self.assertEqual((value["base_sha"],value["head_sha"],value["merge_preview_sha"]),hashes)
        self.assertEqual(value["historical_audit"],"indeterminate")
        self.assertEqual(value["protected_obligations"],{"OBL-011":"open-until-independently-proven"})
        for disputed in ("certification_authorized","publication_authorized","terminal_ready"):
            self.assertIs(value[disputed],False)

    def test_cli_error_has_no_success_payload_and_preserves_inputs(self):
        code, stdout, stderr, unchanged, _ = self.invoke(False)
        self.assertEqual((code,stdout,unchanged),(1,"",True))
        self.assertIn("PROSPECTIVE PREFLIGHT BLOCKED",stderr)
        self.assertIn("absent or not a regular tracked blob",stderr)

if __name__ == "__main__":
    unittest.main()
