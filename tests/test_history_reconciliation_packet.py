"""Exercise the CLI boundary without issuing network or checks writes."""
import json
import os
import subprocess
import sys
import tempfile
import unittest
from hashlib import sha256
from pathlib import Path
from unittest.mock import patch

from scripts.history_reconciliation_packet import (
    REPOSITORY,
    _read_bounded,
    authenticated_get,
    packet_for,
)
from scripts.history_reconciliation_proof import ReconciliationError
from scripts.history_reconciliation_trigger import SESSION_PATH


class TestHistoryPacket(unittest.TestCase):
    def test_foreign_urls_paths_or_checkout_actions_are_rejected_without_subprocess(self):
        with patch("scripts.history_reconciliation_packet._read_bounded") as runner:
            for endpoint in [
                "/repos/another/skill/pulls/298",
                f"/repos/{REPOSITORY}/pulls/298?foo=bar",
                f"/repos/{REPOSITORY}/check-runs",
                f"/repos/{REPOSITORY}/git/ref/heads/feature",
            ]:
                with self.subTest(endpoint=endpoint), self.assertRaises(ReconciliationError):
                    authenticated_get(endpoint)
            runner.assert_not_called()

    def test_allowed_request_is_a_literal_authenticated_get(self):
        endpoint = f"/repos/{REPOSITORY}/pulls/298"
        with patch("scripts.history_reconciliation_packet._read_bounded", return_value=b'{"number":298}') as runner:
            self.assertEqual(authenticated_get(endpoint), {"number":298})
            self.assertEqual(runner.call_args.args[0],
                             ["gh","api","--hostname","github.com","--method","GET",endpoint])
            self.assertEqual(runner.call_args.kwargs, {"limit": 1048576, "timeout": 25})

    def test_unprotected_context_is_rejected_before_checkout_or_remote_get(self):
        with (
            patch.dict(os.environ, {"GITHUB_REPOSITORY": REPOSITORY, "GITHUB_EVENT_NAME": "issue_comment"}, clear=True),
            patch("scripts.history_reconciliation_packet.subprocess.run") as runner,
            self.assertRaisesRegex(ReconciliationError, "not a protected push"),
        ):
            packet_for(298, get=lambda _: self.fail("unexpected network"))
        runner.assert_not_called()


    def test_bounded_reader_accepts_exact_limit_and_rejects_extra_byte(self):
        self.assertEqual(_read_bounded([sys.executable, "-c", "print('abc')"], limit=4, timeout=5), b"abc\n")
        with self.assertRaisesRegex(ReconciliationError, "oversized"):
            _read_bounded([sys.executable, "-c", "print('abc')"], limit=3, timeout=5)

    def test_bounded_reader_fails_without_waiting_for_hung_child(self):
        with self.assertRaises(subprocess.TimeoutExpired):
            _read_bounded([sys.executable, "-c", "import time; time.sleep(10)"], limit=10, timeout=0.2)

    def test_bounded_reader_rejects_failed_process_even_if_body_is_valid(self):
        with self.assertRaises(subprocess.CalledProcessError):
            _read_bounded([sys.executable, "-c", "print('{}'); raise SystemExit(2)"], limit=20, timeout=5)

    def test_packet_serializes_exact_advisory_source_and_rejects_read_failures(self):
        d, m, h, p, tree = (x * 40 for x in "abcde")
        name = {"full_name": REPOSITORY}
        event = {"repository": name, "ref": "refs/heads/develop", "after": d,
                 "forced": False, "deleted": False}
        pr = {"number": 298, "state": "open", "draft": False, "changed_files": 0, "merge_commit_sha": p,
              "base": {"ref": "develop", "sha": d, "repo": name},
              "head": {"ref": f"reconcile/119-history/{m}", "sha": h, "repo": name}}
        records = {f"/git/commits/{oid}": {"sha": oid, "tree": {"sha": tree},
                                           "parents": [{"sha": v} for v in parents]}
                   for oid, parents in ((d, []), (m, []), (h, [d, m]), (p, [d, h]))}
        records["/pulls/298"] = pr
        records["/actions/runs/91/attempts/1"] = {
            "id": 91, "run_attempt": 1, "event": "push", "path": SESSION_PATH,
            "head_branch": "develop", "head_sha": d, "repository": name, "head_repository": name,
        }
        for ref, oid in (("develop", d), ("main", m)):
            records[f"/git/ref/heads/{ref}"] = {"ref": f"refs/heads/{ref}", "object": {"type": "commit", "sha": oid}}

        def read(path):
            self.assertTrue(path.startswith(f"/repos/{REPOSITORY}/"))
            return records[path.removeprefix(f"/repos/{REPOSITORY}")]

        with tempfile.TemporaryDirectory() as tmp:
            event_path = Path(tmp) / "event.json"
            event_path.write_text(json.dumps(event), encoding="utf-8")
            env = {"GITHUB_REPOSITORY": REPOSITORY, "GITHUB_EVENT_NAME": "push",
                   "GITHUB_REF": "refs/heads/develop", "GITHUB_WORKFLOW_SHA": d,
                   "GITHUB_WORKFLOW_REF": f"{REPOSITORY}/{SESSION_PATH}@refs/heads/develop",
                   "GITHUB_RUN_ID": "91", "GITHUB_RUN_ATTEMPT": "1", "GITHUB_EVENT_PATH": str(event_path)}
            with (
                patch.dict(os.environ, env, clear=True),
                patch("scripts.history_reconciliation_packet.subprocess.run",
                      return_value=subprocess.CompletedProcess([], 0, stdout=d + "\n")),
            ):
                result = packet_for(298, get=read)
                self.assertEqual(result["format"], "history-only-advisory-source-v1")
                source = result["source"]
                self.assertEqual(sha256(source["utf8"].encode()).hexdigest(), source["sha256"])
                self.assertEqual(json.loads(source["utf8"])["preview"]["sha"], p)
                records["/pulls/298"] = {}
                with self.assertRaisesRegex(ReconciliationError, "malformed"):
                    packet_for(298, get=read)
