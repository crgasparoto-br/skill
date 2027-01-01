from __future__ import annotations

import errno
import importlib.util
import json
import os
import runpy
import signal
import stat
import struct
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
CLI = ROOT / "scripts/controller_cli.py"

class ControllerContextTests(unittest.TestCase):
    @unittest.skipUnless(
        sys.platform == "linux" and importlib.util.find_spec("resource") is not None
        and hasattr(signal, "SIGXFSZ"),
        "requires Linux atomic context writes and a file-size limit",
    )
    def test_failed_advance_preserves_exact_context_and_can_resume_once(self):
        with tempfile.TemporaryDirectory() as raw_temp:
            temp = Path(raw_temp)
            out = temp / "controller-context.json"
            init = [
                "init-context", "--repository", "owner/repo", "--repository-path", str(temp),
                "--issue", "1", "--base-ref", "main", "--branch", "issue-1",
                "--controller-context-id", "contexto-auditação", "--out", str(out),
            ]
            subprocess.run([
                sys.executable, "-c",
                "import os, runpy, sys; os.umask(0o027); "
                "sys.path.insert(0, os.path.dirname(sys.argv[1])); "
                "del sys.argv[0]; runpy.run_path(sys.argv[0], run_name='__main__')",
                str(CLI), *init,
            ], check=True, capture_output=True, text=True)
            self.assertEqual(stat.S_IMODE(out.stat().st_mode), 0o640)
            out.chmod(0o660)  # Existing mode is distinct from the ordinary creation mode.
            alias = temp / "alias.json"
            alias.symlink_to(out.name)

            original = out.read_bytes()
            initial = json.loads(original)
            self.assertIn("contexto-auditação".encode(), original)
            files = set(temp.iterdir())
            advance = ["advance-cycle", "--context", str(alias)]
            failed = subprocess.run([
                sys.executable, "-c",
                "import os, resource, runpy, signal, sys; limit = int(sys.argv.pop(1)); "
                "signal.signal(signal.SIGXFSZ, signal.SIG_IGN); "
                "resource.setrlimit(resource.RLIMIT_FSIZE, (limit, limit)); "
                "sys.path.insert(0, os.path.dirname(sys.argv[1])); "
                "del sys.argv[0]; runpy.run_path(sys.argv[0], run_name='__main__')",
                str(len(original) // 2), str(CLI), *advance,
            ], check=False, capture_output=True, text=True)
            self.assertEqual(failed.returncode, 2, failed.stderr)
            self.assertIn(f"[Errno {errno.EFBIG}]", failed.stderr)
            self.assertEqual(failed.stdout, "")
            self.assertEqual(out.read_bytes(), original)
            self.assertEqual(stat.S_IMODE(out.stat().st_mode), 0o660)
            self.assertEqual(alias.readlink(), Path(out.name))
            self.assertEqual(set(temp.iterdir()), files)

            subprocess.run([sys.executable, str(CLI), *advance], check=True, capture_output=True)
            resumed = json.loads(out.read_bytes())
            initial["controller_cycle"] += 1
            initial["controller_revision"] += 1
            initial["updated_at"] = resumed["updated_at"]
            self.assertEqual(resumed, initial)
            self.assertEqual(out.read_bytes(), (json.dumps(initial, ensure_ascii=False, indent=2) + "\n").encode())
            self.assertEqual(stat.S_IMODE(out.stat().st_mode), 0o660)
            self.assertEqual(alias.readlink(), Path(out.name))
            self.assertEqual(set(temp.iterdir()), files)

    @unittest.skipUnless(sys.platform == "linux", "requires Linux atomic context writes")
    def test_advance_refuses_a_hardlinked_context_without_changing_either_name(self):
        with tempfile.TemporaryDirectory() as raw_temp:
            temp = Path(raw_temp)
            out = temp / "controller-context.json"
            subprocess.run([
                sys.executable, str(CLI), "init-context", "--repository", "owner/repo",
                "--repository-path", str(temp), "--issue", "1", "--base-ref", "main",
                "--branch", "issue-1", "--out", str(out),
            ], check=True, capture_output=True)
            other = temp / "other.json"
            os.link(out, other)
            original = out.read_bytes()
            result = subprocess.run([
                sys.executable, str(CLI), "advance-cycle", "--context", str(out),
            ], check=False, capture_output=True, text=True)
            self.assertEqual(result.returncode, 2, result.stderr)
            self.assertIn("regular file with one link", result.stderr)
            self.assertEqual((out.read_bytes(), other.read_bytes()), (original, original))
            self.assertTrue(out.samefile(other))

    def test_save_dispatch_never_uses_legacy_write_when_linux_metadata_is_unavailable(self):
        with mock.patch.object(sys, "path", [str(CLI.parent), *sys.path]):
            save = runpy.run_path(str(CLI))["save"]
        payload = {"context": "teste"}
        legacy = mock.Mock(spec=Path)
        with mock.patch.dict(save.__globals__, {"sys": SimpleNamespace(platform="win32")}):
            save(legacy, payload)
        legacy.write_text.assert_called_once_with(
            json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8",
        )
        legacy.lstat.assert_not_called()

        linux = mock.Mock(spec=Path)
        with (
            mock.patch.dict(save.__globals__, {
                "sys": SimpleNamespace(platform="linux"), "os": SimpleNamespace(),
            }),
            self.assertRaisesRegex(OSError, "cannot verify controller context extended metadata"),
        ):
            save(linux, payload)
        linux.parent.mkdir.assert_not_called()
        linux.write_text.assert_not_called()

        with tempfile.TemporaryDirectory() as raw_temp:
            out = Path(raw_temp) / "context.json"
            out.write_text("original", encoding="utf-8")
            if sys.platform == "linux" and hasattr(os, "listxattr"):
                with (
                    mock.patch.object(os, "listxattr", side_effect=PermissionError(errno.EACCES, "probe")),
                    self.assertRaises(PermissionError),
                ):
                    save(out, payload)
                self.assertEqual(out.read_text(encoding="utf-8"), "original")
                self.assertEqual(set(out.parent.iterdir()), {out})

    @unittest.skipUnless(
        sys.platform == "linux" and hasattr(os, "listxattr"), "requires Linux descriptor xattrs",
    )
    def test_save_refuses_staged_linux_metadata_without_fallback(self):
        with mock.patch.object(sys, "path", [str(CLI.parent), *sys.path]):
            save = runpy.run_path(str(CLI))["save"]
        with tempfile.TemporaryDirectory() as raw_temp:
            temp = Path(raw_temp)
            out = temp / "context.json"
            out.write_bytes(b"original")
            out.chmod(0o640)

            with (
                mock.patch.object(
                    os, "listxattr", side_effect=[[], ["system.posix_acl_access"]],
                ) as inspect,
                mock.patch.object(Path, "write_text", side_effect=AssertionError("legacy write attempted")),
                self.assertRaisesRegex(ValueError, "staged controller context has extended metadata"),
            ):
                save(out, {"context": "candidato"})

            self.assertEqual(inspect.call_count, 2)
            self.assertTrue(all(isinstance(call.args[0], int) for call in inspect.call_args_list))
            self.assertEqual(out.read_bytes(), b"original")
            self.assertEqual(stat.S_IMODE(out.stat().st_mode), 0o640)
            self.assertEqual(set(temp.iterdir()), {out})

    def _init_metadata_test_context(self, temp: Path) -> Path:
        out = temp / "controller-context.json"
        subprocess.run([
            sys.executable, str(CLI), "init-context", "--repository", "owner/repo",
            "--repository-path", str(temp), "--issue", "1", "--base-ref", "main",
            "--branch", "issue-1", "--out", str(out),
        ], check=True, capture_output=True)
        return out

    def _set_linux_xattr(self, path: Path, name: str, value: bytes) -> None:
        try:
            os.setxattr(path, name, value)
        except OSError as exc:
            if exc.errno == errno.EOPNOTSUPP:
                self.skipTest(f"filesystem does not support {name}")
            raise

    @unittest.skipUnless(
        sys.platform == "linux" and hasattr(os, "setxattr"), "requires Linux xattrs",
    )
    def test_advance_refuses_original_extended_metadata(self):
        with tempfile.TemporaryDirectory() as raw_temp:
            temp = Path(raw_temp)
            out = self._init_metadata_test_context(temp)
            out.chmod(0o640)
            self._set_linux_xattr(out, "user.controller_context_test", b"keep")
            original = out.read_bytes()
            result = subprocess.run([
                sys.executable, str(CLI), "advance-cycle", "--context", str(out),
            ], check=False, capture_output=True, text=True)
            self.assertEqual(result.returncode, 2, result.stderr)
            self.assertIn("controller context has extended metadata", result.stderr)
            self.assertEqual(result.stdout, "")
            self.assertEqual(out.read_bytes(), original)
            self.assertEqual(stat.S_IMODE(out.stat().st_mode), 0o640)
            self.assertEqual(os.getxattr(out, "user.controller_context_test"), b"keep")
            self.assertEqual(set(temp.iterdir()), {out})

    @unittest.skipUnless(
        sys.platform == "linux" and hasattr(os, "setxattr"), "requires Linux POSIX ACL xattrs",
    )
    def test_advance_refuses_default_acl_inherited_by_staged_file(self):
        with tempfile.TemporaryDirectory() as raw_temp:
            temp = Path(raw_temp)
            out = self._init_metadata_test_context(temp)
            out.chmod(0o640)
            original = out.read_bytes()
            self.assertEqual(os.listxattr(out), [])
            # Linux UAPI ACL xattr v2; named-user read permission, not a mode-only ACL.
            uid = os.getuid()
            acl = struct.pack("<I", 2) + b"".join(struct.pack("<HHI", *entry) for entry in (
                (0x01, 7, 0xFFFFFFFF), (0x02, 4, uid), (0x04, 0, 0xFFFFFFFF),
                (0x10, 4, 0xFFFFFFFF), (0x20, 0, 0xFFFFFFFF),
            ))
            self._set_linux_xattr(temp, "system.posix_acl_default", acl)
            with tempfile.TemporaryDirectory(dir=temp) as probe_dir:
                probe = Path(probe_dir) / "probe"
                probe.touch()
                self.assertIn("system.posix_acl_access", os.listxattr(probe))

            result = subprocess.run([
                sys.executable, str(CLI), "advance-cycle", "--context", str(out),
            ], check=False, capture_output=True, text=True)
            self.assertEqual(result.returncode, 2, result.stderr)
            self.assertIn("staged controller context has extended metadata", result.stderr)
            self.assertEqual(result.stdout, "")
            self.assertEqual(out.read_bytes(), original)
            self.assertEqual(stat.S_IMODE(out.stat().st_mode), 0o640)
            self.assertEqual(os.listxattr(out), [])
            self.assertEqual(set(temp.iterdir()), {out})

    def test_telemetry_does_not_invalidate_semantic_revision(self):
        with tempfile.TemporaryDirectory() as raw_temp:
            temp = Path(raw_temp)
            out = temp / "controller-context.json"
            subprocess.run([sys.executable, str(CLI), "init-context", "--repository", "owner/repo", "--repository-path", str(temp), "--issue", "1", "--base-ref", "main", "--branch", "issue-1", "--out", str(out)], check=True)
            initial = json.loads(out.read_text())
            self.assertEqual(initial["controller_revision"], 1)

            subprocess.run([sys.executable, str(CLI), "record-metric", "--context", str(out), "--metric", "subskill_calls"], check=True)
            after_metric = json.loads(out.read_text())
            self.assertEqual(after_metric["metrics"]["subskill_calls"], 1)
            self.assertEqual(after_metric["controller_revision"], 1)

            subprocess.run([sys.executable, str(CLI), "refresh-context", "--context", str(out), "--branch", "issue-1"], check=True)
            after_noop = json.loads(out.read_text())
            self.assertEqual(after_noop["controller_revision"], 1)

            manifest = temp / "source-manifest.json"
            manifest.write_text(json.dumps({"sources": [{"path": "README.md", "sha256": "a" * 64}]}))
            subprocess.run([sys.executable, str(CLI), "refresh-context", "--context", str(out), "--source-manifest-file", str(manifest)], check=True)
            after_refresh = json.loads(out.read_text())
            self.assertEqual(after_refresh["controller_revision"], 2)

            subprocess.run([sys.executable, str(CLI), "refresh-context", "--context", str(out), "--source-manifest-file", str(manifest)], check=True)
            after_repeated_refresh = json.loads(out.read_text())
            self.assertEqual(after_repeated_refresh["controller_revision"], 2)

            subprocess.run([sys.executable, str(CLI), "advance-cycle", "--context", str(out)], check=True)
            payload = json.loads(out.read_text())
            self.assertEqual(payload["contract_version"], "2026-08-20.3")
            self.assertEqual(payload["controller_cycle"], 2)
            self.assertEqual(payload["controller_revision"], 3)

    def test_identity_observation_does_not_increment_revision(self):
        with tempfile.TemporaryDirectory() as raw_temp:
            temp = Path(raw_temp)
            out = temp / "controller-context.json"
            subprocess.run([
                sys.executable, str(CLI), "init-context",
                "--repository", "owner/repo", "--repository-path", str(temp),
                "--issue", "2", "--base-ref", "main", "--branch", "issue-2",
                "--head-sha", "a" * 40, "--base-sha", "b" * 40,
                "--merge-preview-sha", "c" * 40, "--out", str(out),
            ], check=True)
            initial = json.loads(out.read_text())

            identity = temp / "identity.json"
            identity.write_text(json.dumps({
                "head_sha": "a" * 40,
                "base_sha": "b" * 40,
                "merge_preview_sha": "c" * 40,
                "observed_at": "2026-08-05T12:00:00Z",
            }))
            completed = subprocess.run([
                sys.executable, str(CLI), "refresh-context", "--context", str(out),
                "--identity-file", str(identity),
            ], check=True, capture_output=True, text=True)
            observed = json.loads(out.read_text())

            self.assertIn("context-observed", completed.stdout)
            self.assertEqual(observed["controller_revision"], initial["controller_revision"])
            self.assertEqual(observed["identity"]["captured_at"], initial["identity"]["captured_at"])
            self.assertEqual(observed["identity"]["observed_at"], "2026-08-05T12:00:00Z")

    def test_refresh_discards_only_unsupplied_dependent_identity(self):
        head, base, preview = "a" * 40, "b" * 40, "c" * 40
        next_head, next_base, next_preview = "d" * 40, "e" * 40, "f" * 40
        observed_at = "2026-08-05T12:00:00Z"
        cases = (
            ("head-only", [], {"head_sha": next_head}, (next_head, base, None)),
            ("base-only", [], {"base_sha": next_base}, (head, next_base, None)),
            ("unknown-head", [], {"head_sha": None}, (None, base, None)),
            ("unknown-base", [], {"base_sha": None}, (head, None, None)),
            ("branch-only", ["--branch", "issue-4"], None, (None, base, None)),
            ("pr-only", ["--pull-request", "11"], None, (None, base, None)),
            ("base-ref-only", ["--base-ref", "develop"], None, (head, None, None)),
            ("branch-with-head", ["--branch", "issue-4"], {"head_sha": next_head},
             (next_head, base, None)),
            ("explicit-tuple", ["--branch", "issue-4", "--base-ref", "develop", "--pull-request", "11"],
             {"head_sha": next_head, "base_sha": next_base, "merge_preview_sha": next_preview},
             (next_head, next_base, next_preview)),
            ("same-target", ["--branch", "issue-3", "--base-ref", "main", "--pull-request", "10"],
             None, (head, base, preview)),
        )
        for name, target_args, patch, expected in cases:
            with self.subTest(name=name), tempfile.TemporaryDirectory() as raw_temp:
                temp = Path(raw_temp)
                out = temp / "controller-context.json"
                subprocess.run([
                    sys.executable, str(CLI), "init-context",
                    "--repository", "owner/repo", "--repository-path", str(temp),
                    "--issue", "3", "--base-ref", "main", "--branch", "issue-3",
                    "--pull-request", "10", "--head-sha", head, "--base-sha", base,
                    "--merge-preview-sha", preview, "--out", str(out),
                ], check=True)
                before_bytes = out.read_bytes()
                before = json.loads(before_bytes)
                command = [sys.executable, str(CLI), "refresh-context", "--context", str(out), *target_args]
                if patch is not None:
                    identity_file = temp / "identity.json"
                    identity_file.write_text(json.dumps({**patch, "observed_at": observed_at}))
                    command.extend(["--identity-file", str(identity_file)])
                subprocess.run(command, check=True, capture_output=True, text=True)
                actual = json.loads(out.read_text())
                identity = actual["identity"]
                self.assertEqual(tuple(identity[key] for key in (
                    "head_sha", "base_sha", "merge_preview_sha"
                )), expected)
                if name == "same-target":
                    self.assertEqual(out.read_bytes(), before_bytes)
                else:
                    self.assertEqual(actual["controller_revision"], before["controller_revision"] + 1)
                if patch is None:
                    self.assertEqual(identity["captured_at"], before["identity"]["captured_at"])
                    self.assertEqual(identity["observed_at"], before["identity"]["observed_at"])
                else:
                    self.assertEqual(identity["captured_at"], observed_at)
                    self.assertEqual(identity["observed_at"], observed_at)
                reuse = actual["artifact_reuse"]
                self.assertEqual(reuse["base_origin"]["base_sha"], expected[1])
                self.assertEqual(reuse["expected_subject"]["base_ref"], actual["base_ref"])
                self.assertEqual(reuse["expected_subject"]["head_ref"], actual["branch"])
                self.assertEqual(reuse["expected_subject"]["pull_request_number"], actual["pull_request"])
                self.assertEqual(reuse["status"], "fresh")
                self.assertFalse(reuse["reuse_allowed"])
                self.assertTrue(reuse["requires_fresh_handoff"])

    def test_refresh_explicit_unknown_parent_invalidates_preview_even_when_already_unknown(self):
        with tempfile.TemporaryDirectory() as raw_temp:
            temp = Path(raw_temp)
            out = temp / "controller-context.json"
            subprocess.run([
                sys.executable, str(CLI), "init-context",
                "--repository", "owner/repo", "--repository-path", str(temp),
                "--issue", "3", "--base-ref", "main", "--branch", "issue-3",
                "--merge-preview-sha", "c" * 40, "--out", str(out),
            ], check=True)
            identity_file = temp / "identity.json"
            identity_file.write_text(json.dumps({"head_sha": None, "observed_at": "2026-08-05T12:00:00Z"}))
            subprocess.run([
                sys.executable, str(CLI), "refresh-context", "--context", str(out),
                "--identity-file", str(identity_file),
            ], check=True)
            actual = json.loads(out.read_text())
            self.assertIsNone(actual["identity"]["merge_preview_sha"])
            self.assertEqual(actual["controller_revision"], 2)

    def test_refresh_invalid_identity_preserves_context_bytes(self):
        with tempfile.TemporaryDirectory() as raw_temp:
            temp = Path(raw_temp)
            out = temp / "controller-context.json"
            subprocess.run([
                sys.executable, str(CLI), "init-context",
                "--repository", "owner/repo", "--repository-path", str(temp),
                "--issue", "3", "--base-ref", "main", "--branch", "issue-3",
                "--head-sha", "a" * 40, "--base-sha", "b" * 40,
                "--merge-preview-sha", "c" * 40, "--out", str(out),
            ], check=True)
            before = out.read_bytes()
            identity_file = temp / "identity.json"
            identity_file.write_text(json.dumps({"head_sha": []}))
            for args in (
                ["--branch", "issue-4", "--identity-file", str(identity_file)],
                ["--pull-request", "0"],
            ):
                with self.subTest(args=args):
                    result = subprocess.run([
                        sys.executable, str(CLI), "refresh-context", "--context", str(out), *args,
                    ], check=False, capture_output=True, text=True)
                    self.assertNotEqual(result.returncode, 0)
                    self.assertEqual(out.read_bytes(), before)

    def test_refresh_can_batch_metrics_without_semantic_revision(self):
        with tempfile.TemporaryDirectory() as raw_temp:
            temp = Path(raw_temp)
            out = temp / "controller-context.json"
            subprocess.run([
                sys.executable, str(CLI), "init-context",
                "--repository", "owner/repo", "--repository-path", str(temp),
                "--issue", "3", "--base-ref", "main", "--branch", "issue-3",
                "--out", str(out),
            ], check=True)
            subprocess.run([
                sys.executable, str(CLI), "refresh-context", "--context", str(out),
                "--metric", "subskill_calls=2", "--metric", "reused_stages=3",
            ], check=True)
            payload = json.loads(out.read_text())
            self.assertEqual(payload["controller_revision"], 1)
            self.assertEqual(payload["metrics"]["subskill_calls"], 2)
            self.assertEqual(payload["metrics"]["reused_stages"], 3)

if __name__ == "__main__":
    unittest.main()
