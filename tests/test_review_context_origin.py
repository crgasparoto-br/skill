"""Synthetic controls for the informational origin path; not real session proof."""
import importlib
import sys
import unittest
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch

with patch.object(sys, "path", [str(Path(__file__).resolve().parents[1] / "scripts"), *sys.path]):
    origin = importlib.import_module("review_context_origin")

SUBJECT = {
    "identity": {"repository": "example/repo", "pull_request": 1, "issue": 2,
                 "head_sha": "a" * 40, "base_sha": "b" * 40, "merge_preview_sha": "c" * 40},
    "artifact_id": 4,
    "artifact_digest": "sha256:" + "d" * 64,
}
LEFT = origin.VerifiedOrigin("implementation", "issuer-1", "session-1", SUBJECT)
RIGHT = origin.VerifiedOrigin("audit", "issuer-2", "session-2", SUBJECT)


def fixture_reader(raw, *, role):
    if raw is None or raw.role != role:
        raise ValueError("untrusted")
    return raw


class OriginCheck(unittest.TestCase):
    def test_fail_closed_without_installed_reader_even_for_typed_caller_records(self):
        report = origin.inspect_pair(LEFT, RIGHT, subject=SUBJECT)
        self.assertEqual(report["state"], "not-automatically-proven")
        self.assertIn("no separately trusted", report["reason"])

    def test_simulated_role_bound_pair_matches_but_does_not_approve(self):
        report = origin.inspect_pair(LEFT, RIGHT, subject=SUBJECT, verify=fixture_reader)
        self.assertEqual(report["state"], "origin-pair-matched-informational")
        self.assertIn("operator declaration", report["next_step"])
        self.assertNotIn("approval", report)

    def test_five_negative_origin_classes(self):
        other_head = {**SUBJECT, "identity": {**SUBJECT["identity"], "head_sha": "e" * 40}}
        for case, record, reason in (
            ("absent", None, "are required"),
            ("untrusted", replace(RIGHT, role="implementation"), "could not be authenticated"),
            ("same-context", replace(RIGHT, context_id=LEFT.context_id), "same context"),
            ("swapped-subject", replace(RIGHT, subject={**SUBJECT, "artifact_id": 5}), "exact review subject"),
            ("old-head", replace(RIGHT, subject=other_head), "different HEAD"),
            ("same-issuer", replace(RIGHT, issuer=LEFT.issuer), "role-bound issuers"),
        ):
            with self.subTest(case=case):
                report = origin.inspect_pair(LEFT, record, subject=SUBJECT, verify=fixture_reader)
                self.assertEqual(report["state"], "not-automatically-proven")
                self.assertIn(reason, report["reason"])
