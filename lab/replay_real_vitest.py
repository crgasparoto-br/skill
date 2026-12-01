"""Synthetic material; original real Vitest outputs; no GitHub or release authority."""
import copy
import hashlib
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

TOOLING_SHA = "a06f1a4cb391796c5d985955a2d76fd3fe9c35f0"
tooling, vitest, destination = map(lambda x: Path(x).resolve(), sys.argv[1:])
sys.path.insert(0, str(tooling / "entregar-issue/scripts"))
from bind_grounding_execution import PENDING_REASON, bind_grounding_execution
from build_test_candidate_index import NO_PYTEST, collect_with_runner_execution
from runner_grounding_execution import verify_runner_proof, load_runner_execution

def checked(cwd, *args):
    return subprocess.run(args, cwd=cwd, text=True, capture_output=True, check=True).stdout.strip()

assert checked(tooling, "git", "rev-parse", "HEAD") == TOOLING_SHA
assert checked(tooling, "git", "diff", "--name-only", "HEAD", "--", "entregar-issue/scripts") == ""
assert "vitest/2.1.9 " in checked(vitest.parent, "node", str(vitest), "--version")
destination.mkdir()
def descriptor(path):
    return {"path": path.name, "sha256": hashlib.sha256(path.read_bytes()).hexdigest()}

with tempfile.TemporaryDirectory() as temp:
    root = Path(temp)
    # Real reporter resolves this dependency here; it is not part of material Git.
    (root / "node_modules").symlink_to(vitest.parent.parent)
    checked(root, "git", "init", "-q")
    for key in ("one", "two"):
        (root / (key + ".test.ts")).write_text(
            'import {describe, it, expect} from "vitest";\n'
            f'describe("{key}", () => {{ it("same case", () => expect(2 + 2).toBe(4));'
            'it.skip("negative skipped", () => { throw Error("must not run"); }); });\n')
    checked(root, "git", "add", "--", "one.test.ts", "two.test.ts")
    checked(root, "git", "-c", "user.name=Synthetic fixture", "-c", "user.email=fixture@example.invalid",
            "commit", "-qm", "synthetic real reporter cases")
    head = checked(root, "git", "rev-parse", "HEAD")
    identity = {"repository": "example/consumer", "pull_request_number": 1,
                "subject_sha": head, "run_id": 17, "run_attempt": 1, "tooling_sha": TOOLING_SHA}
    shards, plan = [], {}
    for key in ("one", "two"):
        files = {ext: destination / f"{key}.{ext}" for ext in ("xml", "json", "log")}
        argv = ["node", str(vitest), "run", key + ".test.ts", "--pool=threads", "--maxWorkers=1",
                "--minWorkers=1", "--reporter=default", "--reporter=junit", "--reporter=json",
                "--outputFile.junit=" + str(files["xml"]), "--outputFile.json=" + str(files["json"])]
        with files["log"].open("wb") as output:
            result = subprocess.run(argv, cwd=root, env={"PATH": os.environ["PATH"], "CI": "true", "TZ": "UTC"},
                                    stdout=output, stderr=subprocess.STDOUT, check=False)
        assert result.returncode == 0, files["log"].read_text()
        plan[key] = {"runner":"vitest", "version":"2.1.9", "workspace":str(root)}
        shards.append({"shard":key, **plan[key], "exit_code":result.returncode,
                       "junit":descriptor(files["xml"]), "companion":descriptor(files["json"]),
                       "log":descriptor(files["log"])})
    receipt = destination / "runner-execution-receipt.json"
    receipt.write_text(json.dumps({"schema_version":1,"identity":identity,"shards":shards}, sort_keys=True))
    context = {"identity":identity,"shards":plan,"receipt_sha256":descriptor(receipt)["sha256"],"pytest_lane":"none"}
    junit = destination / "pytest-exact-head.xml"
    junit.write_bytes(NO_PYTEST)
    log = destination / "pytest-exact-head.log"
    log.write_text("No pytest lane in the synthetic test plan.\n")
    (destination / "test-execution-facts.json").write_text(json.dumps({
        "subject_sha":head,"verification":"passed",
        "execution":{"command":"synthetic runner parity with real Vitest 2.1.9","exit_code":0,
                     "log_sha256":descriptor(log)["sha256"]},
    }))
    index = collect_with_runner_execution(junit, head, root=root, authenticated_runner_context=context)
    passing = [row for row in index["tests"] if row["status"] == "passed"]
    skipped = [row for row in index["tests"] if row["status"] == "skipped"]
    assert len(passing) == len(skipped) == 2
    assert {row["path"] for row in passing} == {"one.test.ts","two.test.ts"}
    keys = {row["path"]: [{"case":row["path"]+"::"+row["id"],"test_case_id":row["id"]}] for row in passing}
    report = {"subject_sha":head,"test_decisions":[{"path":path,"operation":"modified","decision":"extend",
        "scenario":"distinct real Vitest reports","verification":{"status":"unknown","reason":PENDING_REASON}}
        for path in sorted(keys)]}
    for bad in ("absent-context","skipped","wrong-file"):
        bad_keys = copy.deepcopy(keys)
        if bad == "skipped":
            row = skipped[0]
            bad_keys[row["path"]] = [{"case":row["path"]+"::"+row["id"],"test_case_id":row["id"]}]
        if bad == "wrong-file":
            bad_keys["one.test.ts"] = bad_keys["two.test.ts"]
        try:
            bind_grounding_execution(root,destination,report,bad_keys,head,index,
                                     authenticated_runner_context=None if bad == "absent-context" else context)
        except ValueError:
            assert not (root / ".audit").exists()
        else:
            raise AssertionError("wrong binding accepted: " + bad)
    bound = bind_grounding_execution(root,destination,report,keys,head,index,authenticated_runner_context=context)
    assert all(row["verification"]["status"] == "passed" for row in bound["test_decisions"])
    assert report["test_decisions"][0]["verification"]["status"] == "unknown"
    (destination / "technical-synthetic-result.json").write_text(json.dumps(
        {"subject_sha":head,"tooling_sha":TOOLING_SHA,"source":"native-vitest-reports-in-synthetic-lab",
         "formal_authority":"NOT_ASSERTED","index":index,"bound":bound}, sort_keys=True))
