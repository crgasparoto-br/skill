"""Defensive fixtures for the advisory CLI and protected Actions summary."""
import importlib
import json
import os
import subprocess
import sys
import textwrap
import unittest
from contextlib import redirect_stdout
from copy import deepcopy
from hashlib import sha256
from io import StringIO
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
with patch.object(sys, "path", [str(ROOT / "scripts"), *sys.path]):
    preflight = importlib.import_module("review_packet_preflight")
    summary_module = importlib.import_module("summarize_audit_pair")


REPOSITORY = "example/repo"
TECHNICAL_DIGEST = "sha256:" + "0" * 64
NEUTRAL_DIGEST = "sha256:" + "1" * 64
IDENTITY = {
    "repository": REPOSITORY, "pull_request": 2, "issue": 1, "base_ref": "develop",
    "base_sha": "a" * 40, "head_sha": "b" * 40, "tree_sha": "7" * 40,
    "merge_preview_sha": "c" * 40,
    "issue_sha256": "d" * 64, "policy_sha256": "e" * 64,
}
PACKET = {
    "identity": IDENTITY, "artifact_id": 5, "artifact_digest": TECHNICAL_DIGEST,
    "requirements": [{"candidate_key": "one", "source_line": 1}], "passed_tests": ["p", "n", "r"],
    "sources": {"example.py": "print(1)\n"}, "disposition": "RAW_INPUT_ONLY_NOT_REVIEW_APPROVAL",
}
MATRIX = {
    "identity": IDENTITY,
    "requirements": [{
        "candidate_key": "one",
        "analysis": "These synthetic controls document a distinct behavior at each boundary.",
        "sources": [{
            "path": "example.py", "start_line": 1, "end_line": 1,
            "sha256": sha256(b"print(1)").hexdigest(),
        }],
        "controls": [
            {"kind": kind, "test_case_id": test, "rationale": "Synthetic control discriminates this branch."}
            for kind, test in (("positive", "p"), ("negative", "n"), ("regression", "r"))
        ],
    }],
}


class RequiredChecksNotReadyError(ValueError):
    pass


