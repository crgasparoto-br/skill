"""Discriminants for actual full Pytest context projection and protected plan."""
import hashlib
import json
from types import SimpleNamespace

import pytest

import collect_runner_grounding_execution as collector
import runner_pytest_context as context
from runner_grounding_execution import reconcile_runner_shards
from runner_grounding_provenance import context_from_authenticated_receipt, validate_runtime_plan


HEAD = "a" * 40
BASE = "b" * 40
PIN = "c" * 40


def plan():
    return {"mode": context.CONTEXT_MODE, "historical_tree_commits": [BASE],
            "child_reports": {"skill-regression-example.xml": ["suite::test_exact"]}}


def policy(*, full=True):
    runtime = {"node_image": context.NODE_IMAGE, "package_manager": "none",
               "package_manager_version": "", "environment": {}, "pytest_selectors": [],
               "invocations": {"node": {"selectors": ["test.js"], "partition": None}}}
    if full:
        runtime["pytest_context"] = plan()
    return {"runtime": runtime, "shards": {"node": {"runner": "node:test",
                                                    "version": context.NODE_VERSION,
                                                    "workspace": "/work/repo"}}}


def identity():
    return {"repository": "example/project", "pull_request_number": 3, "subject_sha": HEAD,
            "tooling_sha": PIN, "run_id": 12, "run_attempt": 2}


def test_full_suite_is_distinct_from_legacy_absence():
    p = policy()
    validate_runtime_plan(p["runtime"], p["shards"])
    assert context_from_authenticated_receipt(p, identity(), b"{}", base=BASE, issue=6, base_ref="develop") == {
        "identity": identity(), "shards": p["shards"], "receipt_sha256": hashlib.sha256(b"{}").hexdigest(),
        "pytest_lane": "required", "pytest_context": {"plan": plan(), "base": BASE, "issue": 6, "base_ref": "develop"}}
    legacy = policy(full=False)
    validate_runtime_plan(legacy["runtime"], legacy["shards"])
    value = context_from_authenticated_receipt(legacy, identity(), b"{}")
    assert value["pytest_lane"] == "none" and "pytest_context" not in value


@pytest.mark.parametrize("mutation", ["mode", "selectors", "image", "manager", "duplicate-root",
                                      "child-path", "child-alias", "git-env", "tooling-env", "socket-env"])
def test_protected_full_context_rejects_incompatible_or_colliding_plan(mutation):
    p = policy()
    runtime = p["runtime"]
    full = runtime["pytest_context"]
    if mutation == "mode":
        full["mode"] = "optional"
    elif mutation == "selectors":
        runtime["pytest_selectors"] = ["tests"]
    elif mutation == "image":
        runtime["node_image"] = "docker.io/library/node@sha256:" + "0" * 64
    elif mutation == "manager":
        runtime["package_manager"], runtime["package_manager_version"] = "npm", "11.0.0"
    elif mutation == "duplicate-root":
        full["historical_tree_commits"].append(BASE)
    elif mutation == "child-path":
        full["child_reports"] = {"../outside.xml": ["suite::test_exact"]}
    elif mutation == "child-alias":
        full["child_reports"]["skill-regression-example.xml"] *= 2
    else:
        key = {"git-env": "GIT_CONFIG_COUNT", "tooling-env": "HANDOFF_TOOLING",
               "socket-env": "SSH_AUTH_SOCK"}[mutation]
        runtime["environment"][key] = "/unsafe"
    with pytest.raises(ValueError):
        validate_runtime_plan(runtime, p["shards"])


def command(root, *args):
    return context.git(root, *args).stdout.decode("ascii").strip()


def commit(root, message):
    command(root, "add", ".")
    command(root, "-c", "user.name=Synthetic", "-c", "user.email=synthetic@example.invalid", "commit", "-qm", message)
    return command(root, "rev-parse", "HEAD")


