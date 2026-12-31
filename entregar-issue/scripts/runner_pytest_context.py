"""Host-owned bounded Git projection for isolated full Pytest.

This is intentionally not a full historical checkout. Historical commit and
tree identity is retained; unrelated historical blob contents are never copied.
The material commit's complete tree and blob closure is independently checked.
"""
from __future__ import annotations

import hashlib
import json
import re
import subprocess
import zlib
from pathlib import Path

from prepare_actions_handoff import read_event

GIT = "/usr/bin/git"
NODE_IMAGE = "docker.io/library/node@sha256:6d0f2491e51b4048eed896495be5b492622e469ccfd8f232ca01304ad639c40c"
NODE_VERSION = "24.24.0"
CONTEXT_MODE = "full-context-v1"
MAX_CHILD_REPORTS = 16
SHA = re.compile(r"[0-9a-f]{40}\Z")
MAX_COMMITS = 4096
MAX_OBJECTS = 32768
MAX_PATHS = 32768
MAX_PATH_BYTES = 4096
MAX_LISTING_BYTES = 16 * 1024 * 1024
MAX_OBJECT = 32 * 1024 * 1024
MAX_EXPANDED = 512 * 1024 * 1024
MAX_EVENT = 1024 * 1024


def git_env() -> dict:
    return {"PATH": "/usr/bin:/bin", "LC_ALL": "C", "HOME": "/nonexistent",
            "GIT_CONFIG_NOSYSTEM": "1", "GIT_CONFIG_GLOBAL": "/dev/null",
            "GIT_NO_REPLACE_OBJECTS": "1", "GIT_NO_LAZY_FETCH": "1",
            "GIT_OPTIONAL_LOCKS": "0", "GIT_TERMINAL_PROMPT": "0"}


def git(root: Path, *args, git_dir=None, check=True) -> subprocess.CompletedProcess:
    prefix = [GIT, "--no-replace-objects", "-C", str(root)]
    if git_dir is not None:
        prefix += ["--git-dir", str(git_dir), "--work-tree", str(root)]
    return subprocess.run([*prefix, *args], env=git_env(), check=check,
                          capture_output=True, timeout=45)


def exact_sha(value: str) -> str:
    if not isinstance(value, str) or not SHA.fullmatch(value):
        raise ValueError("invalid protected Git object identity")
    return value


def raw_object(root: Path, oid: str, kind: str) -> bytes:
    exact_sha(oid)
    observed = git(root, "cat-file", "-t", oid).stdout.decode("ascii").strip()
    size = int(git(root, "cat-file", "-s", oid).stdout)
    if observed != kind or not 0 <= size <= MAX_OBJECT:
        raise ValueError("protected Git object kind or size exceeds bound")
    data = git(root, "cat-file", kind, oid).stdout
    framed = kind.encode() + b" " + str(size).encode() + b"\0" + data
    if len(data) != size or hashlib.sha1(framed).hexdigest() != oid:
        raise ValueError("protected Git object bytes differ from exact identity")
    return framed


def commit_edges(framed: bytes) -> tuple[str, tuple[str, ...]]:
    data = framed.split(b"\0", 1)[1]
    header, separator, _ = data.partition(b"\n\n")
    if not separator:
        raise ValueError("malformed protected Git commit")
    headers = header.splitlines()
    trees = [line[5:].decode("ascii") for line in headers if line.startswith(b"tree ")]
    parents = [line[7:].decode("ascii") for line in headers if line.startswith(b"parent ")]
    if len(trees) != 1 or len(parents) > MAX_COMMITS or len(set(parents)) != len(parents):
        raise ValueError("invalid protected Git commit edges")
    return exact_sha(trees[0]), tuple(exact_sha(parent) for parent in parents)