class MatrixCLI(unittest.TestCase):
    def test_entry_point(self):
        for case, wanted in (
            ("valid", None), ("matrix-absent", "matrix-not-provided"),
            ("junit-absent", "official-junit-unavailable"),
            ("identity", "identity-mismatch"), ("stale", "stale-issue-digest"),
            ("matrix-boolean-issue", "matrix-identity-mismatch"),
            ("matrix-float-pr", "matrix-identity-mismatch"),
            ("obligation-missing", "obligation-missing"),
            ("control-unproved", "invalid-evidence-link"), ("anchor", "invalid-evidence-link"),
            ("history", None), ("history-with-missing-control", "invalid-evidence-link"),
            ("duplicate-id", "invalid-evidence-link"),
            ("ambiguous", "official-artifact-missing-or-ambiguous"), ("pending", "required-check-pending"),
        ):
            with self.subTest(case=case), TemporaryDirectory() as directory:
                packet, matrix, official = deepcopy(PACKET), deepcopy(MATRIX), deepcopy(PACKET)
                if case == "identity":
                    official["identity"]["head_sha"] = "f" * 40
                elif case == "stale":
                    official["identity"]["issue_sha256"] = "f" * 64
                elif case == "matrix-boolean-issue":
                    matrix["identity"]["issue"] = True
                elif case == "matrix-float-pr":
                    matrix["identity"]["pull_request"] = 2.0
                elif case == "obligation-missing":
                    matrix["requirements"].clear()
                elif case == "control-unproved":
                    matrix["requirements"][0]["controls"][2]["test_case_id"] = "unverified"
                elif case == "duplicate-id":
                    matrix["requirements"][0]["controls"][2]["test_case_id"] = "p"
                elif case == "anchor":
                    matrix["requirements"][0]["sources"][0]["sha256"] = "0" * 64
                elif case in {"history", "history-with-missing-control"}:
                    matrix["historical_pending"] = {"one": "Original authenticated receipt unavailable."}
                    if case == "history-with-missing-control":
                        matrix["requirements"][0]["controls"][2]["test_case_id"] = "missing"
                left, right = Path(directory) / "packet.json", Path(directory) / "matrix.json"
                left.write_text(json.dumps(packet), encoding="utf-8")
                right.write_text(json.dumps(matrix), encoding="utf-8")

                def recover(repo, pr, issue, *, case=case, official=official):
                    self.assertEqual((repo, pr, issue), (REPOSITORY, 2, 1))
                    if case == "ambiguous":
                        raise ValueError("exact-SHA evidence artifact missing or ambiguous")
                    if case == "pending":
                        raise RequiredChecksNotReadyError("required check pending")
                    if case == "junit-absent":
                        raise FileNotFoundError(2, "missing", "pytest-exact-head.xml")
                    return official

                command = ["--repository", REPOSITORY, "--pr", "2", "--issue", "1", "--packet", str(left)]
                if case != "matrix-absent":
                    command.extend(["--matrix", str(right)])
                stdout = StringIO()
                with redirect_stdout(stdout):
                    status = preflight.main(command, recover=recover)
                report = json.loads(stdout.getvalue())
                self.assertEqual(report["approval"], "not-issued")
                self.assertEqual(report["semantic_relevance"], "not-assessed")
                self.assertEqual(report["context_separation"]["state"], "not-automatically-proven")
                self.assertEqual(status, 2 if wanted else 0)
                note_codes = [note["code"] for note in report["audit_notes"]]
                self.assertEqual(
                    note_codes,
                    ["historical-evidence-unavailable"] if case.startswith("history") else [],
                )
                if wanted:
                    self.assertEqual(report["issues"][0]["code"], wanted)
                else:
                    self.assertEqual(report["state"], "ready-for-independent-review")

    def test_technical_origin_binding_at_entry_point(self):
        origin = {
            "run_id": 101, "run_attempt": 1, "producer_attempt": 1,
            "producer_job_id": 102, "verifier_job_id": 103,
            "artifact_id": PACKET["artifact_id"], "artifact_digest": TECHNICAL_DIGEST,
        }
        for case, wanted in (
            ("legacy-both-absent", None), ("exact-origin", None),
            ("packet-missing", "technical-evidence-origin-mismatch"),
            ("packet-only", "technical-evidence-origin-mismatch"),
            ("packet-null", "technical-evidence-origin-mismatch"),
            ("different-producer-job", "technical-evidence-origin-mismatch"),
            ("different-producer-attempt", "technical-evidence-origin-mismatch"),
            ("different-run", "technical-evidence-origin-mismatch"),
            ("different-verifier", "technical-evidence-origin-mismatch"),
            ("different-artifact", "technical-evidence-origin-mismatch"),
            ("different-digest", "technical-evidence-origin-mismatch"),
            ("bool-id", "technical-evidence-origin-mismatch"),
            ("nonpositive-id", "technical-evidence-origin-mismatch"),
            ("impossible-attempt", "technical-evidence-origin-mismatch"),
            ("same-job", "technical-evidence-origin-mismatch"),
            ("extra-field", "technical-evidence-origin-mismatch"),
            ("both-malformed", "invalid-official-technical-origin"),
            ("official-malformed", "invalid-official-technical-origin"),
        ):
            with self.subTest(case=case), TemporaryDirectory() as directory:
                packet, matrix, official = deepcopy(PACKET), deepcopy(MATRIX), deepcopy(PACKET)
                if case != "legacy-both-absent":
                    packet["technical_evidence_origin"] = deepcopy(origin)
                    official["technical_evidence_origin"] = deepcopy(origin)
                if case == "packet-missing":
                    del packet["technical_evidence_origin"]
                elif case == "packet-only":
                    del official["technical_evidence_origin"]
                elif case == "packet-null":
                    packet["technical_evidence_origin"] = None
                elif case == "different-producer-job":
                    packet["technical_evidence_origin"]["producer_job_id"] = 104
                elif case == "different-producer-attempt":
                    packet["technical_evidence_origin"].update(producer_attempt=2, run_attempt=2)
                elif case == "different-run":
                    packet["technical_evidence_origin"]["run_id"] = 104
                elif case == "different-verifier":
                    packet["technical_evidence_origin"]["verifier_job_id"] = 104
                elif case == "different-artifact":
                    packet["technical_evidence_origin"]["artifact_id"] = 6
                elif case == "different-digest":
                    packet["technical_evidence_origin"]["artifact_digest"] = NEUTRAL_DIGEST
                elif case == "bool-id":
                    packet["technical_evidence_origin"]["run_id"] = True
                elif case == "nonpositive-id":
                    packet["technical_evidence_origin"]["producer_job_id"] = 0
                elif case == "impossible-attempt":
                    packet["technical_evidence_origin"]["producer_attempt"] = 2
                elif case == "same-job":
                    packet["technical_evidence_origin"]["verifier_job_id"] = 102
                elif case == "extra-field":
                    packet["technical_evidence_origin"]["extra"] = "arbitrary-locator-detail"
                elif case == "both-malformed":
                    packet["technical_evidence_origin"]["artifact_digest"] = "not-a-digest"
                    official["technical_evidence_origin"]["artifact_digest"] = "not-a-digest"
                elif case == "official-malformed":
                    official["technical_evidence_origin"] = None

                left, right = Path(directory) / "packet.json", Path(directory) / "matrix.json"
                left.write_text(json.dumps(packet), encoding="utf-8")
                right.write_text(json.dumps(matrix), encoding="utf-8")

                def recover(repo, pr, issue, *, official=official):
                    self.assertEqual((repo, pr, issue), (REPOSITORY, 2, 1))
                    return official

                stdout = StringIO()
                with redirect_stdout(stdout):
                    status = preflight.main(
                        ["--repository", REPOSITORY, "--pr", "2", "--issue", "1",
                         "--packet", str(left), "--matrix", str(right)], recover=recover)
                report = json.loads(stdout.getvalue())
                self.assertEqual(report["approval"], "not-issued")
                self.assertEqual(report["semantic_relevance"], "not-assessed")
                self.assertEqual(report["context_separation"]["state"], "not-automatically-proven")
                self.assertNotIn("arbitrary-locator-detail", stdout.getvalue())
                self.assertNotIn("not-a-digest", stdout.getvalue())
                self.assertEqual(status, 2 if wanted else 0)
                if wanted:
                    self.assertEqual(report["state"], "blocked")
                    self.assertEqual(report["issues"][0]["code"], wanted)
                    self.assertEqual(report["issues"][0]["artifact_id"], PACKET["artifact_id"])
                else:
                    self.assertEqual(report["state"], "ready-for-independent-review")


    def test_collection_failure_does_not_echo_arbitrary_error(self):
        report = preflight.collection_failure(RuntimeError("detail not safe to publish"))
        self.assertNotIn("detail not safe to publish", str(report))