def test_actual_git_projection_retains_ancestry_and_historical_names_without_old_blob(tmp_path):
    original = tmp_path / "original"
    original.mkdir()
    command(original, "init", "-q", "--template=", "--object-format=sha1")
    (original / "archived.txt").write_text("synthetic old bytes not authorized to leave history\n")
    base = commit(original, "synthetic initial")
    old = command(original, "rev-parse", "HEAD:archived.txt")
    (original / "archived.txt").unlink()
    (original / "current.txt").write_text("current material\n")
    head = commit(original, "synthetic current")
    work = tmp_path / "material"
    work.mkdir()
    (work / "current.txt").write_text("current material\n")
    meta = tmp_path / "projected-git"
    actual = context.project_git(original, meta, work, head, [base])
    assert actual["tree_roots"] == [head, base]
    assert old not in actual["objects"] and actual["historical_omissions"][old] == "blob"
    assert context.git(work, "ls-tree", "-r", "--name-only", base, git_dir=meta).stdout == b"archived.txt\n"
    assert context.git(work, "merge-base", "--is-ancestor", base, head, git_dir=meta).returncode == 0
    assert context.git(work, "cat-file", "-e", old, git_dir=meta, check=False).returncode != 0
    assert context.git(work, "diff", "--quiet", "HEAD", git_dir=meta).returncode == 0
    assert not (meta / "shallow").exists()
    assert not (meta / "objects" / "info" / "alternates").exists()
    assert "remote" not in (meta / "config").read_text()
    with pytest.raises(ValueError):
        context.project_git(original, tmp_path / "bad", work, head, ["d" * 40])


def test_actual_tooling_projection_is_only_pinned_complete_current_tree(tmp_path):
    source = tmp_path / "source"
    source.mkdir()
    command(source, "init", "-q", "--template=", "--object-format=sha1")
    (source / "tool.py").write_text("old = 1\n")
    commit(source, "old tooling")
    (source / "tool.py").write_text("new = 2\n")
    pin = commit(source, "pinned tooling")
    work = tmp_path / "tooling"
    work.mkdir()
    (work / "tool.py").write_text("new = 2\n")
    result = context.project_git(source, work / ".git", work, pin, [], single=True)
    assert result["historical_omissions"] == {}
    assert {oid for oid, facts in result["objects"].items() if facts["kind"] == "commit"} == {pin}
    assert context.git(work, "rev-parse", "HEAD").stdout.strip() == pin.encode()
    assert context.git(work, "diff", "--quiet", "HEAD").returncode == 0


def source_event():
    repo = "example/project"
    return {"repository": {"full_name": repo, "private": False}, "number": 3,
            "unrelated": "synthetic do not export", "pull_request": {"number": 3,
            "title": "Issue #6", "body": "synthetic extra text",
            "head": {"sha": HEAD, "repo": {"full_name": repo}},
            "base": {"sha": BASE, "ref": "develop", "repo": {"full_name": repo}}}}


@pytest.mark.parametrize("mutation", ["none", "private", "number", "head", "fork", "base-repository", "issue-conflict"])
def test_normalized_event_is_derived_from_real_canonical_parser(tmp_path, mutation):
    event = source_event()
    if mutation == "private":
        event["repository"]["private"] = True
    elif mutation == "number":
        event["number"] = 4
    elif mutation == "head":
        event["pull_request"]["head"]["sha"] = "e" * 40
    elif mutation == "fork":
        event["pull_request"]["head"]["repo"]["full_name"] = "foreign/project"
    elif mutation == "base-repository":
        event["pull_request"]["base"]["repo"]["full_name"] = "foreign/project"
    elif mutation == "issue-conflict":
        event["pull_request"]["body"] = "Refs #7"
    source, output = tmp_path / "event.json", tmp_path / "normalized.json"
    source.write_text(json.dumps(event))
    if mutation != "none":
        with pytest.raises(ValueError):
            context.normalize_event(source, output, identity())
        assert not output.exists()
    else:
        digest = context.normalize_event(source, output, identity())
        raw = output.read_bytes()
        assert digest == hashlib.sha256(raw).hexdigest()
        assert b"synthetic" not in raw and b"private" not in raw
        assert context.read_event(output) == ("example/project", 3, 6, HEAD, BASE)


def test_actual_child_report_refuses_failure_and_duplicate():
    good = b'<testsuite tests="1" failures="0" errors="0" skipped="0"><testcase classname="suite" name="test_exact"/></testsuite>'
    assert context.observed_child_cases(good) == ["suite::test_exact"]
    with pytest.raises(ValueError):
        context.observed_child_cases(good.replace(b'tests="1"', b'tests="2"'))
    with pytest.raises(ValueError):
        context.observed_child_cases(good.replace(b"/>", b"><skipped/></testcase>"))
    with pytest.raises(ValueError):
        context.observed_child_cases(good.replace(b"</testsuite>", b'<testcase classname="suite" name="test_exact"/></testsuite>'))


