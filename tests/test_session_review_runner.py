"""Transport, canonical parser, neutral packet and mutation regression controls."""
from __future__ import annotations

import copy
import importlib
import io
import json
import os
import stat
import subprocess
import sys
import zipfile
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

import pytest

from tests.test_session_review import fixtures, policy

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
runner = importlib.import_module("verify_session_review")


def archive(entries):
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w") as z:
        for name, value in entries:
            z.writestr(name, value)
    return out.getvalue()


class EventBackend:
    """Minimal authenticated Checks/PR boundary for preflight regressions."""

    def __init__(self, sha, pr):
        self.sha = sha
        self.pr = pr
        self.check = None
        self.writes = []

    def api(self, path, *, method="GET", data=None):
        self.writes.append((path, method, copy.deepcopy(data)))
        if method == "POST" and path == "/repos/owner/repo/check-runs":
            self.check = {"id": 42, "name": runner.CHECK_NAME, "head_sha": self.sha,
                          "status": "in_progress", "conclusion": None,
                          "app": {"id": 15368}, **copy.deepcopy(data)}
            return copy.deepcopy(self.check)
        if path == "/repos/owner/repo/pulls/10" and method == "GET":
            return copy.deepcopy(self.pr)
        if path == "/repos/owner/repo/check-runs/42" and method == "GET":
            return copy.deepcopy(self.check)
        if path == "/repos/owner/repo/check-runs/42" and method == "PATCH":
            self.check.update(copy.deepcopy(data))
            return copy.deepcopy(self.check)
        raise AssertionError((method, path))


def test_archive_rejects_traversal_duplicates_symlink(tmp_path):
    for entries in [ [("../escape", "x")], [("/escape", "x")], [("file", "x"), ("file", "y")] ]:
        with pytest.raises(ValueError):
            runner.unpack(archive(entries), tmp_path)
    link = zipfile.ZipInfo("link")
    link.external_attr = (stat.S_IFLNK | 0o777) << 16
    with pytest.raises(ValueError, match="symlink"):
        runner.unpack(archive([(link, "/etc/passwd")]), tmp_path)
    runner.unpack(archive([("nested/facts.json", "{}")]), tmp_path)
    assert (tmp_path / "nested/facts.json").read_text() == "{}"


def test_canonical_requirements_use_existing_issue_parser():
    issue = {"number": 9, "body": "## Requisitos\n- Exigir SHA exato.\n- Rejeitar evidencia ausente.\n"}
    rows = runner.requirements("owner/repo", issue)
    assert len(rows) == 2
    assert all(len(row["candidate_key"]) == 64 for row in rows)
    assert rows == runner.requirements("owner/repo", issue)
    issue["body"] += "- Validar assinatura quando aplicavel.\n"
    assert len(runner.requirements("owner/repo", issue)) == 3



@pytest.mark.parametrize(("stderr", "status"), [
    (b"gh: HTTP 404 Not Found (request may include secrets)", "HTTP 404"),
    (b"gh: HTTP 403 Forbidden (request may include secrets)", "HTTP 403"),
    (b"gh: unexpected failure token=secret-value", "HTTP status unavailable"),
])
def test_api_http_failure_reports_status_without_leaking_response_or_query(monkeypatch, stderr, status):
    commands = []

    def failed(args, **kwargs):
        commands.append((args, kwargs))
        return runner.subprocess.CompletedProcess(args, 1, b"", stderr)

    monkeypatch.setattr(runner.subprocess, "run", failed)
    endpoint = "/repos/owner/repo/contents/.github/session-review-policy.json?ref=" + "f" * 40
    with pytest.raises(ValueError) as raised:
        runner.api(endpoint)
    message = str(raised.value)
    assert status in message
    assert "GET /repos/owner/repo/contents/.github/session-review-policy.json" in message
    assert "?ref=" not in message and "secret" not in message
    assert commands[0][0][-1] == endpoint


def test_api_http_success_keeps_authenticated_data_without_diagnostics(monkeypatch):
    def succeeded(args, **kwargs):
        return runner.subprocess.CompletedProcess(args, 0, b'{"checked": true}', b"")

    monkeypatch.setattr(runner.subprocess, "run", succeeded)
    assert runner.api("/repos/owner/repo") == {"checked": True}


def test_full_pagination_not_first_page_only(monkeypatch):
    calls = []
    def api(path):
        calls.append(path)
        return [{"n": i} for i in range(100)] if path.endswith("&page=1") else []
    monkeypatch.setattr(runner, "api", api)
    assert len(runner.pages("owner/repo", "pulls?state=open")) == 100
    assert calls[-1].endswith("&page=2")
    assert all("?state=open&per_page" in call for call in calls)


def test_edited_issue_selects_only_its_open_pr(monkeypatch):
    prs = [{"number": 10, "state": "open", "base": {"ref": "develop"}, "body": "Refs #9"},
           {"number": 11, "state": "open", "base": {"ref": "main"}, "body": "Refs #8"}]
    monkeypatch.setattr(runner, "pages", lambda *_: prs)
    monkeypatch.setattr(runner, "api", lambda path: next(p for p in prs if path.endswith('/' + str(p['number']))))
    event = {"repository": {"full_name": "owner/repo"}, "issue": {"number": 9}, "action": "edited"}
    assert runner.resolve_targets("owner/repo", event) == [(10, 9)]



def test_background_push_only_evaluates_ready_prs(monkeypatch):
    prs = [
        {"number": 10, "state": "open", "draft": True, "base": {"ref": "develop"}, "body": "Refs #9"},
        {"number": 11, "state": "open", "draft": False, "base": {"ref": "main"}, "body": "Refs #8"},
        {"number": 12, "state": "open", "base": {"ref": "develop"}, "body": "Refs #7"},
    ]
    monkeypatch.setattr(runner, "pages", lambda *_: prs)
    monkeypatch.setattr(runner, "api", lambda path: next(p for p in prs if path.endswith("/" + str(p["number"]))))
    event = {"repository": {"full_name": "owner/repo"}, "ref": "refs/heads/develop"}
    assert runner.resolve_targets("owner/repo", event) == [(11, 8)]


def test_background_workflow_run_skips_only_draft_prs(monkeypatch):
    pr = {"number": 10, "state": "open", "draft": True,
          "base": {"ref": "develop"}, "body": "Refs #9",
          "head": {"sha": "b" * 40, "repo": {"full_name": "owner/repo"}}}
    monkeypatch.setattr(runner, "api", lambda *_: pr)
    monkeypatch.setattr(runner, "pages", lambda *_: [pr])
    event = {"repository": {"full_name": "owner/repo"},
             "workflow_run": {"event": "pull_request", "head_sha": "b" * 40,
                              "head_repository": {"full_name": "owner/repo"},
                              "pull_requests": [{"number": 10}]}}
    assert runner.resolve_targets("owner/repo", event) == []


def test_workflow_run_unions_live_associations_when_event_list_is_empty(monkeypatch):
    head = "b" * 40
    pr = {"number": 10, "state": "open", "draft": False, "base": {"ref": "develop"},
          "body": "Refs #9", "head": {"sha": head, "repo": {"full_name": "owner/repo"}}}
    monkeypatch.setattr(runner, "api", lambda *_args, **_kwargs: pr)
    monkeypatch.setattr(runner, "pages", lambda *_args, **_kwargs: [pr])
    event = {"repository": {"full_name": "owner/repo"}, "workflow_run": {
        "event": "pull_request", "head_sha": head, "head_repository": {"full_name": "owner/repo"},
        "pull_requests": [],
    }}

    assert runner.resolve_targets("owner/repo", event) == [(10, 9)]


def test_explicit_pr_and_issue_events_preserve_draft_revocation(monkeypatch):
    pr = {"number": 10, "state": "open", "draft": True,
          "base": {"ref": "develop"}, "body": "Refs #9",
          "head": {"sha": "e" * 40, "repo": {"full_name": "owner/repo"}}}
    monkeypatch.setattr(runner, "api", lambda *_: pr)
    monkeypatch.setattr(runner, "pages", lambda *_: [pr])
    base = {"repository": {"full_name": "owner/repo"}}
    assert runner.resolve_targets("owner/repo", {**base, "pull_request": {
        "number": 10, "head": {"sha": "e" * 40, "repo": {"full_name": "owner/repo"}}
    }}) == [(10, 9)]
    assert runner.resolve_targets(
        "owner/repo", {**base, "issue": {"number": 9}, "action": "edited"}
    ) == [(10, 9)]


def test_no_recursive_workflow_trigger(tmp_path):
    root = Path(__file__).resolve().parents[1]
    workflow = (root / ".github/workflows/session-review.yml").read_text()
    assert '"Verify session review' not in workflow.split("workflow_run:", 1)[1].split("types:", 1)[0]
    assert "pull_request_target:" in workflow
    assert "checks: write" in workflow
    assert "contents: write" not in workflow
    assert "secrets." not in workflow
    assert "self-hosted" not in workflow
    assert "github.event.pull_request.head.sha" not in workflow
    assert "persist-credentials: false" in workflow


