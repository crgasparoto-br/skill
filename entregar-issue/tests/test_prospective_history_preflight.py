"""Focused contract tests for read-only prospective history preflight."""
import hashlib
import json
import subprocess
import sys
import tempfile
import types
import unittest
from pathlib import Path
from unittest.mock import patch

import prospective_history_preflight as preflight

BASE, HEAD, PREVIEW = "a" * 40, "b" * 40, "c" * 40
ROOT, EVENT = Path("unused-root"), Path("unused-event")
REPO, ISSUE, PR, BRANCH, OBLIGATION = "owner/project", 61, 62, "develop", "OBL-011"
POLICY = {**preflight.INVARIANTS, "repository": REPO, "issue_number": ISSUE, "pull_request_number": PR,
          "base_ref": BRANCH, "protected_obligations": [OBLIGATION]}
RAW = json.dumps(POLICY).encode()
OID = hashlib.sha1(b"blob " + str(len(RAW)).encode() + b"\0" + RAW).hexdigest()
LIVE = (REPO, PR, ISSUE, HEAD, BASE)
ENTRY = f"100644 blob {OID}\t{preflight.POLICY_PATH}\0".encode()

class PreflightTests(unittest.TestCase):
    def run_eligible(self, *, live=LIVE, raw=RAW, preview=PREVIEW):
        pm = types.ModuleType("prepare_actions_handoff")
        pm.check_checkout = lambda root, head: None
        pm.read_event = lambda event, ref: live
        hm = types.ModuleType("handoff_merge_preview")
        def require_live(*args):
            if isinstance(preview, Exception):
                raise preview
            return preview
        vars(hm).update({"_event_identity": lambda *args: ("d" * 40, "develop"), "_live_preview": require_live})
        with (
            patch.dict(sys.modules, {pm.__name__: pm, hm.__name__: hm}),
            patch.object(preflight, "read_base_policy", return_value=raw) as read,
        ):
            result = preflight.eligibility(ROOT, EVENT)
            read.assert_called_once_with(ROOT, BASE)
            return result

    def test_eligible_receipt_is_never_certification(self):
        result = self.run_eligible()
        self.assertEqual(result["merge_preview_sha"], PREVIEW)
        self.assertEqual(result["historical_audit"], "indeterminate")
        self.assertEqual(result["protected_obligations"], {OBLIGATION: "open-until-independently-proven"})
        self.assertEqual(result["policy_sha256"], hashlib.sha256(RAW).hexdigest())
        for flag in ("certification_authorized", "publication_authorized", "terminal_ready"):
            self.assertIs(result[flag], False)

    def test_neighboring_pull_request_and_foreign_repository_are_out_of_scope(self):
        for live in [(REPO, 10, ISSUE, HEAD, BASE),
                     ("another/project", PR, ISSUE, HEAD, BASE)]:
            with self.subTest(live=live), self.assertRaisesRegex(ValueError, "not applicable"):
                self.run_eligible(live=live)

    def test_cannot_fall_back_to_event_preview(self):
        with self.assertRaisesRegex(ValueError, "identity drift"):
            self.run_eligible(preview=ValueError("identity drift"))

    def test_no_tracked_base_policy_despite_possible_candidate_policy(self):
        with patch.object(preflight, "git_read", return_value=b"") as git:
            with self.assertRaisesRegex(ValueError, "absent"):
                preflight.read_base_policy(ROOT, BASE)
            git.assert_called_once_with(ROOT, "ls-tree", "-z", BASE, "--", preflight.POLICY_PATH)

    def test_rejects_symlink_and_mismatched_blob_bytes(self):
        with (
            patch.object(preflight, "git_read", return_value=ENTRY.replace(b"100644", b"120000")),
            self.assertRaisesRegex(ValueError, "regular tracked"),
        ):
            preflight.read_base_policy(ROOT, BASE)
        with (
            patch.object(preflight, "git_read", side_effect=[ENTRY, RAW + b" "]),
            self.assertRaisesRegex(ValueError, "do not match"),
        ):
            preflight.read_base_policy(ROOT, BASE)

    def test_base_read_uses_exact_tree_and_blob(self):
        with patch.object(preflight, "git_read", side_effect=[ENTRY, RAW]) as git:
            self.assertEqual(preflight.read_base_policy(ROOT, BASE), RAW)
        self.assertEqual(git.call_args_list[0].args, (ROOT, "ls-tree", "-z", BASE, "--", preflight.POLICY_PATH))
        self.assertEqual(git.call_args_list[1].args, (ROOT, "cat-file", "blob", OID))

    def test_real_git_excludes_candidate_and_worktree_policy(self):
        with tempfile.TemporaryDirectory() as path:
            root = Path(path)

            def git(*args):
                return subprocess.check_output(["git", *args], cwd=root).strip().decode()

            git("init", "-q")
            git("-c", "user.name=fixture", "-c", "user.email=fixture@example.invalid",
                "commit", "-qm", "base without policy", "--allow-empty")
            base = git("rev-parse", "HEAD")
            policy_path = root / preflight.POLICY_PATH
            policy_path.parent.mkdir(parents=True)
            policy_path.write_bytes(RAW)
            git("add", preflight.POLICY_PATH)
            git("-c", "user.name=fixture", "-c", "user.email=fixture@example.invalid",
                "commit", "-qm", "separate policy commit")
            policy_commit = git("rev-parse", "HEAD")
            policy_path.write_bytes(b"working tree must not be read")
            with self.assertRaisesRegex(ValueError, "absent"):
                preflight.read_base_policy(root, base)
            self.assertEqual(preflight.read_base_policy(root, policy_commit), RAW)

    def test_rejects_weakening_and_unknown_fields(self):
        for override in ({"historical_audit":"verified-no-rejection"}, {"foreign_audit":"reuse-another-pr"},
                         {"recovered_original":"ignore"}, {"closed_obligations":[OBLIGATION]},
                         {"activation":"allowed"}, {"unknown":1}, {"schema_version": True}):
            with self.subTest(override=override), self.assertRaisesRegex(ValueError, "unsupported"):
                self.run_eligible(raw=json.dumps({**POLICY, **override}).encode())

    def test_protected_obligations_are_nonempty_unique_and_well_formed(self):
        for value in ([], [OBLIGATION, OBLIGATION], ["any"], None):
            with self.subTest(value=value), self.assertRaisesRegex(ValueError, "protected obligations"):
                self.run_eligible(raw=json.dumps({**POLICY, "protected_obligations": value}).encode())

    def test_duplicate_policy_key_rejected_before_semantic_check(self):
        with self.assertRaisesRegex(ValueError, "duplicate JSON key"):
            self.run_eligible(raw=b'{"rule":"another","rule":"prospective-history-v1"}')

if __name__ == "__main__":
    unittest.main()