def test_container_full_context_is_readonly_except_bounded_result_mounts(tmp_path):
    host = SimpleNamespace(DOCKER="/usr/bin/docker", MAX_CONTAINER_FILE_BYTES=1)
    spec = {"material_git": tmp_path / "metadata", "tooling": tmp_path / "tooling",
            "event": tmp_path / "event", "repository": "example/project"}
    args = collector.container_args(host, "sha256:" + "a" * 64, tmp_path / "result",
                                    "pytest-full", context.NODE_VERSION,
                                    ["python", "-m", "pytest"], {}, pytest_context=spec,
                                    child_mount=tmp_path / "children")
    for value in ("--read-only", "none", "65534:65534", "ALL", "no-new-privileges"):
        assert value in args
    mounts = [args[i + 1] for i, arg in enumerate(args) if arg == "--mount"]
    for path in ("/work/repo/.git", "/tooling/skill", "/tooling/event.json"):
        assert any("dst=" + path + ",readonly" in arg for arg in mounts)
    assert any("dst=/work/pytest-evidence" in arg for arg in mounts)
    env = [args[i + 1] for i, arg in enumerate(args) if arg == "--env"]
    assert "GITHUB_EVENT_PATH=/tooling/event.json" in env
    assert "HANDOFF_TOOLING=/tooling/skill" in env
    assert "EVIDENCE_DIR=/work/pytest-evidence" in env
    assert "GIT_CONFIG_VALUE_0=/work/repo" in env and "GIT_CONFIG_VALUE_1=/tooling/skill" in env
    assert not any("TOKEN=" in value or "SSH_AUTH_SOCK=" in value for value in env)


@pytest.mark.parametrize("full,field", [(True, False), (False, True)])
def test_receipt_cannot_downgrade_or_enable_context_from_candidate(tmp_path, full, field):
    original = {"schema_version": 1, "identity": identity(), "shards": []}
    if field:
        original["pytest_context"] = {"path": context.CONTEXT_PATH, "sha256": "a" * 64}
    expected = {"plan": plan(), "base": BASE, "issue": 6, "base_ref": "develop"} if full else None
    with pytest.raises(ValueError, match="invalid runner receipt"):
        reconcile_runner_shards(tmp_path, tmp_path, original, expected_identity=identity(),
                                expected_shards={}, expected_pytest_context=expected)

def fixture_graph(tmp_path, name, *, single=False):
    source = tmp_path / (name + "-source")
    source.mkdir()
    command(source, "init", "-q", "--template=", "--object-format=sha1")
    (source / "source.txt").write_text("old synthetic bytes\n")
    base = commit(source, "initial")
    (source / "source.txt").write_text("current synthetic bytes\n")
    head = commit(source, "current")
    work = tmp_path / (name + "-work")
    work.mkdir()
    (work / "source.txt").write_text("current synthetic bytes\n")
    graph = context.project_git(source, tmp_path / (name + "-meta"), work, head,
                                [] if single else [base], single=single)
    return graph, base, head


def write_descriptor(directory, relative, data):
    path = directory / relative
    path.write_bytes(data)
    return {"path": relative, "sha256": hashlib.sha256(data).hexdigest()}


@pytest.fixture
def full_bundle(tmp_path):
    material, base, head = fixture_graph(tmp_path, "material")
    tooling, _, pin = fixture_graph(tmp_path, "tooling", single=True)
    actual = {**identity(), "subject_sha": head, "tooling_sha": pin}
    full = {**plan(), "historical_tree_commits": []}
    expected = {"plan": full, "base": base, "issue": 6, "base_ref": "develop"}
    out = tmp_path / "bundle"
    (out / "pytest-context").mkdir(parents=True)
    event = source_event()
    event["pull_request"]["head"]["sha"] = head
    event["pull_request"]["base"]["sha"] = base
    original = tmp_path / "event.json"
    original.write_text(json.dumps(event))
    context.normalize_event(original, out / context.EVENT_PATH, actual)
    event_bytes = (out / context.EVENT_PATH).read_bytes()
    child = b'<testsuite tests="1" failures="0" errors="0" skipped="0"><testcase classname="suite" name="test_exact"/></testsuite>'
    # Synthetic fixture only: no real runner or provider execution is asserted.
    log = b"synthetic parent log\n"
    manifest = {"schema_version": 1, "identity": actual, "base": base, "issue": 6,
                "base_ref": "develop", "plan": full,
                "material": material, "tooling": tooling,
                "event": {"path": context.EVENT_PATH, "sha256": hashlib.sha256(event_bytes).hexdigest()},
                "node_image": context.NODE_IMAGE, "node_version": context.NODE_VERSION,
                "python_image": context.PYTHON_IMAGE,
                "parent_junit": write_descriptor(out, "pytest-exact-head.xml", b"<synthetic/>"),
                "parent_log": write_descriptor(out, context.PYTEST_LOG_PATH, log),
                "child_reports": {"skill-regression-example.xml":
                                  write_descriptor(out, "pytest-context/skill-regression-example.xml", child)}}
    (out / "pytest-exact-head.log").write_bytes(log + b"collector summary\n")
    return out, actual, expected, manifest