def tree_edges(framed: bytes) -> list[tuple[str, str, str]]:
    body = framed.split(b"\0", 1)[1]
    entries = []
    seen = set()
    offset = 0
    while offset < len(body):
        if len(entries) >= MAX_PATHS:
            raise ValueError("protected Git tree entry count exceeds bound")
        end = body.find(b"\0", offset)
        if end < 0 or len(body) < end + 21:
            raise ValueError("malformed protected Git tree")
        mode, space, name = body[offset:end].partition(b" ")
        if not space:
            raise ValueError("malformed protected Git tree entry")
        filename = name.decode("utf-8")
        if (not filename or filename.lower() == ".git" or filename in {".", ".."}
                or "/" in filename or "\\" in filename or any(ord(c) < 32 or ord(c) == 127 for c in filename)
                or filename in seen):
            raise ValueError("unsafe or duplicate protected Git entry")
        if mode not in {b"40000", b"100644", b"100755", b"120000"}:
            raise ValueError("unsupported protected Git entry mode")
        seen.add(filename)
        entries.append((mode.decode("ascii"), filename, body[end + 1:end + 21].hex()))
        offset = end + 21
    return entries


class Projection:
    def __init__(self, source: Path, destination: Path):
        self.source = source
        self.destination = destination
        self.objects = {}
        self.expanded = 0
        self.missing = {}
        self.commit_trees = {}
        self.commit_parents = {}
        self.tree_children = {}
        self.tree_edge_count = 0
        self.expanded_trees = set()

    def include(self, oid: str, kind: str) -> bytes:
        prior = self.objects.get(oid)
        if prior is not None:
            if prior["kind"] != kind:
                raise ValueError("conflicting protected Git object kinds")
            return zlib.decompress((self.destination / "objects" / oid[:2] / oid[2:]).read_bytes())
        if len(self.objects) >= MAX_OBJECTS:
            raise ValueError("protected Git object count exceeds bound")
        framed = raw_object(self.source, oid, kind)
        if self.expanded + len(framed) > MAX_EXPANDED:
            raise ValueError("protected Git object projection exceeds byte bound")
        target = self.destination / "objects" / oid[:2] / oid[2:]
        target.parent.mkdir(exist_ok=True)
        with target.open("xb") as stream:
            stream.write(zlib.compress(framed))
        self.expanded += len(framed)
        self.objects[oid] = {"kind": kind, "bytes": len(framed),
                             "sha256": hashlib.sha256(framed).hexdigest()}
        self.missing.pop(oid, None)
        return framed

    def omit(self, oid: str, kind: str) -> None:
        if oid not in self.objects:
            if self.missing.setdefault(oid, kind) != kind or len(self.missing) > MAX_OBJECTS:
                raise ValueError("invalid or oversized planned historical omission")

    def walk_tree(self, oid: str, *, blobs: bool) -> None:
        pending = [oid]
        while pending:
            tree = pending.pop()
            key = (tree, blobs)
            if key in self.expanded_trees:
                continue
            self.expanded_trees.add(key)
            children = self.tree_children.get(tree)
            if children is None:
                children = tree_edges(self.include(tree, "tree"))
                self.tree_edge_count += len(children)
                if self.tree_edge_count > MAX_OBJECTS * 4:
                    raise ValueError("protected Git total tree entries exceed bound")
                self.tree_children[tree] = children
            for mode, _, child in children:
                if mode == "40000":
                    pending.append(child)
                elif blobs:
                    self.include(child, "blob")
                else:
                    self.omit(child, "blob")
            if len(pending) > MAX_OBJECTS:
                raise ValueError("protected Git tree traversal exceeds bound")

    def traverse_commits(self, head: str, *, single: bool) -> None:
        todo = [head]
        while todo:
            oid = todo.pop()
            if oid in self.commit_trees:
                continue
            if len(self.commit_trees) >= MAX_COMMITS:
                raise ValueError("protected Git commit ancestry exceeds bound")
            tree, parents = commit_edges(self.include(oid, "commit"))
            self.commit_trees[oid] = tree
            self.commit_parents[oid] = parents
            self.omit(tree, "tree")
            if not single:
                todo.extend(parents)
                if len(todo) > MAX_COMMITS * 2:
                    raise ValueError("protected Git parent traversal exceeds bound")

    def verify_omissions(self) -> None:
        if not self.missing:
            return
        order = sorted(self.missing)
        data = ("\n".join(order) + "\n").encode("ascii")
        result = subprocess.run([GIT, "--no-replace-objects", "-C", str(self.source), "cat-file",
                                 "--batch-check=%(objectname) %(objecttype) %(objectsize)"], input=data,
                                env=git_env(), check=True, capture_output=True, timeout=90)
        rows = result.stdout.decode("ascii").splitlines()
        if len(rows) != len(order):
            raise ValueError("historical omission inventory is incomplete")
        for oid, row in zip(order, rows, strict=True):
            fields = row.split()
            if len(fields) != 3 or fields[:2] != [oid, self.missing[oid]] or not fields[2].isdigit():
                raise ValueError("historical omission is not a verified source object reference")

    def verify_storage(self) -> None:
        directory = self.destination / "objects"
        observed = {p.parent.name + p.name for p in directory.glob("*/*") if p.is_file()}
        if observed != set(self.objects) or observed & set(self.missing):
            raise ValueError("unexpected projected Git object inventory")
        for oid, facts in self.objects.items():
            path = directory / oid[:2] / oid[2:]
            if path.is_symlink() or not path.is_file():
                raise ValueError("projected Git object is not regular")
            framed = zlib.decompress(path.read_bytes())
            if (len(framed) != facts["bytes"] or hashlib.sha1(framed).hexdigest() != oid
                    or hashlib.sha256(framed).hexdigest() != facts["sha256"]):
                raise ValueError("projected Git object readback changed")


