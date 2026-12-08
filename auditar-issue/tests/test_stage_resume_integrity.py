from __future__ import annotations

import hashlib
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

SCRIPT = Path(__file__).resolve().parents[1] / "scripts/derive_stage_context.py"
IDENTITY = {"repository": "owner/repo", "head_sha": "a" * 40, "base_sha": "b" * 40}
SOURCES = {
    "identidade remota exact-head": "a" * 40,
    "source-manifest.json": {"files": []},
    "requirements-rederivation.json": {"requirements": []},
}


class ResumeIntegrityTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)

    def invoke(self, sources, *extra):
        root = self.root
        (root / "identity.json").write_text(json.dumps(IDENTITY))
        (root / "sources.json").write_text(json.dumps(sources))
        output = root / "out.json"
        output.unlink(missing_ok=True)
        reply = subprocess.run(
            [
                sys.executable,
                str(SCRIPT),
                "--stage",
                "1",
                "--identity",
                str(root / "identity.json"),
                "--sources",
                str(root / "sources.json"),
                "--out",
                str(output),
                *extra,
            ],
            capture_output=True,
            text=True,
            check=False,
        )
        return reply, json.loads(output.read_text()) if output.exists() else None

    def frozen(self):
        first, context = self.invoke(SOURCES)
        self.assertEqual(first.returncode, 0, first.stderr)
        self.assertEqual(context["status"], "READY")
        checkpoint = self.root / "checkpoint.json"
        checkpoint.write_text(json.dumps(context["checkpoint"]))
        return checkpoint, hashlib.sha256(checkpoint.read_bytes()).hexdigest()

    def test_resume_requires_prior_checkpoint(self):
        reply, result = self.invoke(SOURCES, "--resume")
        self.assertEqual(reply.returncode, 0, reply.stderr)
        self.assertEqual(result["status"], "UNKNOWN")

    def test_identical_resume_stays_unknown_and_material_drift_blocks(self):
        checkpoint, digest = self.frozen()
        for changed in (False, True):
            with self.subTest(changed=changed):
                sources = dict(SOURCES)
                if changed:
                    sources["source-manifest.json"] = {"files": ["fixture"]}
                reply, result = self.invoke(
                    sources,
                    "--resume",
                    "--resume-checkpoint",
                    str(checkpoint),
                    "--resume-checkpoint-sha256",
                    digest,
                )
                self.assertEqual(reply.returncode, 0, reply.stderr)
                self.assertEqual(result["status"], "BLOCK" if changed else "UNKNOWN")
                self.assertNotIn("material_sources", result["checkpoint"])
                if not changed:
                    self.assertEqual(result["reason"], "resume-checkpoint-origin-unverified")
                    self.assertEqual(result["next_action"], "restart-independent-audit-from-source-collection")

    def test_resume_refuses_bytes_that_do_not_match_pinned_digest(self):
        checkpoint, digest = self.frozen()
        checkpoint.write_bytes(checkpoint.read_bytes() + b"\n")
        reply, result = self.invoke(
            SOURCES,
            "--resume",
            "--resume-checkpoint",
            str(checkpoint),
            "--resume-checkpoint-sha256",
            digest,
        )
        self.assertNotEqual(reply.returncode, 0)
        self.assertIn("digest mismatch", reply.stderr)
        self.assertIsNone(result)


if __name__ == "__main__":
    unittest.main()