@pytest.mark.parametrize("mutation", ["none", "wrong-base", "wrong-run", "wrong-plan", "wrong-event",
                                      "wrong-event-issue", "wrong-event-base-ref", "wrong-manifest-issue",
                                      "wrong-manifest-base-ref",
                                      "missing-child", "changed-child-case", "wrong-parent-log", "extra-blob-fact",
                                      "foreign-omission", "parent-cycle", "tree-edge"])
def test_context_reader_binds_exact_originals_and_installed_plan(full_bundle, mutation):
    out, actual, expected, manifest = full_bundle
    if mutation == "wrong-base":
        manifest["base"] = "e" * 40
    elif mutation == "wrong-run":
        manifest["identity"] = {**actual, "run_attempt": 1}
    elif mutation == "wrong-plan":
        manifest["plan"] = {**expected["plan"], "historical_tree_commits": ["f" * 40]}
    elif mutation in {"wrong-event", "wrong-event-issue", "wrong-event-base-ref"}:
        event = json.loads((out / context.EVENT_PATH).read_bytes())
        if mutation == "wrong-event":
            event["pull_request"]["head"]["sha"] = "e" * 40
        elif mutation == "wrong-event-issue":
            event["pull_request"]["title"] = "Issue #7"
        else:
            event["pull_request"]["base"]["ref"] = "main"
        manifest["event"] = write_descriptor(out, context.EVENT_PATH, json.dumps(event).encode())
    elif mutation == "wrong-manifest-issue":
        manifest["issue"] = 7
    elif mutation == "wrong-manifest-base-ref":
        manifest["base_ref"] = "main"
    elif mutation == "missing-child":
        manifest["child_reports"] = {}
    elif mutation == "changed-child-case":
        child = out / "pytest-context/skill-regression-example.xml"
        manifest["child_reports"][child.name] = write_descriptor(
            out, "pytest-context/" + child.name, child.read_bytes().replace(b"test_exact", b"test_other"))
    elif mutation == "wrong-parent-log":
        (out / "pytest-exact-head.log").write_text("different parent log")
    elif mutation == "extra-blob-fact":
        manifest["material"]["historical_omissions"][manifest["material"]["head"]] = "blob"
    elif mutation == "foreign-omission":
        manifest["material"]["historical_omissions"]["9" * 40] = "blob"
    elif mutation == "parent-cycle":
        manifest["material"]["commit_edges"][actual["subject_sha"]]["parents"].append(actual["subject_sha"])
    elif mutation == "tree-edge":
        tree = manifest["material"]["commit_edges"][actual["subject_sha"]]["tree"]
        manifest["material"]["tree_edges"][tree][0][1] = "forged.txt"
    receipt = {"pytest_context": write_descriptor(out, context.CONTEXT_PATH,
                                                 json.dumps(manifest, sort_keys=True).encode())}
    if mutation == "none":
        assert context.validate_context_manifest(out, receipt, actual, expected) == {
            context.CONTEXT_PATH, context.EVENT_PATH, context.PYTEST_LOG_PATH,
            "pytest-exact-head.xml", "pytest-context/skill-regression-example.xml"}
    else:
        with pytest.raises(ValueError):
            context.validate_context_manifest(out, receipt, actual, expected)

