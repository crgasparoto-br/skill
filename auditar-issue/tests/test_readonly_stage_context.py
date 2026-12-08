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
    def run_cli(self, stage="1", identity=None, sources=None, frozen=None, version=None, delivery_mode=None, delivery_phase=None):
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
            if delivery_mode is not None:
                args += ["--delivery-mode", delivery_mode]
            if delivery_phase is not None:
                args += ["--delivery-phase", delivery_phase]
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

    def test_null_required_source_is_unknown(self):
        _completed, output = self.run_cli(sources=dict(SOURCES, **{"source-manifest.json": None}))
        self.assertEqual(output["status"], "UNKNOWN")
        self.assertIn("source-manifest.json", output["reason"])

    def test_merge_preview_change_blocks_resume(self):
        live = dict(IDENTITY, merge_preview_sha="c" * 40)
        frozen = dict(live, merge_preview_sha="d" * 40)
        _completed, output = self.run_cli(identity=live, frozen=frozen)
        self.assertEqual(output["status"], "BLOCK")
        self.assertIn("identity-diverges:merge_preview_sha", output["reason"])

    def test_same_merge_preview_allows_resume(self):
        live = dict(IDENTITY, merge_preview_sha="c" * 40)
        _completed, output = self.run_cli(identity=live, frozen=live)
        self.assertEqual(output["status"], "READY")

    def test_documented_gate_preflight_identity_drives_cli(self):
        doc = (ROOT / "references/stage-context.md").read_text(encoding="utf-8")
        example = json.loads(doc.split("```json\n", 1)[1].split("\n```", 1)[0])
        sources = {name: {"fixture": True} for name in example["required_sources"]}
        completed, output = self.run_cli(stage="2", identity=example["identity"], sources=sources)
        self.assertEqual(completed.returncode, 0, completed.stdout + completed.stderr)
        self.assertEqual(output["status"], "READY", output["reason"])

    def test_frozen_preview_removed_blocks_resume(self):
        _completed, output = self.run_cli(frozen=dict(IDENTITY, merge_preview_sha="d" * 40))
        self.assertEqual(output["status"], "BLOCK")
        self.assertIn("identity-diverges:merge_preview_sha", output["reason"])

    def test_explicit_empty_checkpoint_blocks_resume(self):
        _completed, output = self.run_cli(frozen={})
        self.assertEqual(output["status"], "BLOCK")
        self.assertIn("identity-diverges:repository", output["reason"])

    def test_known_identity_drift_blocks_even_with_source_unavailable(self):
        _completed, output = self.run_cli(
            sources=dict(SOURCES, **{"source-manifest.json": None}),
            frozen=dict(IDENTITY, head_sha="d" * 40),
        )
        self.assertEqual(output["status"], "BLOCK")
        self.assertIn("identity-diverges:head_sha", output["reason"])

    def test_malformed_optional_preview_blocks(self):
        _completed, output = self.run_cli(identity=dict(IDENTITY, merge_preview_sha="main"))
        self.assertEqual(output["status"], "BLOCK")
        self.assertIn("identity-without-immutable-merge-preview-sha", output["reason"])

    def test_emitted_identity_can_drive_the_next_cli_resume(self):
        live = dict(IDENTITY, merge_preview_sha="c" * 40)
        _completed, first = self.run_cli(identity=live)
        self.assertEqual(first["identity"], live)
        _completed, resumed = self.run_cli(identity=live, frozen=first["identity"])
        self.assertEqual(resumed["status"], "READY")
        _completed, changed = self.run_cli(
            identity=dict(live, merge_preview_sha="d" * 40), frozen=first["identity"]
        )
        self.assertEqual(changed["status"], "BLOCK")
        self.assertIn("identity-diverges:merge_preview_sha", changed["reason"])

    def test_optional_preview_is_not_added_when_legacy_input_omits_it(self):
        _completed, output = self.run_cli()
        self.assertEqual(output["identity"], IDENTITY)

    def test_delivery_routes_consume_only_their_canonical_source(self):
        common = {"identidade reconsultada": {}, "parecer": {}, "validate_verdict_header.py": {}}
        for mode, expected, other in (
            ("independent", "external-audit.json", "controller-audit-report.json"),
            ("controller", "controller-audit-report.json", "external-audit.json"),
        ):
            with self.subTest(mode=mode):
                _, ready = self.run_cli(stage="7", sources={**common, expected: {}}, delivery_mode=mode)
                self.assertEqual(ready["status"], "READY")
                self.assertIn(expected, ready["required_sources"])
                self.assertNotIn(other, ready["required_sources"])
                _, blocked = self.run_cli(stage="7", sources={**common, other: {}}, delivery_mode=mode)
                self.assertEqual(blocked["status"], "UNKNOWN")
                self.assertEqual(blocked["reason"], "missing-required-source:" + expected)

    def test_delivery_mode_is_not_guessed_even_with_both_envelopes(self):
        sources = {"identidade reconsultada": {}, "parecer": {}, "validate_verdict_header.py": {},
                   "external-audit.json": {}, "controller-audit-report.json": {}}
        _, output = self.run_cli(stage="7", sources=sources)
        self.assertEqual(output["status"], "UNKNOWN")
        self.assertEqual(output["reason"], "missing-required-source:delivery-mode")

    def test_delivery_preparation_does_not_require_its_own_outputs(self):
        sources = {"identidade reconsultada": {}, "validate_verdict_header.py": {}}
        _, prep = self.run_cli(stage="7", sources=sources, delivery_mode="independent", delivery_phase="prepare")
        self.assertEqual(prep["status"], "READY")
        self.assertEqual(prep["delivery_phase"], "prepare")
        self.assertEqual(prep["next_action"], "preparar-parecer-e-envelope-local-sem-entregar")
        self.assertNotIn("parecer", prep["required_sources"])
        _, final = self.run_cli(stage="7", sources=sources, delivery_mode="independent", delivery_phase="finalize")
        self.assertEqual(final["status"], "UNKNOWN")
        self.assertEqual(final["required_sources"][-2:], ["validate_verdict_header.py", "external-audit.json"])
        done = dict(sources, parecer={}, **{"external-audit.json": {}})
        _, final = self.run_cli(stage="7", sources=done, delivery_mode="independent", delivery_phase="finalize")
        self.assertEqual(final["status"], "READY")

    def test_preparation_does_not_override_known_identity_drift(self):
        live = dict(IDENTITY, merge_preview_sha="d" * 40)
        frozen = dict(live, merge_preview_sha="c" * 40)
        _, output = self.run_cli(stage="7", identity=live, frozen=frozen,
                                 sources={"identidade reconsultada": {}},
                                 delivery_mode="controller", delivery_phase="prepare")
        self.assertEqual(output["status"], "BLOCK")
        self.assertIn("identity-diverges:merge_preview_sha", output["reason"])

    def test_unknown_stage_is_rejected(self):
        completed, _output = self.run_cli(stage="99")
        self.assertNotEqual(completed.returncode, 0)
        self.assertIn("unknown audit stage", completed.stderr)


if __name__ == "__main__":
    unittest.main()