def initialize_projection(destination: Path, head: str, *, shallow: bool) -> None:
    destination.mkdir()
    (destination / "objects").mkdir()
    (destination / "refs").mkdir()
    (destination / "HEAD").write_text(exact_sha(head) + "\n", encoding="ascii")
    (destination / "config").write_text(
        "[core]\n\trepositoryformatversion = 0\n\tbare = false\n", encoding="ascii")
    if shallow:
        (destination / "shallow").write_text(head + "\n", encoding="ascii")


def bound_tree_listing(tree_map: dict, root: str) -> None:
    """Bound logical paths as well as unique Git objects, including repeated subtrees."""
    pending = [(root, b"")]
    count, size = 0, 0
    while pending:
        tree, prefix = pending.pop()
        for mode, name, child in tree_map[tree]:
            path = prefix + name.encode("utf-8")
            count += 1
            size += len(path) + 64
            if count > MAX_PATHS or len(path) > MAX_PATH_BYTES or size > MAX_LISTING_BYTES:
                raise ValueError("protected Git tree path expansion exceeds bound")
            if mode == "40000":
                pending.append((child, path + b"/"))


def compare_queries(projection: Projection, worktree: Path, head: str, roots: list[str]) -> None:
    for root in roots:
        bound_tree_listing(projection.tree_children, projection.commit_trees[root])
        args = ("ls-tree", "-rz", "--full-tree", root)
        original = git(projection.source, *args).stdout
        copied = git(worktree, *args, git_dir=projection.destination).stdout
        if original != copied:
            raise ValueError("historical Git tree projection differs from trusted source")
        if root != head:
            args = ("merge-base", "--is-ancestor", root, head)
            if (git(projection.source, *args, check=False).returncode != 0
                    or git(worktree, *args, git_dir=projection.destination, check=False).returncode != 0):
                raise ValueError("protected ancestry does not match exact source")
    git(worktree, "read-tree", head, git_dir=projection.destination)
    if git(worktree, "rev-parse", "HEAD", git_dir=projection.destination).stdout.strip() != head.encode():
        raise ValueError("projected Git HEAD differs")
    if git(worktree, "diff", "--quiet", "HEAD", git_dir=projection.destination, check=False).returncode:
        raise ValueError("projected current Git tree differs from original material")


