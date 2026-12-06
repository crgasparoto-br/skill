"""Exercise the CLI boundary without issuing network or checks writes."""
import os
import subprocess
import unittest
from unittest.mock import patch

from scripts.history_reconciliation_packet import (
    REPOSITORY,
    authenticated_get,
    packet_for,
)
from scripts.history_reconciliation_proof import ReconciliationError


class TestHistoryPacket(unittest.TestCase):
    def test_foreign_urls_paths_or_checkout_actions_are_rejected_without_subprocess(self):
        with patch("scripts.history_reconciliation_packet.subprocess.run") as runner:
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
        mock = subprocess.CompletedProcess([],0,stdout=b'{"number":298}')
        with patch("scripts.history_reconciliation_packet.subprocess.run", return_value=mock) as runner:
            self.assertEqual(authenticated_get(endpoint), {"number":298})
            self.assertEqual(runner.call_args.args[0],
                             ["gh","api","--hostname","github.com","--method","GET",endpoint])
            self.assertTrue(runner.call_args.kwargs["check"])

    def test_unprotected_context_is_rejected_before_checkout_or_remote_get(self):
        with (
            patch.dict(os.environ, {"GITHUB_REPOSITORY": REPOSITORY, "GITHUB_EVENT_NAME": "issue_comment"}, clear=True),
            patch("scripts.history_reconciliation_packet.subprocess.run") as runner,
            self.assertRaisesRegex(ReconciliationError, "not a protected push"),
        ):
            packet_for(298, get=lambda _: self.fail("unexpected network"))
        runner.assert_not_called()