def test_pull_request_event_starts_pending_check_before_live_target_lookup(monkeypatch, tmp_path):
    head = "a" * 40
    event_path = tmp_path / "event.json"
    event_path.write_text(json.dumps({
        "repository": {"full_name": "owner/repo"},
        "pull_request": {"number": 10, "head": {"sha": head, "repo": {"full_name": "owner/repo"}}},
    }))
    writes = []
    check = {"id": 12, "name": runner.CHECK_NAME, "head_sha": head,
             "status": "in_progress", "conclusion": None, "app": {"id": 15368}}

    def api(path, *, method="GET", data=None):
        writes.append((path, method, copy.deepcopy(data)))
        if method == "POST":
            return copy.deepcopy(check)
        if method == "GET" and "/commits/" in path:
            return {"total_count": 0, "check_runs": []}
        if method == "GET":
            return copy.deepcopy(check)
        assert method == "PATCH" and data["conclusion"] == "failure"
        check.update(status="completed", conclusion="failure")
        return copy.deepcopy(check)

    def unavailable(repo, event):
        assert repo == "owner/repo"
        assert any(method == "POST" for _, method, _ in writes)
        raise OSError("live PR lookup unavailable")

    monkeypatch.setattr(runner, "api", api)
    monkeypatch.setattr(runner, "resolve_targets", unavailable)
    monkeypatch.setenv("GITHUB_RUN_ID", "12345")
    monkeypatch.setattr(runner.sys, "argv", [
        "verify_session_review.py", "--repo", "owner/repo", "--event", str(event_path)
    ])
    assert runner.main() == 2

    assert [write[1] for write in writes] == ["GET", "POST", "GET", "PATCH"]
    assert writes[1][2]["head_sha"] == head
    assert writes[1][2]["status"] == "in_progress"
    assert writes[-1][2]["conclusion"] == "failure"
    assert check["status"] == "completed" and check["conclusion"] == "failure"


def test_workflow_run_replaces_old_success_before_live_pr_lookup(monkeypatch, tmp_path):
    head = "b" * 40
    event_path = tmp_path / "event.json"
    event_path.write_text(json.dumps({
        "repository": {"full_name": "owner/repo"},
        "workflow_run": {
            "event": "pull_request",
            "head_sha": head,
            "head_repository": {"full_name": "owner/repo"},
            "pull_requests": [],
        },
    }))
    old_success = {"id": 11, "name": runner.CHECK_NAME, "head_sha": head,
                   "status": "completed", "conclusion": "success", "app": {"id": 15368}}
    checks = [old_success]
    writes = []

    def api(path, *, method="GET", data=None):
        writes.append((path, method, copy.deepcopy(data)))
        if method == "POST":
            assert path == "/repos/owner/repo/check-runs"
            pending = {"id": 12, "name": runner.CHECK_NAME, "head_sha": head,
                       "status": "in_progress", "conclusion": None, "app": {"id": 15368}}
            checks.append(pending)
            return copy.deepcopy(pending)
        if method == "PATCH" and path == "/repos/owner/repo/check-runs/11":
            return copy.deepcopy(old_success)  # GitHub retained the terminal status.
        if method == "GET":
            assert path == "/repos/owner/repo/check-runs/12"
            return copy.deepcopy(checks[-1])
        assert method == "PATCH" and data["conclusion"] == "failure"
        checks[-1].update(status="completed", conclusion="failure")
        return copy.deepcopy(checks[-1])

    def unavailable(*_args, **_kwargs):
        assert any(method == "POST" for _, method, _ in writes)
        assert checks[-1]["status"] == "in_progress"
        raise OSError("live PR lookup unavailable")

    def pages(_repo, _endpoint, *, field=None):
        if field == "check_runs":
            return copy.deepcopy(checks)
        return unavailable()

    monkeypatch.setattr(runner, "api", api)
    monkeypatch.setattr(runner, "pages", pages)
    monkeypatch.setenv("GITHUB_RUN_ID", "12345")
    monkeypatch.setattr(runner.sys, "argv", [
        "verify_session_review.py", "--repo", "owner/repo", "--event", str(event_path)
    ])
    assert runner.main() == 2

    assert [write[1] for write in writes] == ["PATCH", "POST", "GET", "PATCH"]
    assert checks[0] == old_success
    assert checks[-1]["head_sha"] == head
    assert checks[-1]["status"] == "completed"
    assert checks[-1]["conclusion"] == "failure"
    assert writes[0][0] == "/repos/owner/repo/check-runs/11"
    assert writes[0][2]["status"] == "in_progress"
    assert writes[1][2]["head_sha"] == head
    assert writes[1][2]["status"] == "in_progress"
    assert writes[-1][2]["conclusion"] == "failure"


@pytest.mark.parametrize(("base_ref", "draft"), [("release", False), ("develop", True)])
def test_workflow_run_completes_nonapplicable_target_without_orphaned_pending_check(
    monkeypatch, tmp_path, base_ref, draft
):
    head = "d" * 40
    event_path = tmp_path / "event.json"
    event_path.write_text(json.dumps({
        "repository": {"full_name": "owner/repo"},
        "workflow_run": {
            "event": "pull_request",
            "head_sha": head,
            "head_repository": {"full_name": "owner/repo"},
            "pull_requests": [{"number": 10}],
        },
    }))
    old_success = {"id": 11, "name": runner.CHECK_NAME, "head_sha": head,
                   "status": "completed", "conclusion": "success"}
    checks = [old_success]
    writes = []
    pr = {"number": 10, "state": "open", "draft": draft,
          "base": {"ref": base_ref}, "body": "Refs #9",
          "head": {"sha": head, "repo": {"full_name": "owner/repo"}}}

    def api(path, *, method="GET", data=None):
        writes.append((path, method, copy.deepcopy(data)))
        if method == "POST":
            pending = {"id": 12, "name": runner.CHECK_NAME, "head_sha": head,
                       "status": "in_progress", "conclusion": None, "app": {"id": 15368}}
            checks.append(pending)
            return copy.deepcopy(pending)
        if path == "/repos/owner/repo/pulls/10":
            assert method == "GET"
            return copy.deepcopy(pr)
        if method == "GET":
            assert path == "/repos/owner/repo/check-runs/12"
            return copy.deepcopy(checks[-1])
        assert method == "PATCH" and data["conclusion"] == "failure"
        checks[-1].update(status="completed", conclusion="failure")
        return copy.deepcopy(checks[-1])

    def pages(_repo, endpoint, *, field=None):
        if field == "check_runs":
            return []
        return [pr] if endpoint.endswith("/pulls") else []

    monkeypatch.setattr(runner, "api", api)
    monkeypatch.setattr(runner, "pages", pages)
    monkeypatch.setenv("GITHUB_RUN_ID", "12345")
    monkeypatch.setattr(runner.sys, "argv", [
        "verify_session_review.py", "--repo", "owner/repo", "--event", str(event_path)
    ])

    assert runner.main() == 0

    assert checks[0] == old_success
    assert checks[-1]["status"] == "completed"
    assert checks[-1]["conclusion"] == "failure"
    assert writes[0][0] == "/repos/owner/repo/check-runs"
    assert writes[1][0] == "/repos/owner/repo/pulls/10"
    assert writes[-1][2]["conclusion"] == "failure"


def test_workflow_run_preflight_rejects_foreign_head_repository(monkeypatch):
    monkeypatch.setattr(
        runner, "begin_check",
        lambda *_args, **_kwargs: pytest.fail("foreign workflow_run must not start a check"),
    )
    event = {
        "repository": {"full_name": "owner/repo"},
        "workflow_run": {
            "event": "pull_request",
            "head_sha": "c" * 40,
            "head_repository": {"full_name": "fork/repo"},
        },
    }

    with pytest.raises(ValueError, match="head repository mismatch"):
        runner.preflight_pull_request_check("owner/repo", event)


def test_pull_request_preflight_rejects_foreign_head_before_check_creation(monkeypatch):
    monkeypatch.setattr(
        runner, "begin_check",
        lambda *_args, **_kwargs: pytest.fail("foreign pull_request must not start a check"),
    )
    event = {
        "repository": {"full_name": "owner/repo"},
        "pull_request": {
            "number": 10,
            "head": {"sha": "a" * 40, "repo": {"full_name": "fork/repo"}},
        },
    }

    with pytest.raises(ValueError, match="head repository mismatch"):
        runner.preflight_pull_request_check("owner/repo", event)


def test_workflow_run_with_moved_head_fails_the_obsolete_preflight(monkeypatch, tmp_path):
    old_head, live_head = "a" * 40, "b" * 40
    pr = {"number": 10, "state": "open", "draft": False, "base": {"ref": "develop"},
          "body": "Refs #9", "head": {"sha": live_head, "repo": {"full_name": "owner/repo"}}}
    backend = EventBackend(old_head, pr)

    def pages(_repo, endpoint, *, field=None):
        if field == "check_runs":
            return []
        return [pr] if endpoint.endswith("/pulls") else []

    monkeypatch.setattr(runner, "api", backend.api)
    monkeypatch.setattr(runner, "pages", pages)
    monkeypatch.setenv("GITHUB_RUN_ID", "12345")
    event_path = tmp_path / "event.json"
    event_path.write_text(json.dumps({
        "repository": {"full_name": "owner/repo"},
        "workflow_run": {"event": "pull_request", "head_sha": old_head,
                         "head_repository": {"full_name": "owner/repo"},
                         "pull_requests": [{"number": 10}]},
    }))
    monkeypatch.setattr(runner.sys, "argv", [
        "verify_session_review.py", "--repo", "owner/repo", "--event", str(event_path)
    ])

    assert runner.main() == 0

    assert backend.check["head_sha"] == old_head
    assert backend.check["status"] == "completed"
    assert backend.check["conclusion"] == "failure"
    assert [write[1] for write in backend.writes] == ["POST", "GET", "GET", "PATCH"]
    assert not any(write[2] and write[2].get("conclusion") == "success" for write in backend.writes)