def require_local_object_source(source: Path, *, single: bool) -> None:
    actual = Path(git(source, "rev-parse", "--absolute-git-dir").stdout.decode("utf-8").strip())
    if (actual != source.resolve() / ".git" or actual.is_symlink() or not actual.is_dir()
            or any((actual / path).is_symlink() for path in ("objects", "objects/pack", "objects/info"))
            or any((actual / path).exists() or (actual / path).is_symlink()
                   for path in ("objects/info/alternates", "info/grafts"))
            or (not single and ((actual / "shallow").exists() or (actual / "shallow").is_symlink()))):
        raise ValueError("protected Git source is alternate, grafted or truncated")
    configured = git(source, "config", "--local", "--get-regexp",
                     r"^(extensions\.partialclone|remote\..*\.promisor)$", check=False)
    if configured.returncode != 1 or git(source, "for-each-ref", "--format=%(refname)", "refs/replace").stdout:
        raise ValueError("protected Git source has a promisor or replacement object")


def project_git(source: Path, destination: Path, worktree: Path, head: str,
                roots: list[str], *, single: bool = False) -> dict:
    """Copy exact permitted objects, never the original .git directory or a history pack."""
    exact_sha(head)
    roots = list(dict.fromkeys([head, *(exact_sha(root) for root in roots)]))
    if len(roots) > 64 or (single and roots != [head]):
        raise ValueError("invalid protected Git tree-root inventory")
    require_local_object_source(source, single=single)
    initialize_projection(destination, head, shallow=single)
    projection = Projection(source, destination)
    projection.traverse_commits(head, single=single)
    if not set(roots) <= projection.commit_trees.keys():
        raise ValueError("required historical Git root is not a reachable commit")
    for root in roots:
        projection.walk_tree(projection.commit_trees[root], blobs=root == head)
    projection.verify_storage()
    projection.verify_omissions()
    compare_queries(projection, worktree, head, roots)
    if single:
        if projection.missing:
            raise ValueError("pinned tooling current-tree closure incomplete")
        git(worktree, "fsck", "--strict", "--no-reflogs", "--no-dangling", git_dir=destination)
    facts = {"head": head, "tree_roots": roots, "single_commit": single,
            "objects": projection.objects, "historical_omissions": projection.missing,
            "commit_edges": {oid: {"tree": tree, "parents": list(projection.commit_parents[oid])}
                             for oid, tree in projection.commit_trees.items()},
            "tree_edges": {oid: [list(item) for item in entries]
                           for oid, entries in projection.tree_children.items()},
            "expanded_bytes": projection.expanded}
    verify_graph_facts(facts, head, roots, single=single)
    return facts


def normalize_event(event: Path, destination: Path, identity: dict) -> str:
    if event.is_symlink() or not event.is_file() or not 0 < event.stat().st_size <= MAX_EVENT:
        raise ValueError("invalid bounded Actions event")
    from acceptance_publication_provenance import strict_json

    value = strict_json(event.read_text(encoding="utf-8"), limit=MAX_EVENT)
    pr = value["pull_request"]
    base_ref = pr["base"]["ref"]
    repo, number, issue, head, base = read_event(event, base_ref)
    if (value["repository"].get("private") is not False or value["number"] != number
            or pr["base"]["repo"]["full_name"] != repo
            or (repo, number, head) != (identity["repository"], identity["pull_request_number"],
                                         identity["subject_sha"])):
        raise ValueError("protected full Pytest context requires authenticated public PR identity")
    clean = {"repository": {"full_name": repo}, "number": number,
             "pull_request": {"number": number, "title": f"Issue #{issue}", "body": "",
                              "head": {"sha": head, "repo": {"full_name": repo}},
                              "base": {"sha": base, "ref": base_ref, "repo": {"full_name": repo}}}}
    data = json.dumps(clean, sort_keys=True, separators=(",", ":")).encode()
    with destination.open("xb") as output:
        output.write(data)
    if read_event(destination, base_ref) != (repo, number, issue, head, base):
        raise ValueError("derived Actions event changes canonical identity")
    return hashlib.sha256(data).hexdigest()

