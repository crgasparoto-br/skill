from __future__ import annotations

import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts/derive_stage_context.py"
IDENTITY = {"repository": "owner/repo", "head_sha": "a" * 40, "base_sha": "b" * 40}
SOURCES = {"identidade remota exact-head": "a" * 40, "source-manifest.json": {"files": []}, "requirements-rederivation.json": {"requirements": []}}


class ReadonlyStageContextTests(unittest.TestCase):
    def run_cli(self, stage="1", identity=None, sources=None, frozen=None, version=None):
        with tempfile.TemporaryDirectory() as raw_temp:
            temp = Path(raw_temp)
            (temp / "identity.json").write_text(json.dumps(identity or IDENTITY))
            (temp / "sources.json").write_text(json.dumps(sources if sources is not None else SOURCES))
            args = [sys.executable, str(SCRIPT), "--stage", stage, "--identity", str(temp / "identity.json"),
                    "--sources", str(temp / "sources.json"), "--out", str(temp / "context.json")]
            if frozen is not None:
                (temp / "frozen.json").write_text(json.dumps(frozen))
                args += ["--frozen-identity", str(temp / "frozen.json")]
            if version is not None:
                args += ["--contract-version", version]
            completed = subprocess.run(args, capture_output=True, text=True, check=False)
            output = json.loads((temp / "context.json").read_text()) if (temp / "context.json").exists() else None
            return completed, output

    def test_identity_and_sources_derive_ready_read_only_context(self):
        completed, output = self.run_cli()
        self.assertEqual(completed.returncode, 0, completed.stdout + completed.stderr)
        self.assertEqual(output["status"], "READY")
        self.assertEqual(output["stage"], "identity-sources")
        self.assertEqual(output["write_owner"], "auditar-issue-read-only")
        self.assertIn("identity-freeze", output["gates"])
        self.assertEqual(output["next_action"], "congelar tres deltas e rederivar requisitos")

    def test_missing_required_source_is_unknown(self):
        sources = {key: value for key, value in SOURCES.items() if key != "requirements-rederivation.json"}
        completed, output = self.run_cli(sources=sources)
        self.assertEqual(completed.returncode, 0, completed.stdout + completed.stderr)
        self.assertEqual(output["status"], "UNKNOWN")
        self.assertIn("requirements-rederivation.json", output["reason"])

    def test_material_identity_change_blocks_resume(self):
        frozen = dict(IDENTITY, head_sha="c" * 40)
        completed, output = self.run_cli(frozen=frozen)
        self.assertEqual(completed.returncode, 0, completed.stdout + completed.stderr)
        self.assertEqual(output["status"], "BLOCK")
        self.assertIn("identity-diverges:head_sha", output["reason"])

    def test_contract_version_mismatch_blocks(self):
        _completed, output = self.run_cli(version="1999-01-01.1")
        self.assertEqual(output["status"], "BLOCK")
        self.assertIn("contract-version-diverges", output["reason"])

    def test_unknown_stage_is_rejected(self):
        completed, _output = self.run_cli(stage="99")
        self.assertNotEqual(completed.returncode, 0)
        self.assertIn("unknown audit stage", completed.stderr)


if __name__ == "__main__":
    unittest.main()
