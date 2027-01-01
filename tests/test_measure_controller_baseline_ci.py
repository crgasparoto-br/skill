"""Local controls of hosted measurement identity; no measurement or remote call."""
from __future__ import annotations

import os
import runpy
import sys
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "measure_controller_baseline_ci.py"


class MeasureControllerBaselineIdentityTest(unittest.TestCase):
    def test_hosted_positive_env_and_preflight_before_measurement(self):
        module = runpy.run_path(str(SCRIPT))
        main = module["main"]
        for field in ("GITHUB_RUN_ID", "GITHUB_RUN_ATTEMPT"):
            for invalid in (None, "", "0", "-1", "1.0", " 2", "٢", "²"):
                with self.subTest(field=field, invalid=invalid):
                    env = {"GITHUB_ACTIONS": "true", "GITHUB_RUN_ID": "1", "GITHUB_RUN_ATTEMPT": "2"}
                    if invalid is None:
                        del env[field]
                    else:
                        env[field] = invalid
                    suite = Mock()
                    with (
                        patch.dict(os.environ, env, clear=True),
                        patch.object(sys, "argv", [str(SCRIPT)]),
                        patch.dict(main.__globals__, {"run_suite": suite}),
                        self.assertRaisesRegex(SystemExit, field),
                    ):
                        main()
                    suite.assert_not_called()
        with patch.dict(os.environ, {"GITHUB_RUN_ID": "1", "GITHUB_RUN_ATTEMPT": "2"}, clear=True):
            self.assertEqual(module["positive_env"]("GITHUB_RUN_ID"), 1)
            self.assertEqual(module["positive_env"]("GITHUB_RUN_ATTEMPT"), 2)

    def test_local_identity_needs_no_hosted_run_or_attempt(self):
        module = runpy.run_path(str(SCRIPT))
        identity = module["identity"]
        with patch.dict(os.environ, {}, clear=True), patch.dict(
            identity.__globals__, {"git": lambda *_: "a" * 40},
        ):
            value = identity(Path("."), 1.0)
        self.assertEqual(value["environment"]["runner"], "local")
        self.assertIsNone(value["workflow"])