def validate_plan(runtime: dict) -> None:
    plan = runtime["pytest_context"]
    if (not isinstance(plan, dict) or set(plan) != {"mode", "historical_tree_commits", "child_reports"}
            or plan["mode"] != CONTEXT_MODE or runtime["pytest_selectors"] != []
            or runtime["node_image"] != NODE_IMAGE or runtime["package_manager"] != "none"):
        raise ValueError("full Pytest context requires explicit whole suite and pinned compatible Node runtime")
    roots = plan["historical_tree_commits"]
    if (not isinstance(roots, list) or len(roots) > 62
            or any(not isinstance(value, str) or not SHA.fullmatch(value) for value in roots)
            or len(set(roots)) != len(roots)):
        raise ValueError("invalid protected historical Git roots")
    reports = plan["child_reports"]
    if not isinstance(reports, dict) or len(reports) > MAX_CHILD_REPORTS:
        raise ValueError("invalid protected child report inventory")
    for name, cases in reports.items():
        if (not isinstance(name, str) or not re.fullmatch(r"[A-Za-z0-9_-]+\.xml", name)
                or not isinstance(cases, list) or not 0 < len(cases) <= 1024
                or any(not isinstance(case, str) or not 0 < len(case) <= 512
                       or "::" not in case or any(ord(char) < 32 for char in case) for case in cases)
                or len(set(cases)) != len(cases)):
            raise ValueError("invalid protected child report identities")


def reserve_environment(environment: dict) -> None:
    prefixes = ("GIT_", "GITHUB_", "ACTIONS_", "RUNNER_", "LD_", "PYTHON",
                "SSH_", "DOCKER_", "AWS_", "AZURE_", "GOOGLE_", "NODE_", "NPM_")
    names = {"HANDOFF_TOOLING", "EVIDENCE_DIR", "HOME", "PATH", "TMPDIR", "TEMP", "TMP",
             "SHELL", "ENV", "BASH_ENV", "HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY", "NO_PROXY"}
    if any(name in names or name.startswith(prefixes)
           or any(token in name for token in ("TOKEN", "PASSWORD", "SECRET", "CREDENTIAL"))
           for name in environment):
        raise ValueError("protected full Pytest environment collides with trusted context")


def observed_child_cases(raw: bytes) -> list[str]:
    from xml.etree import ElementTree as ET

    root = ET.fromstring(raw)
    if root.tag not in {"testsuite", "testsuites"}:
        raise ValueError("invalid protected child JUnit root")
    suites = [root] if root.tag == "testsuite" else root.findall("testsuite")
    cases = [case for suite in suites for case in suite.findall("testcase")]
    if not suites or len(cases) != len(root.findall(".//testcase")):
        raise ValueError("invalid protected child JUnit suite inventory")
    for suite in suites:
        if (suite.get("tests") != str(len(suite.findall("testcase")))
                or suite.get("skipped") != "0"
                or suite.get("failures") != "0" or suite.get("errors") != "0"):
            raise ValueError("protected child JUnit suite counters differ")
    if root.tag == "testsuites" and any(root.get(key) not in {None, wanted}
            for key, wanted in (("tests", str(len(cases))), ("failures", "0"), ("errors", "0"), ("skipped", "0"))):
        raise ValueError("protected child JUnit aggregate counters differ")
    result = []
    for case in cases:
        if (not case.get("classname") or not case.get("name")
                or any(case.find(tag) is not None for tag in ("failure", "error", "skipped"))):
            raise ValueError("protected child JUnit contains nonpassing or unidentified case")
        result.append(case.get("classname") + "::" + case.get("name"))
    if not result or len(set(result)) != len(result):
        raise ValueError("protected child JUnit cases are missing or ambiguous")
    return sorted(result)


def expected_pytest_context(policy: dict, base: str, issue: int, base_ref: str) -> dict:
    if (type(issue) is not int or issue < 1 or not isinstance(base_ref, str)
            or base_ref not in {"develop", "main"}):
        raise ValueError("protected full Pytest context lacks independently bound issue or base reference")
    return {"plan": policy["runtime"]["pytest_context"], "base": exact_sha(base),
            "issue": issue, "base_ref": base_ref}


