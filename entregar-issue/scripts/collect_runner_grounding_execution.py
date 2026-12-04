#!/usr/bin/env python3
"""Host-owned collector for original Node/Vitest evidence on GitHub Actions.

The caller and plan must already be installed in the protected consumer base.
No candidate process executes on the Actions host. Test containers receive
no Actions credentials, no Docker socket and no network; only bounded result
files and the host-captured process log cross back into the evidence bundle.
"""
from __future__ import annotations

import argparse
import hashlib
import importlib.util
import json
import os
import re
import shutil
import subprocess
import sys
import tarfile
import tempfile
from pathlib import Path

from build_test_candidate_index import NO_PYTEST
from prepare_actions_handoff import check_checkout, read_event
from runner_grounding_execution import canonical_source, reconcile_runner_shards
from runner_grounding_provenance import context_from_authenticated_receipt, protected_runner_policy

TOOLING = Path(__file__).resolve().parents[2]
REPORTER = Path(__file__).resolve().with_name("node_test_execution_reporter.mjs")
LOCKS = ("requirements.lock.txt", "entregar-issue/requirements-dev.lock.txt",
         "auditar-issue/requirements-dev.lock.txt")
MAX_SOURCE_TAR = 512 * 1024 * 1024


def containment():
    """Reuse the existing pinned host containment and bounded export primitives."""
    path = TOOLING / "scripts/run_main_evidence_tests.py"
    if path.resolve(strict=True) != path or not path.is_file():
        raise ValueError("trusted containment source unavailable")
    spec = importlib.util.spec_from_file_location("trusted_runner_containment", path)
    if spec is None or spec.loader is None:
        raise ValueError("trusted containment loader unavailable")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def action_target(root: Path, event: Path) -> tuple[dict, dict | None]:
    raw = json.loads(event.read_text(encoding="utf-8"))
    base_ref = raw["pull_request"]["base"]["ref"]
    repo, number, _, head, base = read_event(event, base_ref)
    check_checkout(root, head)
    policy = protected_runner_policy(root, base, head)
    if policy is None:
        return {"repository": repo, "pull_request_number": number, "subject_sha": head}, None
    if os.environ.get("GITHUB_ACTIONS") != "true" or os.environ.get("GITHUB_REPOSITORY") != repo:
        raise ValueError("native runner collection requires GitHub Actions identity")
    run = os.environ.get("GITHUB_RUN_ID", "")
    attempt = os.environ.get("GITHUB_RUN_ATTEMPT", "")
    if not re.fullmatch(r"[1-9][0-9]*", run) or not re.fullmatch(r"[1-9][0-9]*", attempt):
        raise ValueError("missing authenticated Actions run or attempt")
    pin = subprocess.check_output(["git", "-C", str(TOOLING), "rev-parse", "HEAD"],
                                  text=True, timeout=20).strip()
    if pin != policy["tooling_sha"]:
        raise ValueError("collector is not running at the protected tooling pin")
    return {"repository": repo, "pull_request_number": number, "subject_sha": head,
            "run_id": int(run), "run_attempt": int(attempt), "tooling_sha": pin}, policy


def material_context(root: Path, head: str, destination: Path, archive: Path) -> None:
    destination.mkdir()
    with archive.open("xb") as out:
        subprocess.run(["git", "--no-replace-objects", "-C", str(root), "archive",
                        "--format=tar", head], stdout=out, check=True, timeout=90)
    if not 0 < archive.stat().st_size <= MAX_SOURCE_TAR:
        raise ValueError("material Git archive exceeds collector bound")
    with tarfile.open(archive, "r:") as source:
        source.extractall(destination, filter="data")
    verify_material_archive(root, head, destination)