class WorkflowSummary(unittest.TestCase):
    def test_notice_when_advisory_output_is_bounded(self):
        entries = [{"obligation": "OBL-001", "source_line": 17, "code": "example",
                    "next_step": "correct the evidence"}] * 14
        rendered = "\n".join(summary_module.advisory_details(entries, heading="Required fixes"))
        self.assertIn("2 more; run the advisory CLI", rendered)
        self.assertEqual(rendered.count("correct the evidence"), 12)

    def test_exact_pair_with_distinct_producer_and_subject(self):
        technical_name = "handoff-evidence-2-" + IDENTITY["head_sha"]
        neutral_name = "neutral-independent-audit-packet"
        producer = IDENTITY["base_sha"]

        def artifact(artifact_id, digest, name, run, head):
            return {
                "id": artifact_id, "digest": digest, "name": name, "expired": False,
                "workflow_run": {"id": run, "repository_id": 20, "head_repository_id": 20, "head_sha": head},
            }

        technical = artifact(5, TECHNICAL_DIGEST, technical_name, 10, IDENTITY["head_sha"])
        neutral = artifact(6, NEUTRAL_DIGEST, neutral_name, 11, producer)

        def job(job_id, run, attempt, head, step):
            return {
                "id": job_id, "run_id": run, "run_attempt": attempt, "head_sha": head,
                "steps": [{"name": step, "conclusion": "success"}],
            }

        responses = {
            "artifacts/5": technical, "artifacts/6": neutral,
            "runs/10": {"id": 10, "head_sha": IDENTITY["head_sha"], "run_attempt": 1, "event": "pull_request"},
            "runs/10/artifacts?per_page=100": {"total_count": 1, "artifacts": [technical]},
            "runs/10/attempts/1/jobs?per_page=100": {"total_count": 1, "jobs": [
                job(7, 10, 1, IDENTITY["head_sha"], "Upload evidence and blocking diagnostics"),
            ]},
            "runs/11": {"id": 11, "head_sha": producer, "run_attempt": 2, "event": "workflow_run"},
            "runs/11/artifacts?per_page=100": {"total_count": 1, "artifacts": [neutral]},
            "runs/11/attempts/2/jobs?per_page=100": {"total_count": 1, "jobs": [
                job(8, 11, 2, producer, "Upload neutral packet"),
            ]},
        }

        pr_path = f"/repos/{REPOSITORY}/issues/2"
        comments = []
        detail = {}

        def get(path):
            if path == f"{pr_path}/comments?per_page=100&page=1":
                return comments
            if path == f"/repos/{REPOSITORY}/issues/comments/20":
                return detail
            self.assertTrue(path.startswith(f"/repos/{REPOSITORY}/actions/"))
            return responses[path.split("/actions/")[1]]

        with TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "pr-2").mkdir()
            (root / "pr-2/review-packet.json").write_text(json.dumps(PACKET), encoding="utf-8")
            summary = summary_module.links(root, REPOSITORY, 11, 2, 6, NEUTRAL_DIGEST, get, producer_sha=producer)
            self.assertIn("/runs/10/artifacts/5", summary)
            self.assertIn("/runs/11/artifacts/6", summary)
            self.assertIn("attempt 1, job 7", summary)
            self.assertIn("attempt 2, job 8", summary)
            self.assertIn("No review, approval or separation", summary)
            self.assertIn("matrix-not-provided", summary)
            marker = "SOLVERIT_PROPOSED_REVIEW_MATRIX_V1\n"
            comment = {"id": 20, "issue_url": "https://example.com" + pr_path,
                       "author_association": "OWNER", "created_at": "t", "updated_at": "t"}
            for case, expected in (
                ("valid", "ready-for-independent-review"), ("bad-control", "invalid-evidence-link"),
                ("stale", "matrix-identity-mismatch"), ("history", "Historical notes (non-blocking here)"),
                ("ambiguous", "matrix-ambiguous"), ("changed", "matrix-readback-changed"),
                ("outside", "matrix-not-provided"),
            ):
                with self.subTest(case=case):
                    selected = deepcopy(MATRIX)
                    row = {**comment}
                    if case == "bad-control":
                        selected["requirements"][0]["controls"][0]["test_case_id"] = "unknown"
                    elif case == "stale":
                        selected["identity"]["head_sha"] = "f" * 40
                    elif case == "history":
                        selected["historical_pending"] = {"one": "not shown in workflow summary"}
                    if case == "outside":
                        row["author_association"] = "NONE"
                    row["body"] = marker + json.dumps(selected)
                    comments[:] = [row] * (2 if case == "ambiguous" else 1)
                    detail.clear()
                    detail.update(row)
                    if case == "changed":
                        detail["updated_at"] = "later"
                    outcome = summary_module.links(
                        root, REPOSITORY, 11, 2, 6, NEUTRAL_DIGEST, get, producer_sha=producer
                    )
                    self.assertIn(expected, outcome)
                    self.assertIn("technical artifact 5", outcome)
                    if case == "bad-control":
                        self.assertIn("OBL-001 (issue line 1)", outcome)
                        self.assertIn("Fix the reported anchor or named control.", outcome)
                    if case == "history":
                        self.assertIn("ready-for-independent-review", outcome)
                        self.assertNotIn("not shown in workflow summary", outcome)
                    self.assertIn("No review, approval or separation", outcome)
            comments.clear()
            inventory = {"total_count": 2, "artifacts": [technical, {**technical, "id": 4}]}
            with patch.dict(responses, {
                "runs/10": {**responses["runs/10"], "run_attempt": 2},
                "runs/10/artifacts?per_page=100": inventory,
            }):
                summary = summary_module.links(root, REPOSITORY, 11, 2, 6, NEUTRAL_DIGEST, get, producer_sha=producer)
                self.assertNotIn("attempt 1, job 7", summary)
                self.assertIn("job/attempt not independently attributed", summary)
            with self.assertRaisesRegex(ValueError, "neutral artifact readback"):
                summary_module.links(root, REPOSITORY, 11, 2, 6, NEUTRAL_DIGEST, get, producer_sha=IDENTITY["head_sha"])

    def main_summary(self, readback="valid"):
        producer = IDENTITY["base_sha"]
        technical = {
            "id": 5, "digest": TECHNICAL_DIGEST, "expired": False,
            "name": "handoff-evidence-2-" + IDENTITY["head_sha"],
            "workflow_run": {"id": 10, "head_sha": IDENTITY["head_sha"], "repository_id": 20,
                             "head_repository_id": 20},
        }
        neutral = {
            "id": 6, "digest": NEUTRAL_DIGEST, "expired": False,
            "name": "neutral-independent-audit-packet",
            "workflow_run": {"id": 11, "head_sha": producer, "repository_id": 20},
        }
        if readback == "neutral-id":
            neutral["id"] = 8675309
        elif readback == "neutral-production":
            neutral["workflow_run"]["head_sha"] = "untrusted details"
        elif readback == "neutral-digest":
            neutral["digest"] = "untrusted details"
        elif readback == "technical-digest":
            technical["digest"] = "untrusted details"
        elif readback == "technical-expired":
            technical["expired"] = True

        def get(path):
            if path.endswith("/actions/artifacts/6"):
                if readback == "neutral-unavailable":
                    raise ValueError("untrusted details")
                return neutral
            if path.endswith("/actions/artifacts/5"):
                return technical
            if "/comments?" in path:
                return []
            return {}  # No independent attribution of job/attempt in this fixture.
        with TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "pr-2").mkdir()
            (root / "pr-2/review-packet.json").write_text(json.dumps(PACKET), encoding="utf-8")
            log, summary = root / "collect.log", root / "step.md"
            log.write_text("Packet collection succeeded. untrusted details\n", encoding="utf-8")
            env = {
                "NEUTRAL_DIGEST": NEUTRAL_DIGEST, "GITHUB_STEP_SUMMARY": str(summary),
                "PACKET_ROOT": str(root), "GITHUB_REPOSITORY": REPOSITORY, "GITHUB_RUN_ID": "11",
                "GITHUB_RUN_ATTEMPT": "2", "NEUTRAL_ID": "6", "NEUTRAL_PRODUCER_SHA": producer,
                "COLLECTION_LOG": str(log),
            }
            from types import SimpleNamespace
            with patch.dict(os.environ, env), patch.dict(sys.modules, {
                "verify_session_review": SimpleNamespace(api=get),
            }):
                summary_module.main()
            return summary.read_text(encoding="utf-8")

    def test_summary_main_pairs_official_links_without_operator_upload(self):
        summary = self.main_summary()
        self.assertIn("/runs/10/artifacts/5", summary)
        self.assertIn("/runs/11/artifacts/6", summary)
        self.assertIn("Use a GitHub connection with read access to retrieve both artifacts.", summary)
        self.assertIn("Do not route downloadable official artifacts through the operator.", summary)
        self.assertIn("No review, approval or separation of context", summary)

    def test_summary_main_reports_readback_identity_after_successful_collection(self):
        for fixture, code, requested_id in (
            ("neutral-id", "neutral-identity-mismatch", 6),
            ("neutral-production", "neutral-identity-mismatch", 6),
            ("neutral-digest", "neutral-identity-mismatch", 6),
            ("technical-digest", "technical-identity-mismatch", 5),
        ):
            with self.subTest(fixture=fixture):
                summary = self.main_summary(fixture)
                self.assertIn(f"`{code}` for requested artifact {requested_id}.", summary)
                self.assertIn("No readiness or approval asserted", summary)
                self.assertNotIn("Check the exact-SHA collector and the protected packet run.", summary)
                self.assertNotIn("untrusted details", summary)
                self.assertNotIn("8675309", summary)
                self.assertNotIn("/artifacts/", summary)

    def test_summary_main_reports_unavailable_pair_without_reupload_or_raw_error(self):
        for fixture, kind, requested_id in (
            ("neutral-unavailable", "neutral", 6),
            ("technical-expired", "technical", 5),
        ):
            with self.subTest(fixture=fixture):
                summary = self.main_summary(fixture)
                self.assertIn(f"`{kind}-unavailable` for requested artifact {requested_id}.", summary)
                self.assertIn("Check GitHub read access or expiration", summary)
                self.assertIn("No readiness or approval asserted", summary)
                self.assertNotIn("untrusted details", summary)
                self.assertNotIn("identity-mismatch", summary)
                self.assertNotIn("upload", summary.lower())

    def test_preflight_guide_keeps_readback_and_progress_contract(self):
        guide = (ROOT / "docs/WEB_INDEPENDENT_AUDIT.md").read_text(encoding="utf-8")
        section = guide.split("### Pre-validacao consultiva do pacote e da matriz", 1)[1].split("\n## ", 1)[0]
        prose = " ".join(section.split())
        self.assertIn("A conversa revisora recupera os dois ZIPs diretamente do GitHub", prose)
        self.assertIn("usa os bytes oficiais sem anexar copias quando eles estiverem acessiveis", prose)
        self.assertIn("Se nao houver acesso de leitura, informar qual artifact falta.", prose)
        self.assertIn("o avanco verificavel desde o ultimo retorno, ou a causa real da pausa", prose)

    def test_failed_protected_dispatch_has_actionable_summary_without_echo(self):
        with TemporaryDirectory() as directory:
            path = Path(directory) / "collection.log"
            for marker, action in (
                ("required exact-HEAD check pending: Structure and tests", "retry only this packet"),
                ("exact-SHA evidence artifact missing or ambiguous", "Do not select a same-name artifact"),
                ("canonical issue changed since certification", "current issue digest"),
            ):
                with self.subTest(marker=marker):
                    path.write_text(f"BLOCK: {marker}\nuntrusted details not to repeat", encoding="utf-8")
                    summary = summary_module.summarize_collection_failure(path)
                    self.assertIn(action, summary)
                    self.assertIn("No readiness or approval asserted", summary)
                    self.assertNotIn("untrusted details", summary)

    def test_collection_preserves_exit_with_and_without_log(self):
        workflow = (ROOT / ".github/workflows/prepare-neutral-audit-packet.yml").read_text(encoding="utf-8")
        command = workflow.split("        shell: bash\n        run: |\n", 1)[1].split("      - name:", 1)[0]
        with TemporaryDirectory() as directory:
            root = Path(directory)
            scripts = root / "scripts"
            scripts.mkdir()
            (scripts / "dispatch_session_review.py").write_text(
                "import os\nprint('collector evidence')\nraise SystemExit(int(os.environ['EXIT']))\n",
                encoding="utf-8",
            )
            for capture in (False, True):
                for expected in (0, 1, 2):
                    with self.subTest(capture=capture, expected=expected):
                        env = {**os.environ, "EXIT": str(expected)}
                        env.pop("COLLECTION_LOG", None)
                        log = root / "result.log"
                        if capture:
                            env["COLLECTION_LOG"] = str(log)
                        completed = subprocess.run(
                            ["bash", "-e", "-c", textwrap.dedent(command)], cwd=root, env=env,
                            capture_output=True, text=True, check=False, timeout=10,
                        )
                        self.assertEqual(completed.returncode, expected, completed.stderr)
                        self.assertEqual(completed.stdout, "collector evidence\n")
                        if capture:
                            self.assertEqual(log.read_text(encoding="utf-8"), completed.stdout)

    def test_workflow_preserves_trusted_dispatch_and_upload_order(self):
        workflow = (ROOT / ".github/workflows/prepare-neutral-audit-packet.yml").read_text(encoding="utf-8")
        self.assertLess(workflow.index("scripts/dispatch_session_review.py"),
                        workflow.index("scripts/summarize_audit_pair.py"))
        self.assertLess(workflow.index("id: neutral"),
                        workflow.index("scripts/summarize_audit_pair.py"))
        self.assertIn("steps.neutral.outputs.artifact-id", workflow)
        self.assertIn("steps.neutral.outputs.artifact-digest", workflow)
        self.assertIn("ref: ${{ github.workflow_sha }}", workflow)
        self.assertIn('shell: bash', workflow)
        self.assertIn('2>&1 | tee "$COLLECTION_LOG"', workflow)
        self.assertIn("set -o pipefail", workflow)
        self.assertNotIn(": write", workflow)