def canonical_event_subject(event: dict, *, repository: str, number: int,
                            head: str, base: str, base_ref: str) -> int:
    """Obtain the canonical issue from an independently authenticated actual PR event."""
    class EventView:
        def read_text(self, encoding="utf-8"):
            return json.dumps(event)

    repo, pr_number, issue, actual_head, actual_base = read_event(EventView(), base_ref)
    pr = event["pull_request"]
    if ((repo, pr_number, actual_head, actual_base) != (repository, number, head, base)
            or type(event.get("number")) is not int or event["number"] != number
            or type(pr.get("number")) is not int or pr["base"]["repo"]["full_name"] != repository):
        raise ValueError("protected actual PR event differs from independently expected identity")
    return issue


def full_pytest_selected(policy: dict) -> bool:
    return "pytest_context" in policy["runtime"]

CONTEXT_PATH = "pytest-context/manifest.json"
EVENT_PATH = "pytest-context/event.json"
PYTEST_LOG_PATH = "pytest-context/parent.log"
PYTHON_IMAGE = "docker.io/library/python@sha256:3c3ba8ad4c85eb63b7568f806434f14e33370056985da7fdf2673621cb1d7e93"


def verify_object_facts(objects: dict, missing: dict, *, single: bool) -> tuple[set[str], int]:
    if (not isinstance(objects, dict) or not 0 < len(objects) <= MAX_OBJECTS
            or not isinstance(missing, dict) or len(missing) > MAX_OBJECTS
            or set(objects) & set(missing) or (single and missing)):
        raise ValueError("protected Pytest Git projection inventory differs")
    total = 0
    for oid, facts in objects.items():
        exact_sha(oid)
        if (not isinstance(facts, dict) or set(facts) != {"kind", "bytes", "sha256"}
                or facts["kind"] not in {"commit", "tree", "blob"}
                or type(facts["bytes"]) is not int or not 0 < facts["bytes"] <= MAX_OBJECT + 64
                or not isinstance(facts["sha256"], str) or not re.fullmatch(r"[0-9a-f]{64}", facts["sha256"])):
            raise ValueError("invalid protected Pytest Git object facts")
        total += facts["bytes"]
    commits = {oid for oid, facts in objects.items() if facts["kind"] == "commit"}
    if any(not SHA.fullmatch(oid) or kind not in {"tree", "blob"} for oid, kind in missing.items()):
        raise ValueError("invalid protected Pytest historical omission")
    return commits, total


def verify_graph_facts(value: dict, head: str, roots: list[str], *, single: bool) -> None:
    keys = {"head", "tree_roots", "single_commit", "objects", "historical_omissions", "expanded_bytes",
            "commit_edges", "tree_edges"}
    if (not isinstance(value, dict) or set(value) != keys or value["head"] != head
            or value["tree_roots"] != list(dict.fromkeys([head, *roots]))
            or value["single_commit"] is not single):
        raise ValueError("protected Pytest Git projection identity differs")
    commits, total = verify_object_facts(value["objects"], value["historical_omissions"], single=single)
    if (not {head, *roots} <= commits or len(commits) > MAX_COMMITS
            or (single and commits != {head}) or total != value["expanded_bytes"] or total > MAX_EXPANDED):
        raise ValueError("invalid protected Pytest Git object/omission inventory")
    commit_map = verify_commit_edges(value["commit_edges"], commits, head, single=single)
    verify_tree_projection(value, commit_map, head, roots)