def test_evaluate_closes_preflight_when_initial_pr_lookup_fails(monkeypatch):
    head = "c" * 40
    pr = {"number": 10}
    backend = EventBackend(head, pr)
    backend.check = {"id": 42, "name": runner.CHECK_NAME, "head_sha": head,
                     "status": "in_progress", "conclusion": None, "app": {"id": 15368}}

    def api(path, *, method="GET", data=None):
        if path == "/repos/owner/repo/pulls/10":
            raise ValueError("initial PR query unavailable")
        return backend.api(path, method=method, data=data)

    monkeypatch.setattr(runner, "api", api)
    monkeypatch.setenv("GITHUB_RUN_ID", "12345")

    assert runner.evaluate("owner/repo", 10, 9, preflight=(head, 42)) == 2

    assert backend.check["status"] == "completed"
    assert backend.check["conclusion"] == "failure"
    assert "initial PR query unavailable" in backend.check["output"]["summary"]


def test_main_closes_preflight_when_evaluation_raises_unexpectedly(monkeypatch, tmp_path):
    head = "d" * 40
    pr = {"number": 10, "state": "open", "draft": False, "base": {"ref": "develop"},
          "body": "Refs #9", "head": {"sha": head, "repo": {"full_name": "owner/repo"}}}
    backend = EventBackend(head, pr)
    monkeypatch.setattr(runner, "api", backend.api)
    monkeypatch.setattr(runner, "pages", lambda *_args, **_kwargs: [pr])
    monkeypatch.setattr(runner, "evaluate", lambda *_args, **_kwargs: (_ for _ in ()).throw(RuntimeError("boom")))
    monkeypatch.setenv("GITHUB_RUN_ID", "12345")
    event_path = tmp_path / "event.json"
    event_path.write_text(json.dumps({
        "repository": {"full_name": "owner/repo"},
        "pull_request": {"number": 10, "head": {"sha": head, "repo": {"full_name": "owner/repo"}}},
    }))
    monkeypatch.setattr(runner.sys, "argv", [
        "verify_session_review.py", "--repo", "owner/repo", "--event", str(event_path)
    ])

    assert runner.main() == 2

    assert backend.check["head_sha"] == head
    assert backend.check["status"] == "completed"
    assert backend.check["conclusion"] == "failure"
    assert [write[1] for write in backend.writes] == ["POST", "GET", "GET", "PATCH"]


def test_revocation_watermark_survives_missing_report(monkeypatch):
    check = {"id": 5, "head_sha": "a" * 40, "name": runner.CHECK_NAME, "app": {"id": 15368},
             "output": {"text": json.dumps({"review_comment_id": 41})}}
    monkeypatch.setattr(runner, "api", lambda *_: {"total_count": 1, "check_runs": [check]})
    assert runner.review_journal("owner/repo", "a" * 40)[0] == 41


@pytest.mark.parametrize("base_ref", ["develop", "main"])
def test_publication_reuses_same_verified_fingerprint(review_backend, base_ref):
    backend = review_backend
    if base_ref == "main":
        backend.change_identity("base_ref")
    assert backend.run() == 0
    first = copy.deepcopy(backend.checks[-1])
    assert backend.run() == 0
    assert len(backend.checks) == 1
    assert backend.checks[-1]["id"] == first["id"]
    assert backend.checks[-1]["external_id"] == first["external_id"]
    assert backend.rechecks == 2  # Reuse still revalidates live authority/evidence.
    assert [method for method, _ in backend.writes] == ["POST", "PATCH", "PATCH", "PATCH"]


def test_packet_rebuilds_full_diff_from_immutable_blobs_not_truncated_patch(monkeypatch):
    reads = []
    def read(repo, path, sha):
        reads.append((path, sha))
        return (b"old\n" if sha == "b" * 40 else b"new\n"), "blob-sha"
    monkeypatch.setattr(runner, "content", read)
    files, diffs = runner.freeze_files("owner/repo", [{"status": "modified", "filename": "src.py", "patch": "TRUNCATED"}],
                                      "b" * 40, "a" * 40)
    assert files == {"base/src.py": "old\n", "head/src.py": "new\n"}
    assert "-old" in diffs["src.py"] and "+new" in diffs["src.py"]
    assert "TRUNCATED" not in diffs["src.py"]
    assert reads == [("src.py", "b" * 40), ("src.py", "a" * 40)]


def test_owner_authorization_needs_no_extra_account_or_admin_secret(monkeypatch):
    monkeypatch.setattr(runner, "api", lambda *_: {"owner": {"type": "User", "id": 123, "login": "owner"}})
    assert runner.authorized_operator("owner/repo", {"id": 123, "login": "owner"}) is True


def test_edit_revokes_even_with_equal_second_timestamps(monkeypatch, tmp_path):
    path = tmp_path / "event.json"
    path.write_text(json.dumps({"action": "edited", "comment": {"id": 41, "body": runner.PREFIX + "{}",
                          "user": {"id": 123, "login": "owner", "type": "User"}}}))
    monkeypatch.setenv("GITHUB_EVENT_PATH", str(path))
    assert runner.event_review_id({"operators": [{"id": 123, "login": "owner"}]}) == 42


def test_failure_leaves_no_previous_green_as_latest_check(review_backend, monkeypatch):
    backend = review_backend
    assert backend.run() == 0
    def blocked(*args, **kwargs):
        raise ValueError("certificate missing")
    monkeypatch.setattr(runner, "prepare", blocked)
    assert backend.run() == 2
    assert len(backend.checks) == 1
    assert backend.checks[-1]["status"] == "completed"
    assert backend.checks[-1]["conclusion"] == "failure"
    assert "certificate missing" in backend.checks[-1]["output"]["summary"]


def test_pending_prerequisites_defer_without_authorizing_and_resume(review_backend):
    backend = review_backend
    backend.seed(1)  # Same-SHA success must be invalidated before deferring.
    pending = True

    def readiness():
        if pending:
            raise runner.RequiredChecksNotReadyError("required exact-HEAD check pending: Structure and tests")

    backend.on_prepare = readiness
    assert backend.run() == 0
    assert len(backend.checks) == 1
    assert backend.checks[-1]["status"] == "in_progress"
    assert backend.checks[-1].get("conclusion") is None
    assert not any(data.get("conclusion") in {"success", "failure"} for _, data in backend.writes)

    pending = False
    assert backend.run() == 0
    assert backend.checks[-1]["status"] == "completed"
    assert backend.checks[-1]["conclusion"] == "success"


def test_workflow_run_reuses_one_pending_check_across_retries(review_backend, monkeypatch, tmp_path):
    backend = review_backend
    event_path = tmp_path / "workflow-run.json"
    event_path.write_text(json.dumps({
        "repository": {"full_name": "owner/repo"},
        "workflow_run": {
            "event": "pull_request",
            "head_sha": backend.pr["head"]["sha"],
            "head_repository": {"full_name": "owner/repo"},
            "pull_requests": [{"number": 10}],
        },
    }))
    monkeypatch.setenv("GITHUB_EVENT_PATH", str(event_path))
    monkeypatch.setattr(runner.sys, "argv", [
        "verify_session_review.py", "--repo", "owner/repo", "--event", str(event_path)
    ])

    def readiness():
        raise runner.RequiredChecksNotReadyError(
            "required exact-HEAD check pending: Structure and tests"
        )

    backend.on_prepare = readiness
    for attempt in range(2):
        assert runner.main() == 0
        assert len(backend.checks) == 1
        assert backend.checks[0]["status"] == "in_progress"
        assert backend.checks[0].get("conclusion") is None
        if attempt == 0:
            backend.checks[0]["output"]["text"] = json.dumps({"minimum_comment_id": 23})

    assert [method for method, _ in backend.writes] == ["POST", "PATCH"]
    assert json.loads(backend.checks[0]["output"]["text"])["minimum_comment_id"] == 23
    active = [
        check for check in backend.checks
        if check.get("status") in {"queued", "in_progress"} and check.get("conclusion") is None
    ]
    assert len(active) == 1


def test_preflight_journal_failure_publishes_terminal_failure(review_backend, monkeypatch, tmp_path):
    backend = review_backend
    backend.seed(1)
    event_path = tmp_path / "workflow-run.json"
    event_path.write_text(json.dumps({
        "repository": {"full_name": "owner/repo"},
        "workflow_run": {
            "event": "pull_request",
            "head_sha": backend.pr["head"]["sha"],
            "head_repository": {"full_name": "owner/repo"},
            "pull_requests": [{"number": 10}],
        },
    }))
    monkeypatch.setattr(
        runner, "review_journal",
        lambda *_args: (_ for _ in ()).throw(OSError("journal unavailable")),
    )
    monkeypatch.setenv("GITHUB_EVENT_PATH", str(event_path))
    monkeypatch.setattr(runner.sys, "argv", [
        "verify_session_review.py", "--repo", "owner/repo", "--event", str(event_path)
    ])

    assert runner.main() == 2

    assert backend.checks[0]["status"] == "completed"
    assert backend.checks[0]["conclusion"] == "success"
    assert backend.checks[-1]["status"] == "completed"
    assert backend.checks[-1]["conclusion"] == "failure"
    assert (
        "Prior exact-SHA review journal unavailable"
        in backend.checks[-1]["output"]["summary"]
    )
    assert [method for method, _ in backend.writes] == ["POST", "PATCH"]


@pytest.mark.parametrize("path", ["a//b", "a/./b", ".", "./", "a\x00b"])
def test_archive_rejects_path_aliases(path, tmp_path):
    # Pure-path aliases must not overwrite previously validated members.
    assert runner.safe_path(path) is False