def verify_material_archive(root: Path, head: str, directory: Path) -> None:
    """git archive attributes must not omit or rewrite material files."""
    raw = subprocess.check_output(["git", "--no-replace-objects", "-C", str(root),
                                   "ls-tree", "-rz", "--full-tree", head], timeout=90)
    expected = set()
    for record in raw.rstrip(b"\0").split(b"\0"):
        metadata, name = record.split(b"\t", 1)
        mode, kind, oid = metadata.decode("ascii").split()
        path = canonical_source(name.decode("utf-8"))
        source = directory / path
        if kind != "blob" or mode not in {"100644", "100755", "120000"}:
            raise ValueError("material archive contains unsupported Git entry")
        if mode == "120000" and source.is_symlink():
            data = os.fsencode(source.readlink())
        elif mode != "120000" and source.is_file() and not source.is_symlink():
            data = source.read_bytes()
            if bool(source.stat().st_mode & 0o111) != (mode == "100755"):
                raise ValueError("material archive executable mode differs")
        else:
            raise ValueError("material archive omits or changes Git file type")
        actual = hashlib.sha1(b"blob " + str(len(data)).encode() + b"\0" + data).hexdigest()
        if actual != oid:
            raise ValueError("material archive bytes differ from exact Git tree")
        expected.add(path)
    observed = {path.relative_to(directory).as_posix() for path in directory.rglob("*")
                if path.is_file() or path.is_symlink()}
    if observed != expected:
        raise ValueError("material archive contains extra or missing files")


def node_dockerfile(runtime: dict) -> str:
    manager, version = runtime["package_manager"], runtime["package_manager_version"]
    # COPY --chown can leave the preexisting WORKDIR itself owned by root.
    # The dependency installer needs to create node_modules as the sandbox user.
    lines = [f"FROM {runtime['node_image']}", "USER 0", "WORKDIR /source",
             "RUN chown 65534:65534 /source"]
    if manager == "pnpm":
        lines.append(f"RUN npm install --global pnpm@{version} --ignore-scripts --no-audit --no-fund")
    lines += ["COPY --chown=65534:65534 source /source/", "USER 65534:65534", "ENV HOME=/tmp"]
    if manager == "npm":
        lines.append(f'RUN test "$(npm --version)" = "{version}" && npm ci --ignore-scripts --no-audit --no-fund')
    elif manager == "pnpm":
        lines.append(f'RUN test "$(pnpm --version)" = "{version}" && pnpm install --frozen-lockfile --ignore-scripts --ignore-pnpmfile')
    return "\n".join(lines) + "\n"


def build_image(host, directory: Path, context: Path, dockerfile: str, key: str) -> str:
    recipe, iid = directory / (key + ".Dockerfile"), directory / (key + ".iid")
    recipe.write_text(dockerfile, encoding="utf-8")
    subprocess.run([host.DOCKER, "build", "--platform", "linux/amd64", "--pull",
                    "--no-cache", "--iidfile", str(iid), "--file", str(recipe), str(context)],
                   stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=True, timeout=600)
    image = iid.read_text(encoding="ascii").strip()
    if not re.fullmatch(r"sha256:[0-9a-f]{64}", image):
        raise ValueError("isolated prepared runtime image identity invalid")
    return image


def node_argv(shard: dict, invocation: dict) -> list[str]:
    selectors = invocation["selectors"]
    if shard["runner"] == "node:test":
        return ["node", "--test", "--test-reporter=junit",
                "--test-reporter=file:///tooling/node_test_execution_reporter.mjs",
                "--test-reporter=spec", "--test-reporter-destination=/result/junit.xml",
                "--test-reporter-destination=/result/companion.jsonl",
                "--test-reporter-destination=stdout", *selectors]
    command = ["node", "node_modules/vitest/vitest.mjs", "run", "--reporter=default",
               "--reporter=junit", "--reporter=json", "--outputFile.junit=/result/junit.xml",
               "--outputFile.json=/result/companion.json", "--maxWorkers=1", "--minWorkers=1"]
    if invocation["partition"] is not None:
        index, total = invocation["partition"]
        command.append(f"--shard={index}/{total}")
    return [*command, *selectors]