def verify_commit_edges(commit_map: dict, commits: set[str], head: str, *, single: bool) -> dict:
    if not isinstance(commit_map, dict) or set(commit_map) != commits:
        raise ValueError("protected Git projection commit edges are incomplete")
    reached, todo = set(), [head]
    while todo:
        oid = todo.pop()
        if oid in reached:
            continue
        edge = commit_map.get(oid)
        if (not isinstance(edge, dict) or set(edge) != {"tree", "parents"}
                or not isinstance(edge["parents"], list) or len(edge["parents"]) > MAX_COMMITS
                or any(not isinstance(parent, str) or not SHA.fullmatch(parent) for parent in edge["parents"])
                or len(set(edge["parents"])) != len(edge["parents"])):
            raise ValueError("invalid projected Git commit parent edges")
        exact_sha(edge["tree"])
        reached.add(oid)
        if not single:
            todo.extend(edge["parents"])
    if reached != commits:
        raise ValueError("projected Git commit graph has foreign or omitted parents")
    if not single:
        verify_acyclic_commits(commit_map)
    return commit_map


def verify_acyclic_commits(commit_map: dict) -> None:
    """Exact complete parent graph must be acyclic, not merely reachable."""
    dependents = {oid: [] for oid in commit_map}
    counts = {}
    for oid, edge in commit_map.items():
        counts[oid] = len(edge["parents"])
        for parent in edge["parents"]:
            dependents[parent].append(oid)
    ready = [oid for oid, count in counts.items() if count == 0]
    visited = 0
    while ready:
        parent = ready.pop()
        visited += 1
        for child in dependents[parent]:
            counts[child] -= 1
            if counts[child] == 0:
                ready.append(child)
    if visited != len(commit_map):
        raise ValueError("projected Git commit graph is cyclic")


def verify_tree_object(oid: str, entries: list, facts: dict) -> None:
    encoded = bytearray()
    for entry in entries:
        if (not isinstance(entry, list) or len(entry) != 3 or any(not isinstance(x, str) for x in entry)
                or entry[0] not in {"40000", "100644", "100755", "120000"}):
            raise ValueError("invalid projected Git tree edge")
        mode, name, child = entry
        encoded.extend(mode.encode("ascii") + b" " + name.encode("utf-8") + b"\0" + bytes.fromhex(exact_sha(child)))
    framed = b"tree " + str(len(encoded)).encode() + b"\0" + encoded
    if (hashlib.sha1(framed).hexdigest() != oid or hashlib.sha256(framed).hexdigest() != facts.get("sha256")
            or len(framed) != facts.get("bytes") or tree_edges(framed) != [tuple(entry) for entry in entries]):
        raise ValueError("projected Git tree edges do not reconstruct exact tree")


def verify_tree_projection(value: dict, commit_map: dict, head: str, roots: list[str]) -> None:
    tree_map = value["tree_edges"]
    if not isinstance(tree_map, dict) or len(tree_map) > MAX_OBJECTS:
        raise ValueError("protected Git projection tree edges are incomplete")
    included = {oid: "commit" for oid in commit_map}
    omitted = {edge["tree"]: "tree" for edge in commit_map.values()}
    pending = [(commit_map[oid]["tree"], oid == head) for oid in dict.fromkeys([head, *roots])]
    visited = set()
    entry_count = 0
    while pending:
        oid, blobs = pending.pop()
        if (oid, blobs) in visited:
            continue
        visited.add((oid, blobs))
        included[oid] = "tree"
        entries = tree_map.get(oid)
        if not isinstance(entries, list):
            raise ValueError("missing projected Git tree edges")
        entry_count += len(entries)
        if entry_count > MAX_OBJECTS * 4:
            raise ValueError("projected Git tree-edge inventory exceeds bound")
        verify_tree_object(oid, entries, value["objects"].get(oid, {}))
        for mode, _, child in entries:
            if mode == "40000":
                pending.append((child, blobs))
            elif blobs:
                included[child] = "blob"
            else:
                omitted[child] = "blob"
    for root in dict.fromkeys([head, *roots]):
        bound_tree_listing(tree_map, commit_map[root]["tree"])
    if (set(tree_map) != {oid for oid, _ in visited}
            or included != {oid: facts["kind"] for oid, facts in value["objects"].items()}
            or {oid: kind for oid, kind in omitted.items() if oid not in included} != value["historical_omissions"]):
        raise ValueError("protected Git projection has an unexpected object or omission")


