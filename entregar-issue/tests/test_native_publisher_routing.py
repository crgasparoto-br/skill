"""Authenticated base routing must not mistake a read failure for legacy absence."""
from __future__ import annotations

import base64
import hashlib
import json
from urllib.error import HTTPError

import publish_actions_handoff as publisher
import pytest

REPO = "owner/repo"
BASE = "b" * 40
ROOT, DOCS, AUDIT = ("1" * 40, "2" * 40, "3" * 40)


def native_api(case):
    contract = {
        "schema_version": 1, "repository": REPO, "base_ref": "develop",
        "canonical": True, "audit_mode": "native-github",
        "legacy_handoff_policy": "not-required", "github_native_identity": True,
        "exact_sha_evidence": True, "independent_review": True, "remote_ci_evidence": True,
    }
    if case == "foreign":
        contract["repository"] = "other/repo"
    raw = b"{bad JSON" if case == "malformed" else json.dumps(contract).encode()
    oid = hashlib.sha1(b"blob " + str(len(raw)).encode() + b"\0" + raw, usedforsecurity=False).hexdigest()

    def tree(sha, name, child, mode, kind):
        return {"sha": sha, "truncated": False,
                "tree": [{"path": name, "sha": child, "mode": mode, "type": kind}]}

    result = {
        f"git/commits/{BASE}": {"sha": BASE, "tree": {"sha": ROOT}},
        f"git/trees/{ROOT}": tree(ROOT, "docs", DOCS, "040000", "tree"),
        f"git/trees/{DOCS}": tree(DOCS, "audit", AUDIT, "040000", "tree"),
        f"git/trees/{AUDIT}": tree(AUDIT, "github-native-contract.json", oid, "100644", "blob"),
        f"git/blobs/{oid}": {"sha": oid, "encoding": "base64",
                              "content": base64.b64encode(raw).decode(), "size": len(raw)},
    }
    if case == "absent":
        result[f"git/trees/{AUDIT}"]["tree"] = []
    if case == "truncated":
        result[f"git/trees/{AUDIT}"]["truncated"] = True
    if case == "symlink":
        result[f"git/trees/{AUDIT}"]["tree"][0]["mode"] = "120000"
    if case == "symlink-parent":
        result[f"git/trees/{DOCS}"]["tree"][0]["mode"] = "120000"
    if case == "duplicate":
        result[f"git/trees/{AUDIT}"]["tree"] *= 2
    if case == "wrong-tree":
        result[f"git/trees/{AUDIT}"]["sha"] = "c" * 40
    if case == "wrong-commit":
        result[f"git/commits/{BASE}"]["sha"] = "c" * 40
    if case == "tampered":
        result[f"git/blobs/{oid}"]["content"] = base64.b64encode(raw.replace(b"owner", b"other")).decode()
    if case == "wrong-blob":
        result[f"git/blobs/{oid}"]["sha"] = "c" * 40
    if case == "bad-size":
        result[f"git/blobs/{oid}"]["size"] += 1
    if case == "bad-b64":
        result[f"git/blobs/{oid}"]["content"] = "!"

    def get(repo, endpoint):
        assert repo == REPO
        if case == "denied" and endpoint == f"git/trees/{AUDIT}":
            raise HTTPError("https://api.github.invalid", 404, "denied", None, None)
        return result[endpoint]

    return get


@pytest.mark.parametrize("case", [
    "valid", "absent", "truncated", "symlink", "symlink-parent", "duplicate",
    "wrong-tree", "wrong-commit", "wrong-blob", "tampered", "foreign", "malformed",
    "bad-size", "bad-b64", "denied",
])
def test_native_contract_only_authenticated_regular_blob(monkeypatch, case):
    monkeypatch.setattr(publisher, "api_get", native_api(case))
    if case in {"valid", "absent"}:
        assert publisher.native_transport_installed(REPO, BASE, "develop") is (case == "valid")
    else:
        with pytest.raises((ValueError, OSError)):
            publisher.native_transport_installed(REPO, BASE, "develop")


@pytest.mark.parametrize("case", [
    "native", "legacy-absent", "legacy-nonoptin", "base-drift", "base-ref-drift",
    "foreign-base", "foreign-head", "event-head-drift", "permission-denied",
])
def test_publish_optin_authenticates_before_artifact_or_write(tmp_path, monkeypatch, case):
    head = "a" * 40
    event = {"repository": {"full_name": REPO}, "workflow_run": {
        "id": 7, "status": "completed", "conclusion": "success", "event": "pull_request",
        "path": ".github/workflows/handoff-evidence.yml", "head_sha": head,
        "head_repository": {"full_name": REPO if case != "foreign-head" else "other/repo"},
        "pull_requests": [{"number": 9, "head": {"sha": "c" * 40 if case == "event-head-drift" else head}, "base": {
            "ref": "main" if case == "base-ref-drift" else "develop",
            "sha": "c" * 40 if case == "base-drift" else BASE,
        }}],
    }}
    live = {"state": "open", "head": {"sha": head, "ref": "feat/427", "repo": {"full_name": REPO}},
            "base": {"ref": "develop", "sha": BASE,
                     "repo": {"full_name": REPO if case != "foreign-base" else "other/repo"}}}
    calls = []
    source = native_api({"legacy-absent": "absent", "permission-denied": "denied"}.get(case, "valid"))

    def get(repo, endpoint):
        calls.append(endpoint)
        assert repo == REPO
        if endpoint == "pulls/9":
            return live
        if endpoint == "actions/runs/7/artifacts?per_page=100":
            return {"artifacts": []}
        return source(repo, endpoint)

    monkeypatch.setattr(publisher, "api_get", get)
    monkeypatch.setattr(publisher, "command", lambda *a, **kw: pytest.fail("no candidate checkout or write"))
    path = tmp_path / "event.json"
    path.write_text(json.dumps(event))
    if case == "native":
        assert publisher.publish(path, base_ref="develop", skip_native_publication=True) is None
        assert not any(p.startswith("actions/") for p in calls)
    elif case in {"legacy-absent", "legacy-nonoptin"}:
        with pytest.raises(ValueError, match="expected exactly one non-expired"):
            publisher.publish(path, base_ref="develop", skip_native_publication=case != "legacy-nonoptin")
        assert calls[-1] == "actions/runs/7/artifacts?per_page=100"
        if case == "legacy-nonoptin":
            assert not any(p.startswith("git/") for p in calls)
    else:
        with pytest.raises((ValueError, OSError)):
            publisher.publish(path, base_ref="develop", skip_native_publication=True)
        assert not any(p.startswith("actions/") for p in calls)