BOOT = """
set -eu
mkdir -p /work/repo /work/home
cp -R /source/. /work/repo/
cd /work/repo
case "$1" in
  node:test) test "$(node --version)" = "v$2" ;;
  vitest) test "$(node -p "require('./node_modules/vitest/package.json').version")" = "$2" ;;
  pytest) ;;
  *) exit 2 ;;
esac
shift 2
exec "$@"
"""


def container_args(host, image: str, result: Path, runner: str, version: str,
                   argv: list[str], environment: dict) -> list[str]:
    args = [host.DOCKER, "create", "--pull", "never", "--platform", "linux/amd64",
            "--network", "none", "--read-only", "--user", "65534:65534",
            "--cap-drop", "ALL", "--security-opt", "no-new-privileges", "--init",
            "--pids-limit", "256", "--memory", "5g", "--cpus", "2",
            "--ulimit", f"fsize={host.MAX_CONTAINER_FILE_BYTES}:{host.MAX_CONTAINER_FILE_BYTES}",
            "--tmpfs", "/work:rw,exec,nosuid,nodev,size=3g,mode=1777",
            "--tmpfs", "/tmp:rw,noexec,nosuid,nodev,size=256m,mode=1777",
            "--env", "HOME=/work/home",
            "--mount", f"type=bind,src={result.resolve()},dst=/result",
            "--mount", f"type=bind,src={REPORTER},dst=/tooling/node_test_execution_reporter.mjs,readonly"]
    for name, value in sorted(environment.items()):
        args.extend(["--env", name + "=" + value])
    return [*args, "--entrypoint", "/bin/sh", image, "-c", BOOT, "solverit-run",
            runner, version, *argv]


def isolated_invocation(host, image: str, directory: Path, runner: str, version: str,
                        argv: list[str], environment: dict, outputs: dict[str, Path], log: Path) -> None:
    with tempfile.TemporaryDirectory(prefix="solverit-runner-result-", dir=directory) as temporary:
        result = Path(temporary)
        with host.result_mount(result):
            container = subprocess.check_output(
                container_args(host, image, result, runner, version, argv, environment),
                text=True, stderr=subprocess.DEVNULL, timeout=30).strip()
            if not re.fullmatch(r"[0-9a-f]{64}", container):
                raise ValueError("isolated runner container identity invalid")
            try:
                code = host.capture(container, log)
                state = json.loads(host.docker("inspect", "--format", "{{json .State}}", container))
                if (code != 0 or state.get("Status") != "exited" or state.get("OOMKilled") is not False
                        or type(state.get("ExitCode")) is not int or state["ExitCode"] != 0):
                    raise ValueError("isolated runner did not exit successfully")
            finally:
                host.docker("rm", "-f", container)
            for name, output in outputs.items():
                host.export_xml(result / name, output)


def descriptor(out: Path, file: Path) -> dict:
    return {"path": file.relative_to(out).as_posix(),
            "sha256": hashlib.sha256(file.read_bytes()).hexdigest()}


def collect_shards(host, policy: dict, image: str, temp: Path, out: Path) -> list[dict]:
    reports = out / "runner-originals"
    reports.mkdir()
    runtime = policy["runtime"]
    shards = []
    for key, expected in sorted(policy["shards"].items()):
        runner = expected["runner"]
        companion_name = "companion.jsonl" if runner == "node:test" else "companion.json"
        junit = reports / f"{key}.xml"
        companion = reports / f"{key}.{companion_name}"
        log = reports / f"{key}.log"
        isolated_invocation(host, image, temp, runner, expected["version"],
                            node_argv(expected, runtime["invocations"][key]), runtime["environment"],
                            {"junit.xml": junit, companion_name: companion}, log)
        shards.append({"shard": key, **expected, "exit_code": 0,
                       "junit": descriptor(out, junit), "companion": descriptor(out, companion),
                       "log": descriptor(out, log)})
    return shards