def validate_normalized_event(event_raw: bytes, identity: dict, expected: dict) -> None:
    from acceptance_publication_provenance import strict_json

    event = strict_json(event_raw.decode("utf-8"), limit=MAX_EVENT)
    pr = event["pull_request"]

    class EventView:
        def read_text(self, encoding="utf-8"):
            return event_raw.decode(encoding)

    repo, number, issue, head, base = read_event(EventView(), expected["base_ref"])
    normalized = {"repository": {"full_name": repo}, "number": number,
                  "pull_request": {"number": number, "title": f"Issue #{issue}", "body": "",
                                   "head": {"sha": head, "repo": {"full_name": repo}},
                                   "base": {"sha": base, "ref": pr["base"]["ref"], "repo": {"full_name": repo}}}}
    if (event != normalized or (repo, number, head, base) != (
            identity["repository"], identity["pull_request_number"], identity["subject_sha"], expected["base"])
            or issue != expected["issue"] or pr["base"]["ref"] != expected["base_ref"]):
        raise ValueError("protected normalized event identity differs")


def validate_context_manifest(directory: Path, receipt: dict, identity: dict, expected: dict) -> set[str]:
    """Recheck the same-run, host-exported context; it grants no new case identity."""
    from runner_grounding_execution import read_source
    from acceptance_publication_provenance import strict_json

    seen = set()
    descriptor = receipt.get("pytest_context")
    if not isinstance(descriptor, dict) or descriptor.get("path") != CONTEXT_PATH:
        raise ValueError("missing protected full Pytest context receipt")
    manifest = strict_json(read_source(directory, descriptor, seen).decode("utf-8"),
                           limit=16 * 1024 * 1024)
    keys = {"schema_version", "identity", "base", "issue", "base_ref", "plan", "material", "tooling", "event",
            "node_image", "node_version", "python_image", "parent_junit", "parent_log", "child_reports"}
    if (set(manifest) != keys or type(manifest["schema_version"]) is not int or manifest["schema_version"] != 1
            or manifest["identity"] != identity or manifest["base"] != expected["base"]
            or type(manifest["issue"]) is not int or manifest["issue"] != expected["issue"]
            or manifest["base_ref"] != expected["base_ref"] or manifest["plan"] != expected["plan"] or manifest["node_image"] != NODE_IMAGE
            or manifest["node_version"] != NODE_VERSION or manifest["python_image"] != PYTHON_IMAGE):
        raise ValueError("protected Pytest context differs from authenticated plan or run")
    verify_graph_facts(manifest["material"], identity["subject_sha"],
                       [expected["base"], *expected["plan"]["historical_tree_commits"]], single=False)
    verify_graph_facts(manifest["tooling"], identity["tooling_sha"], [], single=True)
    names = {"event": EVENT_PATH, "parent_junit": "pytest-exact-head.xml", "parent_log": PYTEST_LOG_PATH}
    if any(not isinstance(manifest[key], dict) or manifest[key].get("path") != path
           for key, path in names.items()):
        raise ValueError("protected Pytest context names unexpected original evidence")
    event_raw = read_source(directory, manifest["event"], seen)
    validate_normalized_event(event_raw, identity, expected)
    read_source(directory, manifest["parent_junit"], seen)
    log = read_source(directory, manifest["parent_log"], seen)
    outer = directory / "pytest-exact-head.log"
    if (outer.is_symlink() or not outer.is_file() or outer.stat().st_size > 16 * 1024 * 1024
            or not outer.read_bytes().startswith(log)):
        raise ValueError("protected original Pytest log differs from exact collected output")
    child = manifest["child_reports"]
    names = expected["plan"]["child_reports"]
    if not isinstance(child, dict) or set(child) != set(names):
        raise ValueError("protected child evidence inventory differs")
    for name, wanted in names.items():
        if not isinstance(child[name], dict) or child[name].get("path") != "pytest-context/" + name:
            raise ValueError("protected child evidence path differs")
        if observed_child_cases(read_source(directory, child[name], seen)) != sorted(wanted):
            raise ValueError("protected child's original case inventory differs")
    return seen