def test_edit_removing_marker_still_revokes(monkeypatch, tmp_path):
    path = tmp_path / "event.json"
    path.write_text(json.dumps({"action": "edited", "comment": {"id": 41, "body": "removed marker",
                    "user": {"id": 123, "login": "owner", "type": "User"}},
                    "changes": {"body": {"from": runner.PREFIX + "{}"}}}))
    monkeypatch.setenv("GITHUB_EVENT_PATH", str(path))
    assert runner.event_review_id({"operators": [{"id": 123, "login": "owner"}]}) == 42



def test_ambiguous_pr_reference_is_retained_for_revocation(monkeypatch):
    head = "f" * 40
    pr = {"number": 10, "state": "open", "base": {"ref": "develop"}, "body": "Refs #9\nRefs #8",
          "head": {"sha": head, "repo": {"full_name": "owner/repo"}}}
    monkeypatch.setattr(runner, "api", lambda *_: pr)
    monkeypatch.setattr(runner, "pages", lambda *_: [pr])
    event = {"repository": {"full_name": "owner/repo"}, "pull_request": {
        "number": 10, "head": {"sha": head, "repo": {"full_name": "owner/repo"}}
    }}
    assert runner.resolve_targets("owner/repo", event) == [(10, 0)]


def test_review_revocation_events_are_queued_not_replaced():
    root = Path(__file__).resolve().parents[1]
    workflow = (root / ".github/workflows/session-review.yml").read_text()
    assert "  queue: max\n" in workflow
    assert "  cancel-in-progress: false\n" in workflow


class ReviewBackend:
    """GitHub boundary fixture; evaluate, identity checks and publication stay real."""

    def __init__(self, monkeypatch, tmp_path):
        self.packet, self.report, comment, self.files, self.passed = fixtures()
        self.policy = policy()
        self.issue = {"number": 9, "title": "Exact evidence", "body": "## Requisitos\n- Validar evidencia.\n"}
        self.policy_path = tmp_path / runner.POLICY_PATH
        self.policy_path.parent.mkdir(parents=True)
        self.policy_path.write_bytes(runner.canonical(self.policy))
        self.packet["identity"].update(issue_sha256=runner.digest(self.issue["body"].encode()),
                                     policy_sha256=runner.digest(self.policy_path.read_bytes()))
        self.tree_sha = self.packet["identity"]["tree_sha"]
        self.report["identity"] = copy.deepcopy(self.packet["identity"])
        comment["body"] = runner.PREFIX + json.dumps(self.report)
        comment["url"] = "https://example.org/repos/owner/repo/issues/comments/20"
        comment["issue_url"] = "https://example.org/repos/owner/repo/issues/10"
        self.comments = [comment]
        self.pr = {"number": 10, "state": "open", "draft": False, "body": "Refs #9",
                   "head": {"sha": "a" * 40, "repo": {"full_name": "owner/repo"}},
                   "base": {"sha": "b" * 40, "ref": "develop", "repo": {"full_name": "owner/repo"}},
                   "merge_commit_sha": "c" * 40}
        self.checks, self.writes, self.journal_reads = [], [], []
        self.on_prepare = self.on_recheck = lambda: None
        self.get_comment_form = lambda comment: comment
        self.operator_authorized = True
        self.review_get_reads = self.review_list_reads = 0
        self.rechecks = 0
        monkeypatch.setattr(runner, "ROOT", tmp_path)
        monkeypatch.setattr(runner, "api", self.api)
        monkeypatch.setattr(runner, "prepare", self.prepare)
        monkeypatch.setattr(runner, "recheck_inputs", self.recheck)
        monkeypatch.setattr(runner, "authorized_operator", lambda *_: self.operator_authorized)
        monkeypatch.setenv("GITHUB_RUN_ID", "123")
        monkeypatch.delenv("GITHUB_EVENT_PATH", raising=False)

    def prepare(self, *args, **kwargs):
        self.on_prepare()
        return copy.deepcopy((self.packet, self.policy, self.files, self.passed))

    def recheck(self, packet, workflow_change=None):
        self.rechecks += 1
        self.on_recheck()

    def run(self):
        return runner.evaluate("owner/repo", 10, 9)

    def seed(self, count):
        self.checks = [{"id": i + 1, "name": runner.CHECK_NAME, "head_sha": "a" * 40,
            "app": {"id": 15368}, "status": "completed", "conclusion": "success",
            "output": {"text": json.dumps({"review_comment_id": 20})}} for i in range(count)]

    def change_identity(self, field):
        value = "e" * 40
        if field in {"head_sha", "base_sha"}:
            self.pr[field.split("_")[0]]["sha"] = value
        elif field == "base_ref":
            value = self.pr["base"]["ref"] = "main"
        elif field == "merge_preview_sha":
            self.pr["merge_commit_sha"] = value
        elif field == "tree_sha":
            self.tree_sha = value
        elif field == "issue_sha256":
            self.issue["body"] += "- Rejeitar evidencia obsoleta.\n"
            value = runner.digest(self.issue["body"].encode())
        else:
            self.policy_path.write_text(json.dumps(self.policy, indent=2))
            value = runner.digest(self.policy_path.read_bytes())
        self.packet["identity"][field] = value
        self.report["identity"][field] = value
        self.comments[0]["body"] = runner.PREFIX + json.dumps(self.report)

    def api(self, endpoint, *, method="GET", data=None):
        path = urlsplit(endpoint).path
        page = int(parse_qs(urlsplit(endpoint).query).get("page", [1])[0])
        if method != "GET":
            self.writes.append((method, copy.deepcopy(data)))
            if method == "POST":
                self.checks.append({"id": max((c["id"] for c in self.checks), default=0) + 1,
                                    "app": {"id": 15368}, **copy.deepcopy(data)})
                check = self.checks[-1]
            else:
                check = next(c for c in self.checks if c["id"] == int(path.rsplit("/", 1)[1]))
                check.update(copy.deepcopy(data))
            if data.get("status") == "in_progress":
                check["conclusion"] = None
            return copy.deepcopy(check)
        if "/commits/" in path and path.endswith("/pulls"):
            return [copy.deepcopy(self.pr)]
        if path.startswith("/repos/owner/repo/git/commits/"):
            head = path.rsplit("/", 1)[1]
            return {"sha": head, "tree": {"sha": self.tree_sha}}
        if "/commits/" in path:
            self.journal_reads.append(page)
            checks = sorted(self.checks, key=lambda c: c["id"], reverse=True)
            return {"total_count": len(checks), "check_runs": copy.deepcopy(checks[(page - 1) * 100:page * 100])}
        if path.endswith("/pulls/10"):
            return copy.deepcopy(self.pr)
        if path.endswith("/issues/9"):
            return copy.deepcopy(self.issue)
        if path.endswith("/issues/10/comments"):
            self.review_list_reads += 1
            return copy.deepcopy(self.comments[(page - 1) * 100:page * 100])
        if "/issues/comments/" in path:
            self.review_get_reads += 1
            comment_id = int(path.rsplit("/", 1)[1])
            matches = [c for c in self.comments if c["id"] == comment_id]
            if not matches:
                raise OSError("comment not found")
            return self.get_comment_form(copy.deepcopy(matches[0]))
        if "/check-runs/" in path:
            return copy.deepcopy(next(c for c in self.checks if c["id"] == int(path.rsplit("/", 1)[1])))
        raise AssertionError(endpoint)


@pytest.fixture
def review_backend(monkeypatch, tmp_path):
    return ReviewBackend(monkeypatch, tmp_path)


def test_evaluate_reuses_preflight_check_instead_of_creating_a_second_run(review_backend):
    backend = review_backend
    head = backend.pr["head"]["sha"]
    check_id = runner.begin_check("owner/repo", head, {"third_party_identity_proven": False}, [])

    assert runner.evaluate("owner/repo", 10, 9, preflight=(head, check_id)) == 0

    assert len(backend.checks) == 1
    assert backend.checks[0]["id"] == check_id
    assert backend.checks[0]["status"] == "completed"
    assert backend.checks[0]["conclusion"] == "success"
    assert [method for method, _ in backend.writes] == ["POST", "PATCH"]


@pytest.mark.parametrize("collision_at", ["initial", "terminal"])
def test_evaluate_blocks_shared_head_with_open_pr_outside_target_scope(review_backend, monkeypatch, collision_at):
    backend = review_backend
    head = backend.pr["head"]["sha"]
    other = {"number": 11, "state": "open", "draft": True,
             "head": {"sha": head, "repo": {"full_name": "owner/repo"}},
             "base": {"ref": "release"}}
    real_pages = runner.pages
    unique_reads = 0

    def pages(repo, endpoint, *, field=None):
        nonlocal unique_reads
        if endpoint.startswith(f"commits/{head}/pulls"):
            unique_reads += 1
            if collision_at == "initial" or unique_reads == 2:
                return [backend.pr, other]
            return [backend.pr]
        return real_pages(repo, endpoint, field=field)

    monkeypatch.setattr(runner, "pages", pages)

    assert backend.run() == 2

    assert unique_reads == (1 if collision_at == "initial" else 2)
    assert backend.checks[-1]["status"] == "completed"
    assert backend.checks[-1]["conclusion"] == "failure"
    assert "multiple open pull requests share this HEAD" in backend.checks[-1]["output"]["summary"]
    assert not any(data.get("conclusion") == "success" for _, data in backend.writes)


@pytest.mark.parametrize("field", ["head_sha", "base_sha", "base_ref", "merge_preview_sha", "tree_sha", "issue_sha256", "policy_sha256"])
def test_evaluate_rejects_changed_initial_identity(review_backend, field):
    backend = review_backend
    backend.on_prepare = lambda: backend.change_identity(field)
    assert backend.run() == 2
    assert backend.rechecks == 0
    assert backend.checks[-1]["head_sha"] == "a" * 40
    assert backend.checks[-1]["conclusion"] == "failure"
    assert "initial observation" in backend.checks[-1]["output"]["summary"]
    assert not any(body.get("conclusion") == "success" for _, body in backend.writes)