def collect_pytest(host, policy: dict, temp: Path, source: Path, out: Path) -> None:
    selectors = policy["runtime"]["pytest_selectors"]
    junit = out / "pytest-exact-head.xml"
    if not selectors:
        with junit.open("xb") as stream:
            stream.write(NO_PYTEST)
        print("No pytest lane in protected runner plan; original native reports retained.", flush=True)
        return
    context = temp / "python-context"
    context.mkdir()
    shutil.copytree(source, context / "source", symlinks=True)
    for relative in LOCKS:
        target = context / "locks" / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(TOOLING / relative, target)
    recipe = (f"FROM {host.IMAGE}\nUSER 0\nCOPY locks /locks/\n"
              "RUN python -m pip install --require-hashes "
              + " ".join("-r /locks/" + relative for relative in LOCKS)
              + "\nCOPY --chown=65534:65534 source /source/\nUSER 65534:65534\n")
    image = build_image(host, temp, context, recipe, "pytest")
    log = temp / "pytest.log"
    try:
        isolated_invocation(host, image, temp, "pytest", "",
                            ["python", "-m", "pytest", "-vv", "--color=no",
                             "--junitxml=/result/junit.xml", *selectors],
                            policy["runtime"]["environment"], {"junit.xml": junit}, log)
        sys.stdout.buffer.write(log.read_bytes())
        sys.stdout.buffer.flush()
    finally:
        host.docker("image", "rm", image)


def collect(root: Path, out: Path, event: Path) -> None:
    identity, policy = action_target(root, event)
    if policy is None:
        raise ValueError("protected original-runner collection policy is not installed")
    if out.is_symlink() or not out.is_dir():
        raise ValueError("unsafe Actions evidence directory")
    host = containment()
    with tempfile.TemporaryDirectory(prefix="solverit-native-runner-") as temporary:
        temp = Path(temporary)
        context = temp / "node-context"
        context.mkdir()
        source = context / "source"
        material_context(root, identity["subject_sha"], source, temp / "material.tar")
        image = build_image(host, temp, context, node_dockerfile(policy["runtime"]), "native")
        try:
            collect_pytest(host, policy, temp, source, out)
            shards = collect_shards(host, policy, image, temp, out)
        finally:
            host.docker("image", "rm", image)
    receipt = {"schema_version": 1, "identity": identity, "shards": shards}
    reconcile_runner_shards(root, out, receipt, expected_identity=identity, expected_shards=policy["shards"])
    with (out / "runner-execution-receipt.json").open("x", encoding="utf-8") as stream:
        json.dump(receipt, stream, sort_keys=True)
    print(f"Captured {len(shards)} original runner shards at exact material SHA.", flush=True)


def actions_runner_context(root: Path, out: Path, event: Path, head: str) -> dict | None:
    """Consume host-created receipt only in an explicitly protected caller."""
    receipt = out / "runner-execution-receipt.json"
    if not receipt.exists() and not receipt.is_symlink():
        return None
    identity, policy = action_target(root, event)
    if policy is None or identity["subject_sha"] != head:
        raise ValueError("runner receipt has no matching protected Actions plan")
    if receipt.is_symlink() or not receipt.is_file() or not 0 < receipt.stat().st_size <= 16 * 1024 * 1024:
        raise ValueError("unsafe host runner receipt")
    return context_from_authenticated_receipt(policy, identity, receipt.read_bytes())


def main() -> int:
    parser = argparse.ArgumentParser()
    for name in ("root", "out", "event"):
        parser.add_argument("--" + name, type=Path, required=True)
    args = parser.parse_args()
    try:
        collect(args.root.resolve(), args.out.resolve(), args.event)
    except (ValueError, OSError, KeyError, subprocess.SubprocessError, tarfile.TarError) as exc:
        print(f"BLOCK: original runner collection failed: {exc}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
