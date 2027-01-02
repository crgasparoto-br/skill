"""Local controls of hosted measurement identity; no measurement or remote call."""
from __future__ import annotations

import json
import os
import runpy
import subprocess
import sys
import unittest
import xml.etree.ElementTree as ET
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import Mock, patch

import yaml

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
            value = identity(Path(), 1.0)
        self.assertEqual(value["environment"]["runner"], "local")
        self.assertIsNone(value["workflow"])


    def test_hosted_embedding_preserves_case_identity_and_binds_each_suite(self):
        module = runpy.run_path(str(SCRIPT))
        with TemporaryDirectory() as temp:
            junit = Path(temp) / "original.xml"
            junit.write_text('<testsuites><testsuite><testcase name="a"/></testsuite><testsuite>'
                             '<testcase name="b"/></testsuite></testsuites>', encoding="utf-8")
            module["embed_subject"](junit, "a" * 40, "b" * 40, {"run_id": 1, "attempt": 2})
            suites = ET.parse(junit).getroot().findall("testsuite")
            self.assertEqual(len(suites), 2)
            for suite, name in zip(suites, ("a", "b"), strict=True):
                self.assertEqual(suite.find("testcase").get("name"), name)
                props = [(item.get("name"), item.get("value")) for item in suite.findall("properties/property")]
                self.assertEqual(props, [
                    ("skill.subject_sha", "a" * 40), ("skill.tree_sha", "b" * 40),
                    ("skill.run_id", "1"), ("skill.run_attempt", "2"),
                ])

    @staticmethod
    def direct_env(temp):
        subject = "a" * 40
        event = temp.parent / "event.json"
        event.write_text(json.dumps({"ref": "refs/heads/main", "repository": {"full_name": "crgasparoto-br/skill"},
                                     "inputs": {"direct_main": "true", "expected_sha": subject}}), encoding="utf-8")
        return {
            "GITHUB_ACTIONS": "true", "GITHUB_EVENT_NAME": "workflow_dispatch", "GITHUB_EVENT_PATH": str(event),
            "GITHUB_REF": "refs/heads/main", "RUNNER_ENVIRONMENT": "github-hosted",
            "RUNNER_OS": "Linux", "RUNNER_ARCH": "X64", "GITHUB_REPOSITORY": "crgasparoto-br/skill",
            "GITHUB_WORKFLOW_REF": "crgasparoto-br/skill/.github/workflows/controller-baseline.yml@refs/heads/main",
            "GITHUB_WORKFLOW_SHA": subject, "GITHUB_SHA": subject, "GITHUB_RUN_ID": "1", "GITHUB_RUN_ATTEMPT": "1",
            "GITHUB_WORKFLOW": "Measure controller baseline", "GITHUB_JOB": "measure",
            "CONTROLLER_BASELINE_DIRECT_MAIN": "true", "CONTROLLER_BASELINE_EXPECTED_SHA": subject,
            "ImageOS": "ubuntu26", "ImageVersion": "20261214.36.1", "RUNNER_TEMP": str(temp),
        }

    @staticmethod
    def direct_git(_root, *args):
        return {
            ("rev-parse", "HEAD"): "a" * 40,
            ("rev-parse", "refs/remotes/origin/main"): "a" * 40,
            ("rev-parse", "HEAD^{tree}"): "b" * 40,
            ("status", "--porcelain", "--untracked-files=all"): "",
            ("status", "--porcelain", "--untracked-files=no"): "",
        }[args]

    def test_direct_main_rejects_incompatible_identity_before_suite(self):
        module = runpy.run_path(str(SCRIPT))
        main = module["main"]
        with TemporaryDirectory() as directory:
            temp = Path(directory)
            root, runner_temp = temp / "repo", temp / "runner"
            root.mkdir()
            runner_temp.mkdir()
            cases = {
                "GITHUB_REF": "refs/heads/develop", "GITHUB_EVENT_NAME": "push",
                "GITHUB_RUN_ATTEMPT": "2", "GITHUB_SHA": "b" * 40,
                "GITHUB_WORKFLOW_SHA": "b" * 40, "RUNNER_ENVIRONMENT": "self-hosted",
                "CONTROLLER_BASELINE_EXPECTED_SHA": "", "GITHUB_BASE_REF": "develop",
                "PYTEST_ADDOPTS": "-k one", "PYTEST_PLUGINS": "plugin", "GITHUB_JOB": "other",
                "ImageOS": "UNKNOWN", "ImageVersion": "UNKNOWN",
            }
            for field, value in cases.items():
                with self.subTest(field=field):
                    suite = Mock()
                    env = {**self.direct_env(runner_temp), field: value}
                    with (
                        patch.dict(os.environ, env, clear=True),
                        patch.object(sys, "argv", [str(SCRIPT), "--root", str(root)]),
                        patch.dict(main.__globals__, {"git": self.direct_git, "run_suite": suite}),
                        patch("platform.system", return_value="Linux"), patch("platform.machine", return_value="x86_64"),
                        patch("platform.python_version", return_value="3.12.16"),
                        self.assertRaisesRegex(SystemExit, "direct-main"),
                    ):
                        main()
                    suite.assert_not_called()
            self.assertEqual(list(runner_temp.iterdir()), [])

    def test_direct_main_profile_is_source_bound_and_output_is_fresh(self):
        module = runpy.run_path(str(SCRIPT))
        preflight = module["direct_preflight"]
        with TemporaryDirectory() as directory:
            temp = Path(directory)
            root, runner_temp = temp / "repo", temp / "runner"
            root.mkdir()
            runner_temp.mkdir()
            for name in module["DIRECT_CONFIG"]:
                path = root / name
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_bytes((SCRIPT.parents[1] / name).read_bytes())
            fixture_distribution = SimpleNamespace(metadata={"Name": "pytest"}, version="1.0")
            with (
                patch.dict(os.environ, self.direct_env(runner_temp), clear=True),
                patch.dict(preflight.__globals__, {"git": self.direct_git}),
                patch("importlib.metadata.distributions", return_value=[fixture_distribution]),
                patch("platform.system", return_value="Linux"), patch("platform.machine", return_value="x86_64"),
                patch("platform.python_version", return_value="3.12.16"),
            ):
                identity, output = preflight(root)
                self.assertEqual((identity["base_ref"], identity["base_sha"]), ("main", "a" * 40))
                self.assertEqual(identity["tree_sha"], "b" * 40)
                self.assertEqual(identity["cohort"], module["DIRECT_COHORT"])
                self.assertEqual(identity["parallelism"], 1)
                self.assertEqual(identity["cache_policy"], module["DIRECT_CACHE"])
                self.assertIn("-n 0 -p no:cacheprovider", identity["command"])
                self.assertEqual(output, runner_temp / module["DIRECT_OUTPUT"])
                self.assertEqual(list(output.iterdir()), [])
                module["verify_direct_postflight"](root, identity)
                path = root / "pytest.ini"
                path.write_bytes(path.read_bytes() + b"\\n")
                with self.assertRaisesRegex(SystemExit, "mudaram"):
                    module["verify_direct_postflight"](root, identity)
                path.write_bytes((SCRIPT.parents[1] / "pytest.ini").read_bytes())
                with self.assertRaisesRegex(SystemExit, "não é novo"):
                    preflight(root)
                for name in module["DIRECT_FILES"]:
                    (output / name).write_bytes(b"fixture")
                module["verify_direct_outputs"](output)
                with (
                    patch.dict(preflight.__globals__, {"DIRECT_MAX_BYTES": 8}),
                    self.assertRaisesRegex(SystemExit, "excedem"),
                ):
                    module["verify_direct_outputs"](output)
                (output / "stale.json").write_bytes(b"fixture")
                with self.assertRaisesRegex(SystemExit, "inválido"):
                    module["verify_direct_outputs"](output)


    def test_direct_main_rejects_tracked_drift_outside_configuration(self):
        module = runpy.run_path(str(SCRIPT))
        with TemporaryDirectory() as directory:
            root = Path(directory)
            for name in module["DIRECT_CONFIG"]:
                path = root / name
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_bytes((SCRIPT.parents[1] / name).read_bytes())
            tracked = root / "tracked-test.py"
            tracked.write_text("value = 1\n", encoding="utf-8")
            subprocess.run(["git", "init", "-q"], cwd=root, check=True)
            subprocess.run(["git", "config", "user.email", "test@example.invalid"], cwd=root, check=True)
            subprocess.run(["git", "config", "user.name", "Test"], cwd=root, check=True)
            subprocess.run(["git", "add", "."], cwd=root, check=True)
            subprocess.run(["git", "commit", "-qm", "fixture"], cwd=root, check=True)
            fixture_distribution = SimpleNamespace(metadata={"Name": "pytest"}, version="1.0")
            with patch("importlib.metadata.distributions", return_value=[fixture_distribution]):
                profile = module["direct_profile"](root)
                data = {"subject_sha": module["git"](root, "rev-parse", "HEAD"),
                        "tree_sha": module["git"](root, "rev-parse", "HEAD^{tree}"), **profile}
                module["verify_direct_postflight"](root, data)
                tracked.write_text("value = 2\n", encoding="utf-8")
                self.assertEqual(module["git"](root, "rev-parse", "HEAD"), data["subject_sha"])
                self.assertEqual(module["git"](root, "rev-parse", "HEAD^{tree}"), data["tree_sha"])
                self.assertEqual(module["direct_profile"](root), profile)
                with self.assertRaisesRegex(SystemExit, "mudaram"):
                    module["verify_direct_postflight"](root, data)

    def test_direct_main_failed_suite_does_not_publish_baseline(self):
        module = runpy.run_path(str(SCRIPT))
        main = module["main"]
        with TemporaryDirectory() as directory:
            output = Path(directory) / "output"
            output.mkdir()
            suite, later_report = Mock(return_value=(1, 1.0, "failed")), Mock()
            with (
                patch.dict(os.environ, self.direct_env(output), clear=True),
                patch.object(sys, "argv", [str(SCRIPT)]),
                patch.dict(main.__globals__, {
                    "direct_preflight": Mock(return_value=({}, output)), "run_suite": suite,
                    "verify_direct_postflight": Mock(),
                }),
                patch("subprocess.run", later_report),
            ):
                self.assertEqual(main(), 1)
            suite.assert_called_once()
            later_report.assert_not_called()
            self.assertEqual(list(output.iterdir()), [])

    def test_direct_main_workflow_cache_and_upload_are_exclusive(self):
        workflow = yaml.safe_load((SCRIPT.parents[1] / ".github/workflows/controller-baseline.yml").read_text())
        job = workflow["jobs"]["measure"]
        steps = {step["name"]: step for step in job["steps"]}
        direct_setup = steps["Set up Python without Actions cache"]
        self.assertEqual(direct_setup["if"], "${{ inputs.direct_main }}")
        self.assertNotIn("cache", direct_setup["with"])
        self.assertEqual(steps["Set up Python"]["if"], "${{ !inputs.direct_main }}")
        direct_install = steps["Install test dependencies without pip cache"]
        self.assertEqual(direct_install["if"], "${{ inputs.direct_main }}")
        self.assertEqual(direct_install["env"], {"PIP_NO_CACHE_DIR": "1"})
        self.assertEqual(direct_install["run"], steps["Install test dependencies from lockfiles"]["run"])
        self.assertEqual(steps["Install test dependencies from lockfiles"]["if"], "${{ !inputs.direct_main }}")
        self.assertEqual(steps["Upload controller baseline"]["if"], "${{ always() && !inputs.direct_main }}")
        direct_upload = steps["Upload direct-main controller baseline"]
        self.assertEqual(direct_upload["if"], "${{ success() && inputs.direct_main }}")
        self.assertEqual(direct_upload["with"]["retention-days"], 90)
        self.assertEqual(job["timeout-minutes"], 20)
        self.assertEqual({Path(line).name for line in direct_upload["with"]["path"].splitlines()},
                         runpy.run_path(str(SCRIPT))["DIRECT_FILES"])