@pytest.mark.parametrize("field", ["head_sha", "base_sha", "base_ref", "merge_preview_sha", "tree_sha", "issue_sha256", "policy_sha256"])
def test_evaluate_rejects_target_change_before_publication(review_backend, field):
    backend = review_backend
    backend.on_recheck = lambda: backend.change_identity(field)
    assert backend.run() == 2
    assert backend.checks[-1]["head_sha"] == "a" * 40
    assert backend.checks[-1]["conclusion"] == "failure"
    assert "target changed before publication" in backend.checks[-1]["output"]["summary"]


@pytest.mark.parametrize("count", [99, 100, 101, 205, 2500])
def test_evaluate_reads_complete_journal_beyond_one_page(review_backend, count):
    backend = review_backend
    backend.seed(count)
    assert backend.run() == 0
    assert len(backend.checks) == count
    assert backend.checks[-1]["id"] == count
    assert backend.checks[-1]["conclusion"] == "success"
    assert backend.journal_reads == list(range(1, (count + 99) // 100 + 1))


def test_evaluate_preserves_revocation_across_pages_and_reuse(review_backend):
    backend = review_backend
    backend.seed(205)
    backend.checks[0]["output"]["text"] = json.dumps({"minimum_comment_id": 21})
    assert backend.run() == 2
    assert json.loads(backend.checks[-1]["output"]["text"])["minimum_comment_id"] == 21
    backend.checks.pop(0)  # The reused receipt retains the oldest revocation.
    assert backend.run() == 2
    backend.comments[0]["id"] = 22
    backend.comments[0]["url"] = "https://example.org/repos/owner/repo/issues/comments/22"
    assert backend.run() == 0
    assert backend.checks[-1]["id"] == 205
    assert len(backend.checks) == 204


def test_review_journal_rejects_inventory_above_page_budget(review_backend):
    backend = review_backend
    backend.seed(2501)
    with pytest.raises(ValueError, match="incomplete paginated inventory"):
        runner.review_journal("owner/repo", "a" * 40)
    assert backend.journal_reads == list(range(1, 26))


def test_evaluate_publishes_failure_when_journal_is_unreadable(review_backend, monkeypatch):
    backend = review_backend
    backend.seed(1)
    calls = []
    def broken_journal(*args):
        calls.append(args)
        raise ValueError("journal unavailable")
    monkeypatch.setattr(runner, "review_journal", broken_journal)
    assert backend.run() == 2
    assert len(calls) == 1
    assert backend.checks[-1]["status"] == "completed"
    assert backend.checks[-1]["conclusion"] == "failure"
    assert "journal unavailable" in backend.checks[-1]["output"]["summary"]


@pytest.mark.parametrize("raw", ["[]", "null", '{"x":1,"x":2}', '{"review_comment_id":true}'])
def test_evaluate_revokes_success_when_prior_receipt_is_malformed(review_backend, raw):
    backend = review_backend
    backend.seed(1)
    backend.checks[0]["output"]["text"] = raw
    assert backend.run() == 2
    assert backend.checks[-1]["status"] == "completed"
    assert backend.checks[-1]["conclusion"] == "failure"


@pytest.mark.parametrize("action", ["edited", "deleted", "rejected"])
def test_evaluate_revocation_survives_reuse_and_old_approval_fallback(review_backend, monkeypatch, tmp_path, action):
    backend = review_backend
    assert backend.run() == 0
    original = copy.deepcopy(backend.comments[0])
    latest = copy.deepcopy(original)
    latest["id"] = 21
    latest["url"] = "https://example.org/repos/owner/repo/issues/comments/21"
    if action == "rejected":
        report = copy.deepcopy(backend.report)
        report["conclusion"] = "rejected"
        latest["body"] = runner.PREFIX + json.dumps(report)
    elif action == "edited":
        latest["body"] = "marker removed"
    backend.comments = [original] if action == "deleted" else [original, latest]
    if action != "rejected":
        event = tmp_path / "event.json"
        event.write_text(json.dumps({"action": action, "comment": latest,
            "changes": {"body": {"from": original["body"]}}}))
        monkeypatch.setenv("GITHUB_EVENT_PATH", str(event))
    assert backend.run() == 2
    backend.comments = [original]
    monkeypatch.delenv("GITHUB_EVENT_PATH", raising=False)
    assert backend.run() == 2
    assert len(backend.checks) == 1
    assert backend.checks[-1]["conclusion"] == "failure"
    backend.comments[0]["id"] = 23
    backend.comments[0]["url"] = "https://example.org/repos/owner/repo/issues/comments/23"
    assert backend.run() == 0
    assert len(backend.checks) == 1


@pytest.mark.parametrize("action", ["edited", "deleted", "rejected"])
def test_evaluate_rejects_review_revoked_during_final_revalidation(review_backend, action):
    backend = review_backend
    original = copy.deepcopy(backend.comments[0])

    def revoke():
        if action == "deleted":
            backend.comments = []
            return
        changed = copy.deepcopy(original)
        if action == "edited":
            changed["body"] = "marker removed during verification"
        else:
            report = copy.deepcopy(backend.report)
            report["conclusion"] = "rejected"
            changed["body"] = runner.PREFIX + json.dumps(report)
        backend.comments = [changed]

    backend.on_recheck = revoke
    assert backend.run() == 2
    assert backend.checks[-1]["conclusion"] == "failure"
    assert not any(body.get("conclusion") == "success" for _, body in backend.writes)


def test_packet_collection_rejects_initial_head_drift_without_writing(review_backend, tmp_path):
    backend = review_backend
    backend.on_prepare = lambda: backend.change_identity("head_sha")
    destination = tmp_path / "packet.json"
    assert runner.evaluate("owner/repo", 10, 9, destination) == 2
    assert not destination.exists()
    assert backend.writes == []


def test_publish_rejects_receipt_for_another_sha_before_writing(review_backend):
    backend = review_backend
    with pytest.raises(ValueError, match="does not authorize"):
        runner.publish("owner/repo", "b" * 40, "success", "verified", {"identity": {"head_sha": "a" * 40}}, "123")
    assert backend.writes == []


@pytest.mark.parametrize("field,value", [
    ("head_sha", "b" * 40), ("name", "unrelated"), ("app", {"id": 999}),
    ("app", {"id": 15368.0}), ("id", 1.0),
])
def test_publish_rejects_a_check_for_another_target_or_publisher(review_backend, field, value):
    backend = review_backend
    backend.seed(1)
    backend.checks[0][field] = value
    with pytest.raises(ValueError, match="another target or publisher"):
        runner.publish("owner/repo", "a" * 40, "success", "verified", {"identity": {"head_sha": "a" * 40}}, "123", 1)
    assert backend.writes == []


@pytest.mark.parametrize("failure", ["truncated", "changed-count", "duplicate", "overflow"])
def test_review_journal_rejects_inconsistent_pages(review_backend, monkeypatch, failure):
    backend = review_backend
    backend.seed(101)
    def api(endpoint, **kwargs):
        result = backend.api(endpoint, **kwargs)
        if "page=2" in endpoint:
            if failure == "truncated":
                result["check_runs"] = []
            elif failure == "changed-count":
                result["total_count"] = 102
            elif failure == "overflow":
                result["check_runs"].append(copy.deepcopy(backend.checks[-1]))
            else:
                result["check_runs"] = [copy.deepcopy(backend.checks[-1])]
        return result
    monkeypatch.setattr(runner, "api", api)
    with pytest.raises(ValueError, match=r"inventory|duplicated"):
        runner.review_journal("owner/repo", "a" * 40)


def enable_origin_readback(backend, monkeypatch, tmp_path):
    trace = tmp_path / "trace"
    output = tmp_path / "outputs"
    monkeypatch.setenv("SESSION_REVIEW_ORIGIN_DIR", str(trace))
    monkeypatch.setenv("GITHUB_OUTPUT", str(output))
    monkeypatch.setenv("GITHUB_RUN_ID", "4321")
    monkeypatch.setenv("GITHUB_RUN_ATTEMPT", "2")

    def api(path, *, method="GET", data=None):
        row = backend.api(path, method=method, data=data)
        if method == "GET" and "/check-runs/" in path:
            row["check_suite"] = {"id": 19}
        return row

    monkeypatch.setattr(runner, "api", api)
    return trace, output


def test_review_accepts_only_presentation_differences_across_rest_forms(review_backend, monkeypatch, tmp_path, capsys):
    backend = review_backend
    enable_origin_readback(backend, monkeypatch, tmp_path)
    comment = backend.comments[0]
    comment["user"]["avatar_url"] = "https://avatars.example/synthetic-before"

    def single_form(value):
        # Initial selection differs only on pin. Final selection differs on
        # avatar and app only; accidentally using the initial pair must fail.
        if backend.rechecks == 0:
            value["pin"] = None
        else:
            value["user"]["avatar_url"] = "https://avatars.example/synthetic-after"
            value["performed_via_github_app"] = {"name": "synthetic-app"}
        return value

    backend.get_comment_form = single_form
    backend.on_recheck = lambda: comment.update(pin=None)
    assert backend.run() == 0
    logs = capsys.readouterr().out.splitlines()
    diagnostic = [line for line in logs if line.startswith("SESSION_REVIEW_REST_OBSERVATION ")]
    assert len(diagnostic) == 1
    assert json.loads(diagnostic[0].split(" ", 1)[1]) == {
        "run_id": 4321, "run_attempt": 2, "check_id": backend.checks[-1]["id"],
        "review_comment_id": comment["id"], "semantic_snapshot_equal": True,
        "presentation_differences": {"pin": False, "avatar_url": True, "performed_via_github_app": True},
    }
    assert not any(value in diagnostic[0] for value in ("synthetic-before", "synthetic-after", "synthetic-app"))
    assert runner.review_rest_presentation_differences(comment, copy.deepcopy(comment)) == {
        "pin": False, "avatar_url": False, "performed_via_github_app": False,
    }
    assert backend.review_list_reads == 3
    assert backend.review_get_reads == 2
    assert backend.rechecks == 1
    assert backend.checks[-1]["conclusion"] == "success"


def test_rest_diagnostic_does_not_disclose_raw_comment_or_metadata(
    review_backend, monkeypatch, tmp_path, capsys,
):
    backend = review_backend
    enable_origin_readback(backend, monkeypatch, tmp_path)
    listed = backend.comments[0]
    listed["pin"] = "SYNTHETIC_LIST_PIN"
    listed["user"]["avatar_url"] = "https://avatars.example/SYNTHETIC_LIST_AVATAR"
    listed["performed_via_github_app"] = {"name": "SYNTHETIC_LIST_APP", "id": 5101}
    listed["fixture_extension"] = {"opaque": "SYNTHETIC_RAW_EXTENSION"}

    def individual_form(comment):
        comment["pin"] = "SYNTHETIC_GET_PIN"
        comment["user"]["avatar_url"] = "https://avatars.example/SYNTHETIC_GET_AVATAR"
        comment["performed_via_github_app"] = {"name": "SYNTHETIC_GET_APP", "id": 5102}
        return comment

    backend.get_comment_form = individual_form
    assert backend.run() == 0
    lines = capsys.readouterr().out.splitlines()
    assert len(lines) == 2
    assert lines[0].startswith("SESSION_REVIEW_REST_OBSERVATION ")
    assert lines[1] == "Verified evidence-bound session review. Session separation is operator-attested, NOT third-party identity."
    assert json.loads(lines[0].split(" ", 1)[1]) == {
        "run_id": 4321, "run_attempt": 2, "check_id": backend.checks[-1]["id"], "review_comment_id": 20,
        "semantic_snapshot_equal": True,
        "presentation_differences": {"pin": True, "avatar_url": True, "performed_via_github_app": True},
    }
    transcript = "\n".join(lines)
    assert "SYNTHETIC_" not in transcript
    assert listed["body"] not in transcript
    assert "fixture_extension" not in transcript


def test_rest_diagnostic_schema_distinguishes_absent_null_and_identical_pin(capsys):
    proof = {"run_id": 30, "run_attempt": 2, "check_id": 40}
    listed = {"user": {"avatar_url": "https://avatars.example/avatar"}, "performed_via_github_app": {"id": 90}}
    for left, right, pin_changed in (
        (listed, copy.deepcopy(listed), False),
        (listed, {**copy.deepcopy(listed), "pin": None}, True),
        ({**listed, "pin": None}, {**copy.deepcopy(listed), "pin": None}, False),
    ):
        runner.log_successful_review("summary", proof, 50, left, right)
        diagnostic, summary = capsys.readouterr().out.splitlines()
        assert summary == "summary"
        assert diagnostic.startswith("SESSION_REVIEW_REST_OBSERVATION ")
        observation = json.loads(diagnostic.split(" ", 1)[1])
        assert observation == {
            "run_id": 30, "run_attempt": 2, "check_id": 40, "review_comment_id": 50,
            "semantic_snapshot_equal": True,
            "presentation_differences": {"pin": pin_changed, "avatar_url": False, "performed_via_github_app": False},
        }
        assert observation["semantic_snapshot_equal"] is True
        assert all(type(value) is bool for value in observation["presentation_differences"].values())


def test_rest_diagnostic_cannot_start_transport_after_origin_is_durable(
    review_backend, monkeypatch, tmp_path, capsys,
):
    backend = review_backend
    trace, output = enable_origin_readback(backend, monkeypatch, tmp_path)
    api = runner.api
    unexpected = []
    log = runner.log_successful_review

    def guarded_api(path, *, method="GET", data=None):
        if output.exists():
            unexpected.append((method, path))
            raise OSError("unexpected transport after authenticated publication")
        return api(path, method=method, data=data)

    def observed_log(*args):
        assert list(trace.glob("*.json"))
        assert output.read_text() == "review_origin_present=true\n"
        return log(*args)

    monkeypatch.setattr(runner, "api", guarded_api)
    monkeypatch.setattr(runner, "log_successful_review", observed_log)
    assert backend.run() == 0
    assert unexpected == []
    assert capsys.readouterr().out.count("SESSION_REVIEW_REST_OBSERVATION ") == 1


def test_rest_diagnostic_preserves_complete_authenticated_api_sequence(
    review_backend, monkeypatch, tmp_path, capsys,
):
    backend = review_backend
    enable_origin_readback(backend, monkeypatch, tmp_path)
    api = runner.api
    observed = []

    def recorded_api(path, *, method="GET", data=None):
        observed.append((method, path.removeprefix("/repos/owner/repo/")))
        return api(path, method=method, data=data)

    monkeypatch.setattr(runner, "api", recorded_api)
    assert backend.run() == 0
    assert capsys.readouterr().out.count("SESSION_REVIEW_REST_OBSERVATION ") == 1
    commit = "commits/" + backend.pr["head"]["sha"]
    tree = "git/commits/" + backend.pr["head"]["sha"]
    assert observed == [
        ("GET", "pulls/10"),
        ("GET", f"{commit}/check-runs?check_name=Verify%20session%20review%20%28exact%20SHA%29&filter=all&per_page=100&page=1"),
        ("POST", "check-runs"),
        ("GET", f"{commit}/pulls?per_page=100&page=1"),
        ("GET", "issues/9"),
        ("GET", tree),
        ("GET", "issues/10/comments?per_page=100&page=1"),
        ("GET", "issues/comments/20"),
        ("GET", "issues/10/comments?per_page=100&page=1"),
        ("GET", "pulls/10"),
        ("GET", "issues/9"),
        ("GET", tree),
        ("GET", "issues/comments/20"),
        ("GET", "issues/10/comments?per_page=100&page=1"),
        ("GET", "pulls/10"),
        ("GET", "issues/9"),
        ("GET", tree),
        ("GET", f"{commit}/pulls?per_page=100&page=1"),
        ("GET", "check-runs/1"),
        ("PATCH", "check-runs/1"),
        ("GET", "check-runs/1"),
    ]


@pytest.mark.parametrize(("failure", "persistent"), [
    (OSError, False), (ValueError, False), (OSError, True), (ValueError, True),
])
def test_log_failure_cannot_revoke_authenticated_review(review_backend, monkeypatch, tmp_path, failure, persistent):
    backend = review_backend
    trace, output = enable_origin_readback(backend, monkeypatch, tmp_path)
    attempts = []

    def print_advisory(message):
        attempts.append(message)
        if persistent or message.startswith("SESSION_REVIEW_REST_OBSERVATION "):
            raise failure("synthetic log unavailable")

    monkeypatch.setattr(runner, "write_advisory_line", print_advisory)
    assert backend.run() == 0
    assert len(attempts) == 2
    assert attempts[0].startswith("SESSION_REVIEW_REST_OBSERVATION ")
    assert attempts[1].startswith("Verified evidence-bound session review")
    assert [body.get("conclusion") for _, body in backend.writes] == [None, "success"]
    check = backend.checks[-1]
    receipt = json.loads(check["output"]["text"])
    assert check["conclusion"] == "success"
    assert check["external_id"] == receipt["fingerprint"]
    assert json.loads((trace / f"{check['id']}.json").read_bytes()) == {
        "schema_version": 2, "run_id": 4321, "run_attempt": 2, "check_id": check["id"],
        "check_suite_id": 19, "receipt_sha256": runner.digest(runner.canonical(receipt)),
    }
    assert "presentation_differences" not in receipt
    assert output.read_text() == "review_origin_present=true\n"


@pytest.mark.parametrize("destination", ("working-pipe", "full-device", "closed-pipe"))
def test_successful_review_cli_preserves_origin_at_process_exit(tmp_path, destination):
    if destination == "full-device" and not Path("/dev/full").exists():
        pytest.skip("/dev/full is unavailable")
    script = r"""
import json
import sys
from pathlib import Path

import pytest
from tests.test_session_review_runner import ReviewBackend, enable_origin_readback, runner

destination = Path(sys.argv[1])
with pytest.MonkeyPatch.context() as patch:
    backend = ReviewBackend(patch, destination)
    trace, output = enable_origin_readback(backend, patch, destination)
    patch.setattr(sys, "argv", ["verify_session_review", "--repo", "owner/repo", "--pr", "10", "--issue", "9"])
    result = runner.main()
    check = backend.checks[-1]
    receipt = json.loads(check["output"]["text"])
    assert [data.get("conclusion") for _, data in backend.writes] == [None, "success"]
    assert check["conclusion"] == "success"
    assert check["external_id"] == receipt["fingerprint"]
    assert json.loads((trace / f"{check['id']}.json").read_bytes()) == {
        "schema_version": 2, "run_id": 4321, "run_attempt": 2, "check_id": check["id"],
        "check_suite_id": 19, "receipt_sha256": runner.digest(runner.canonical(receipt)),
    }
    assert output.read_text() == "review_origin_present=true\n"
    assert result == 0
raise SystemExit(result)
"""
    command = [sys.executable, "-EB", "-c", script, str(tmp_path)]
    options = {"cwd": runner.ROOT, "stderr": subprocess.PIPE, "text": True, "timeout": 15}
    if destination == "working-pipe":
        result = subprocess.run(command, stdout=subprocess.PIPE, check=False, **options)
        assert result.stdout.count("SESSION_REVIEW_REST_OBSERVATION ") == 1
        assert result.stdout.count("Verified evidence-bound session review") == 1
    elif destination == "full-device":
        with Path("/dev/full").open("wb", buffering=0) as stream:
            result = subprocess.run(command, stdout=stream, check=False, **options)
    else:
        reader, writer = os.pipe()
        os.close(reader)
        try:
            result = subprocess.run(command, stdout=writer, check=False, **options)
        finally:
            os.close(writer)
    assert result.returncode == 0, result.stderr
    assert "Exception ignored on flushing sys.stdout" not in result.stderr
    assert (tmp_path / "outputs").read_text() == "review_origin_present=true\n"


@pytest.mark.parametrize(("field", "value"), [
    ("body", "append"), ("id", 21), ("user.login", "intruder"),
    ("user.id", 456), ("user.type", "Bot"),
    ("created_at", "2026-10-26T11:00:01Z"),
    ("updated_at", "2026-10-26T11:00:01Z"),
    ("issue_url", "https://example.org/repos/owner/repo/issues/11"),
    ("url", "https://other.example/repos/owner/repo/issues/comments/20"),
])
def test_review_rejects_security_drift_between_rest_forms(review_backend, field, value):
    backend = review_backend

    def mutated_individual(comment):
        if field == "body":
            comment["body"] += " "  # Same ID and timestamps, different bytes.
        elif field.startswith("user."):
            comment["user"][field.split(".")[1]] = value
        else:
            comment[field] = value
            if field == "id":
                comment["url"] = f"https://example.org/repos/owner/repo/issues/comments/{value}"
        return comment

    backend.get_comment_form = mutated_individual
    assert backend.run() == 2
    assert backend.checks[-1]["conclusion"] == "failure"
    assert not any(body.get("conclusion") == "success" for _, body in backend.writes)


@pytest.mark.parametrize("mutation", ["missing-issue", "foreign-issue", "boolean-id", "missing-timestamp", "missing-comment-url"])
def test_review_rejects_invalid_binding_in_list_form(review_backend, mutation):
    backend = review_backend
    comment = backend.comments[0]
    if mutation == "missing-issue":
        del comment["issue_url"]
    elif mutation == "foreign-issue":
        comment["issue_url"] = "https://example.org/repos/owner/repo/issues/11"
    elif mutation == "boolean-id":
        comment["id"] = True
    elif mutation == "missing-comment-url":
        del comment["url"]
    else:
        del comment["created_at"]
        del comment["updated_at"]
    assert backend.run() == 2
    assert backend.checks[-1]["conclusion"] == "failure"


def test_review_rejects_second_individual_read_mutation_before_publication(review_backend):
    backend = review_backend
    reads = []

    def second_read_changes_body(comment):
        reads.append(comment["id"])
        if len(reads) == 2:
            comment["body"] += " "
        return comment

    backend.get_comment_form = second_read_changes_body
    assert backend.run() == 2
    assert len(reads) == 2
    assert backend.checks[-1]["conclusion"] == "failure"
    assert not any(body.get("conclusion") == "success" for _, body in backend.writes)


def test_review_rejects_later_invalid_report_during_final_revalidation(review_backend):
    backend = review_backend
    new_report = copy.deepcopy(backend.report)
    new_report["conclusion"] = "rejected"
    latest = copy.deepcopy(backend.comments[0])
    latest["id"] += 1
    latest["url"] = "https://example.org/repos/owner/repo/issues/comments/21"
    latest["body"] = runner.PREFIX + json.dumps(new_report)
    backend.on_recheck = lambda: backend.comments.append(latest)
    assert backend.run() == 2
    assert backend.checks[-1]["conclusion"] == "failure"
    assert not any(body.get("conclusion") == "success" for _, body in backend.writes)


def test_review_rechecks_operator_permission_before_publication(review_backend):
    backend = review_backend
    backend.on_recheck = lambda: setattr(backend, "operator_authorized", False)
    assert backend.run() == 2
    assert backend.checks[-1]["conclusion"] == "failure"
    assert not any(body.get("conclusion") == "success" for _, body in backend.writes)


@pytest.mark.parametrize("mutation", ["same-tree", "second-rotation", "changed-tree", "changed-parent"])
def test_evaluate_stable_certified_preview_during_github_recreation(review_backend, monkeypatch, mutation):
    backend = review_backend
    certified, first_live, later_live = "c" * 40, "d" * 40, "e" * 40
    backend.packet["certification_event_sha256"] = "f" * 64
    backend.packet["merge_preview_reconciliation"] = {
        "certified_sha": certified, "current_sha": first_live,
        "mode": "equivalent-ordered-parents-and-tree", "tree_sha": "1" * 40,
        "ordered_parents": ["b" * 40, "a" * 40]}
    backend.pr["merge_commit_sha"] = first_live
    original_api = backend.api

    def read(endpoint, *, method="GET", data=None):
        if "/git/commits/" in endpoint and method == "GET":
            sha = endpoint.rsplit("/", 1)[-1]
            if sha == backend.pr["head"]["sha"]:
                return {"sha": sha, "parents": [{"sha": "b" * 40}], "tree": {"sha": "7" * 40}}
            result = {"sha": sha, "parents": [{"sha": "b" * 40}, {"sha": "a" * 40}],
                      "tree": {"sha": "1" * 40}}
            if mutation == "changed-tree" and sha == first_live:
                result["tree"]["sha"] = "2" * 40
            if mutation == "changed-parent" and sha == first_live:
                result["parents"].reverse()
            return result
        return original_api(endpoint, method=method, data=data)

    monkeypatch.setattr(runner, "api", read)
    if mutation == "second-rotation":
        backend.on_recheck = lambda: backend.pr.update(merge_commit_sha=later_live)
    status = backend.run()
    if mutation in {"same-tree", "second-rotation"}:
        assert status == 0
        receipt = json.loads(backend.checks[-1]["output"]["text"])
        assert receipt["identity"]["merge_preview_sha"] == certified
        assert receipt["merge_preview_reconciliation"]["current_sha"] == (
            later_live if mutation == "second-rotation" else first_live)
        assert backend.checks[-1]["conclusion"] == "success"
    else:
        assert status == 2
        assert backend.checks[-1]["conclusion"] == "failure"


def test_final_pr_identity_recheck_blocks_concurrent_tree_change(review_backend, monkeypatch):
    """A preview replaced while final comment is read cannot reuse an old proof."""
    backend = review_backend
    original = "c" * 40
    current = "d" * 40
    changed = "e" * 40
    backend.packet["certification_event_sha256"] = "1" * 64
    backend.packet["merge_preview_reconciliation"] = {
        "certified_sha": original, "current_sha": current,
        "mode": "equivalent-ordered-parents-and-tree", "tree_sha": "2" * 40,
        "ordered_parents": ["b" * 40, "a" * 40]}
    backend.pr["merge_commit_sha"] = current
    original_api = backend.api
    responses = [0]

    def individual(comment):
        responses[0] += 1
        if responses[0] == 2:
            backend.pr["merge_commit_sha"] = changed
        return comment

    backend.get_comment_form = individual

    def reader(endpoint, *, method="GET", data=None):
        if "/git/commits/" in endpoint and method == "GET":
            sha = endpoint.rsplit("/", 1)[-1]
            if sha == backend.pr["head"]["sha"]:
                return {"sha": sha, "parents": [{"sha": "b" * 40}], "tree": {"sha": "7" * 40}}
            return {"sha": sha, "parents": [{"sha": "b" * 40}, {"sha": "a" * 40}],
                    "tree": {"sha": ("f" if sha == changed else "2") * 40}}
        return original_api(endpoint, method=method, data=data)

    monkeypatch.setattr(runner, "api", reader)
    assert backend.run() == 2
    assert responses[0] >= 2
    assert backend.checks[-1]["conclusion"] == "failure"
    assert all(body.get("conclusion") != "success" for _, body in backend.writes)

@pytest.mark.parametrize("case", ["trusted", "candidate-only", "tampered-blob", "partial-policy",
                                   "foreign-repo", "wrong-base"])
def test_native_audit_transport_is_read_only_from_authenticated_base(
        monkeypatch, case):
    """A GitHub-native opt-in is never selected from the untrusted PR HEAD."""
    import hashlib

    data = {
        "schema_version": 1, "repository": "owner/repo", "base_ref": "develop",
        "canonical": True, "audit_mode": "native-github",
        "legacy_handoff_policy": "not-required", "github_native_identity": True,
        "exact_sha_evidence": True, "independent_review": True, "remote_ci_evidence": True,
    }
    if case == "partial-policy":
        data["exact_sha_evidence"] = False
    elif case == "foreign-repo":
        data["repository"] = "another/repo"
    elif case == "wrong-base":
        data["base_ref"] = "main"
    raw = json.dumps(data).encode()
    sha = hashlib.sha1(b"blob " + str(len(raw)).encode() + b"\0" + raw,
                       usedforsecurity=False).hexdigest()
    seen = []

    def trusted_content(repo, path, ref):
        seen.append((repo, path, ref))
        if case == "candidate-only":
            raise ValueError("authenticated GitHub GET /repos/owner/repo/contents/file request failed (HTTP 404)")
        return raw, "f" * 40 if case == "tampered-blob" else sha

    monkeypatch.setattr(runner, "content", trusted_content)
    identity = {"repository": "owner/repo", "base_ref": "develop",
                "base_sha": "b" * 40, "head_sha": "a" * 40}
    if case in {"trusted", "candidate-only"}:
        observed = runner.trusted_audit_transport(identity)
        assert observed["mode"] == ("native-github-audit" if case == "trusted" else "certified-handoff")
    else:
        with pytest.raises(ValueError):
            runner.trusted_audit_transport(identity)
    assert len(seen) == 1
    assert seen[0][2] == identity["base_sha"]


@pytest.mark.parametrize(("changed_readback", "expected_field"), [
    (None, None),
    ("fingerprint", "external_id"),
    ("receipt-number", "receipt"),
    ("check-number", "check-id"),
    ("app-number", "app-id"),
    ("app-shape", "app-id"),
    ("name", "name"),
    ("head_sha", "head_sha"),
    ("status", "status"),
    ("conclusion", "conclusion"),
    ("receipt-malformed", "receipt"),
    ("receipt-missing", "receipt"),
    ("suite", "suite"),
    ("suite-shape", "suite"),
    ("api", "readback-api"),
    ("response", "response-shape"),
])
def test_terminal_check_readback_controls_origin_record(tmp_path, monkeypatch, capsys,
                                                         changed_readback, expected_field):
    head = "a" * 40
    backend = EventBackend(head, {})
    trace = tmp_path / "trace"
    output = tmp_path / "outputs"
    monkeypatch.setenv("SESSION_REVIEW_ORIGIN_DIR", str(trace))
    monkeypatch.setenv("GITHUB_OUTPUT", str(output))
    monkeypatch.setenv("GITHUB_RUN_ID", "4321")
    monkeypatch.setenv("GITHUB_RUN_ATTEMPT", "2")

    monkeypatch.setattr(runner, "api", backend.api)
    check_id = runner.begin_check("owner/repo", head, {}, [])
    observed_text = ""

    def api(path, *, method="GET", data=None):
        nonlocal observed_text
        response = backend.api(path, method=method, data=data)
        if method == "GET" and response.get("conclusion") == "success":
            if changed_readback == "api":
                raise ValueError("secret-value")
            if changed_readback == "response":
                return ["secret-value"]
            response["details_url"] = "https://github.com/owner/repo/runs/42"
            response["check_suite"] = {"id": 19}
            observed_receipt = json.loads(response["output"]["text"])
            if changed_readback == "fingerprint":
                response["external_id"] = "f" * 64
            elif changed_readback == "receipt-number":
                observed_receipt["schema_version"] = 1.0
            elif changed_readback == "check-number":
                response["id"] = 42.0
            elif changed_readback == "app-number":
                response["app"]["id"] = 15368.0
            elif changed_readback == "app-shape":
                response["app"] = "secret-value"
            elif changed_readback in {"name", "head_sha", "status", "conclusion"}:
                response[changed_readback] = "secret-value"
            elif changed_readback == "receipt-malformed":
                response["output"]["text"] = '{"secret-value":}'
                return response
            elif changed_readback == "receipt-missing":
                response["output"].pop("text")
                return response
            elif changed_readback == "suite":
                response["check_suite"]["id"] = 19.0
            elif changed_readback == "suite-shape":
                response["check_suite"] = "secret-value"
            observed_text = response["output"]["text"] = json.dumps(observed_receipt, indent=2)
        return response

    monkeypatch.setattr(runner, "api", api)
    receipt = {"schema_version": 1, "identity": {"head_sha": head}, "review_comment_id": 8}
    if changed_readback:
        with pytest.raises(runner.TerminalPublicationBlockedError) as raised:
            runner.publish_review_success("owner/repo", head, "done", receipt, check_id)
        assert str(raised.value) == (
            f"terminal review check could not be authenticated ({expected_field}); revocation-patch-confirmed"
        )
        assert "secret-value" not in str(raised.value)
        assert [method for _, method, _ in backend.writes] == ["POST", "GET", "PATCH", "GET", "PATCH"]
        assert backend.check["id"] == check_id
        assert backend.check["conclusion"] == "failure"
        assert not trace.exists()
        assert not output.exists()
        assert "SESSION_REVIEW_REST_OBSERVATION" not in capsys.readouterr().out
        return
    publication = runner.publish_review_success("owner/repo", head, "done", receipt, check_id)
    expected = {"schema_version": 2, "run_id": 4321, "run_attempt": 2, "check_id": 42,
                "check_suite_id": 19, "receipt_sha256": runner.digest(runner.canonical(json.loads(observed_text)))}
    assert publication == expected
    assert json.loads((trace / "42.json").read_bytes()) == expected
    assert output.read_text(encoding="utf-8") == "review_origin_present=true\n"
    assert backend.check["external_id"] == receipt["fingerprint"]
    assert backend.check["head_sha"] == head
    assert backend.check["details_url"].endswith("/actions/runs/4321")


@pytest.mark.parametrize(("fault", "expected_reason", "expected_remote", "disposition"), [
    ("persistent-get", "readback-api", "failure", "revocation-patch-confirmed"),
    ("lost-success-response", "success-patch-api", "failure", "revocation-patch-confirmed"),
    ("untrusted-success-response", "success-patch-response", "failure", "revocation-patch-confirmed"),
    ("origin-storage", "origin-storage", "failure", "revocation-patch-confirmed"),
    ("persistent-api", "readback-api", "success", "revocation-unknown"),
    ("untrusted-revocation-response", "readback-api", "failure", "revocation-unknown"),
])
def test_evaluate_compensates_terminal_failure_on_same_authenticated_check(
    review_backend, monkeypatch, tmp_path, capsys, fault, expected_reason, expected_remote, disposition,
):
    backend = review_backend
    trace, output = enable_origin_readback(backend, monkeypatch, tmp_path)
    underlying = runner.api
    terminal_operations = []
    success_attempted = False
    if fault == "origin-storage":
        monkeypatch.setenv("GITHUB_OUTPUT", str(tmp_path / "missing" / "outputs"))

    def api(path, *, method="GET", data=None):
        nonlocal success_attempted
        if "/check-runs/" in path:
            if method == "PATCH" and data.get("conclusion") == "success":
                success_attempted = True
                terminal_operations.append((method, path, "success"))
                result = underlying(path, method=method, data=data)
                if fault == "lost-success-response":
                    raise OSError("secret-value")
                if fault == "untrusted-success-response":
                    result["id"] = 99
                return result
            if success_attempted:
                terminal_operations.append((method, path, (data or {}).get("conclusion")))
                if method == "GET":
                    if fault == "origin-storage":
                        return underlying(path, method=method, data=data)
                    raise OSError("secret-value")
                if fault == "persistent-api":
                    raise OSError("secret-value")
                result = underlying(path, method=method, data=data)
                if fault == "untrusted-revocation-response":
                    result["app"]["id"] = 15368.0
                return result
        return underlying(path, method=method, data=data)

    monkeypatch.setattr(runner, "api", api)
    assert backend.run() == 2
    path = "/repos/owner/repo/check-runs/1"
    expected = [("PATCH", path, "success")]
    if fault not in {"lost-success-response", "untrusted-success-response"}:
        expected.append(("GET", path, None))
    expected.append(("PATCH", path, "failure"))
    assert terminal_operations == expected
    assert len(backend.checks) == 1
    assert backend.checks[0]["conclusion"] == expected_remote
    assert not list(trace.glob("*.json"))
    assert not output.exists()
    logs = capsys.readouterr()
    assert logs.out == ""
    assert logs.err.strip() == (
        f"BLOCK: terminal review check could not be authenticated ({expected_reason}); {disposition}"
    )
    assert "secret-value" not in logs.err


def test_v2_publication_requires_existing_preflight_check(review_backend, monkeypatch, tmp_path):
    backend = review_backend
    enable_origin_readback(backend, monkeypatch, tmp_path)
    head = backend.pr["head"]["sha"]
    with pytest.raises(ValueError, match="existing preflight check required"):
        runner.publish_review_success("owner/repo", head, "done", {"identity": {"head_sha": head}}, None)
    assert backend.writes == []


@pytest.mark.parametrize("case", ["reviewed", "missing-independent-review",
                                   "review-for-other-head-same-tree", "review-for-other-head-new-tree"])
def test_main_candidate_technical_evidence_does_not_grant_review_authority(review_backend, case):
    """Observe the actual protected verifier, not a real repository promotion."""
    backend = review_backend
    backend.change_identity("base_ref")
    if case == "missing-independent-review":
        backend.comments.clear()
    elif case == "review-for-other-head-same-tree":
        # P2: a review for another HEAD with the same material tree stays valid.
        foreign = copy.deepcopy(backend.report)
        foreign["identity"]["head_sha"] = "f" * 40
        backend.comments[0]["body"] = runner.PREFIX + json.dumps(foreign)
    elif case == "review-for-other-head-new-tree":
        foreign = copy.deepcopy(backend.report)
        foreign["identity"]["head_sha"] = "f" * 40
        foreign["identity"]["tree_sha"] = "6" * 40
        backend.comments[0]["body"] = runner.PREFIX + json.dumps(foreign)
    expected = "success" if case in {"reviewed", "review-for-other-head-same-tree"} else "failure"
    assert backend.run() == (0 if expected == "success" else 2)
    terminal = backend.checks[-1]
    assert (terminal["head_sha"], terminal["status"], terminal["conclusion"]) == (
        backend.pr["head"]["sha"], "completed", expected,
    )
    successes = [data for _, data in backend.writes if data.get("conclusion") == "success"]
    if expected == "success":
        assert len(successes) == 1
        assert json.loads(terminal["output"]["text"])["review_comment_id"] == backend.comments[0]["id"]
    else:
        assert not successes