@pytest.mark.parametrize("mutation", ["promisor", "alternate", "graft", "shallow"])
def test_projection_refuses_untrusted_source_metadata_before_export(tmp_path, mutation):
    source = tmp_path / "source"
    source.mkdir()
    command(source, "init", "-q", "--template=", "--object-format=sha1")
    (source / "current.txt").write_text("synthetic material")
    head = commit(source, "source")
    if mutation == "promisor":
        command(source, "config", "--local", "remote.synthetic.promisor", "true")
    elif mutation == "alternate":
        path = source / ".git/objects/info/alternates"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(str(tmp_path / "not-authorized"))
    elif mutation == "graft":
        path = source / ".git/info/grafts"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("")
    else:
        (source / ".git/shallow").write_text(head + "\n")
    work = tmp_path / "work"
    work.mkdir()
    (work / "current.txt").write_text("synthetic material")
    destination = tmp_path / "projected"
    with pytest.raises(ValueError):
        context.project_git(source, destination, work, head, [])
    assert not destination.exists()


@pytest.mark.parametrize("mutation", ["none", "extra", "symlink", "hardlink", "missing"])
def test_export_child_uses_actual_bounded_ordinary_file_boundary(tmp_path, mutation):
    source = tmp_path / "child"
    source.mkdir()
    name = "skill-regression-example.xml"
    raw = b'<testsuite tests="1" failures="0" errors="0" skipped="0"><testcase classname="suite" name="test_exact"/></testsuite>'
    child = source / name
    if mutation != "missing":
        child.write_bytes(raw)
    if mutation == "extra":
        (source / "unexpected.xml").write_bytes(raw)
    elif mutation in {"symlink", "hardlink"}:
        other = tmp_path / "outside-synthetic.xml"
        child.rename(other)
        if mutation == "symlink":
            child.symlink_to(other)
        else:
            child.hardlink_to(other)
    dest = tmp_path / "result.xml"
    host = collector.containment()
    if mutation == "none":
        collector.export_children(host, source, {name: dest}, {name: ["suite::test_exact"]})
        assert dest.read_bytes() == raw
    else:
        with pytest.raises((ValueError, OSError)):
            collector.export_children(host, source, {name: dest}, {name: ["suite::test_exact"]})
        assert not dest.exists()

def test_full_pytest_recipe_uses_pinned_compatible_node_and_legacy_unchanged():
    legacy = collector.pytest_dockerfile(context.PYTHON_IMAGE, full=False)
    assert "node_runtime" not in legacy
    full = collector.pytest_dockerfile(context.PYTHON_IMAGE, full=True)
    assert full.startswith("FROM " + context.NODE_IMAGE + " AS node_runtime\n" + "FROM " + context.PYTHON_IMAGE)
    assert "COPY --from=node_runtime /usr/local/bin/node /usr/local/bin/node" in full
    assert 'test "$(node --version)" = v' + context.NODE_VERSION in full
    assert 'test "$(uname -m)" = x86_64' in full
    assert "pip install --require-hashes" in full
    assert "USER 65534:65534" in full
    with pytest.raises(ValueError):
        collector.pytest_dockerfile("docker.io/library/python@sha256:" + "0" * 64, full=True)

def test_tree_listing_bounds_logical_paths_even_for_reused_same_subtree(monkeypatch):
    monkeypatch.setattr(context, "MAX_PATHS", 3)
    trees = {"root": [("40000", "a", "child"), ("40000", "b", "child")],
             "child": [("100644", "x", "blob"), ("100644", "y", "blob")]}
    with pytest.raises(ValueError, match="path expansion"):
        context.bound_tree_listing(trees, "root")

@pytest.mark.parametrize("issue,base_ref", [(None, "develop"), (6, None), (0, "develop"), (6, "foreign")])
def test_full_context_requires_external_issue_and_base_ref(issue, base_ref):
    with pytest.raises(ValueError, match="independently bound issue or base reference"):
        context_from_authenticated_receipt(policy(), identity(), b"{}", base=BASE,
                                           issue=issue, base_ref=base_ref)


def test_actual_event_subject_from_live_source_not_exported_context():
    event = source_event()
    assert context.canonical_event_subject(event, repository="example/project", number=3,
                                            head=HEAD, base=BASE, base_ref="develop") == 6
    event["pull_request"]["title"] = "Issue #7"
    assert context.canonical_event_subject(event, repository="example/project", number=3,
                                            head=HEAD, base=BASE, base_ref="develop") == 7
    with pytest.raises(ValueError):
        context.canonical_event_subject(event, repository="example/project", number=3,
                                        head=HEAD, base=BASE, base_ref="main")
