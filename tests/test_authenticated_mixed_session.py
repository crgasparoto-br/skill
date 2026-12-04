"""Check the read-only bridge with synthetic GitHub responses and real parsers."""
import base64
import hashlib
import importlib
import io
import json
import sys
from pathlib import Path
from zipfile import ZipFile

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
sys.path.insert(0, str(ROOT / "entregar-issue" / "scripts"))
indexing = importlib.import_module("build_test_candidate_index")
provenance = importlib.import_module("runner_grounding_provenance")
review = importlib.import_module("session_review_github")
COLLECTOR_COMMAND = provenance.COLLECTOR_COMMAND
POLICY_PATH = provenance.POLICY_PATH
PRODUCER_COMMAND = provenance.PRODUCER_COMMAND
REUSABLE_WORKFLOW = provenance.REUSABLE_WORKFLOW


def digest(value):
    return hashlib.sha256(value).hexdigest()

@pytest.fixture
def fixture(tmp_path):
    repo, base, head, pin = "example/consumer", "b"*40, "c"*40, "a"*40
    caller = ".github/workflows/handoff.yml"
    name = "collect / Require native GitHub audit evidence (exact SHA)"
    shared = f"example/tooling/{REUSABLE_WORKFLOW}@{pin}"
    workflow = json.dumps({"jobs":{"collect":{"uses":shared,"with":{
        "tooling-repository":"example/tooling","test-command":COLLECTOR_COMMAND,
        "evidence-command":PRODUCER_COMMAND}}}}).encode()
    shard = {"runner":"vitest","version":"2.1.9","workspace":"/work/repo"}
    policy = {"schema_version":1,"tooling_repository":"example/tooling","tooling_sha":pin,
        "caller_path":caller,"caller_sha256":digest(workflow),"collector_contract":"isolated-native-runner-v1",
        "shards":{"one":shard},"runtime":{"node_image":"example/node@sha256:"+"d"*64,
          "package_manager":"npm","package_manager_version":"10.0.0","environment":{},
          "pytest_selectors":[],"invocations":{"one":{"selectors":["tests"],"partition":[1,1]}}}}
    result = {"repository":repo,"pull_request_number":1,"subject_sha":head,
              "run_id":17,"run_attempt":2,"tooling_sha":pin}
    out=tmp_path/"bundle"
    out.mkdir()
    responses={}
    path="tests/real.test.ts"
    def write(name,raw):
        (out/name).write_bytes(raw)
        return {"path":name,"sha256":digest(raw)}
    junit = (
        b'<testsuites name="vitest tests" tests="3" errors="0" failures="0">'
        b'<testsuite name="tests/real.test.ts" tests="3" errors="0" failures="0" skipped="0">'
        b'<testcase classname="tests/real.test.ts" name="repeat"/>'
        b'<testcase classname="tests/real.test.ts" name="repeat"/>'
        b'<testcase classname="tests/real.test.ts" name="unique"/>'
        b'</testsuite></testsuites>'
    )
    companion=json.dumps({"success":True,"numTotalTests":3,"numPassedTests":3,"numFailedTests":0,
        "testResults":[{"name":"/work/repo/"+path,"status":"passed","assertionResults":[
             {"ancestorTitles":[],"title":x,"status":"passed"} for x in ("repeat","repeat","unique")]}]}).encode()
    raw_receipt=json.dumps({"schema_version":1,"identity":result,"shards":[{
        "shard":"one",**shard,"exit_code":0,"junit":write("one.xml",junit),
        "companion":write("one.json",companion),"log":write("one.log",b"passed\n")}]}).encode()
    write("runner-execution-receipt.json",raw_receipt)
    write("pytest-exact-head.xml", indexing.NO_PYTEST)
    def expected_source(sha,p):
        assert (sha,p)==(head,path)
    expected=indexing.collect_with_runner_execution(out/"pytest-exact-head.xml",head,root=tmp_path,
        authenticated_runner_context=provenance.context_from_authenticated_receipt(policy,result,raw_receipt),
        verify_source=expected_source)
    write("test-candidate-index.json",json.dumps(expected).encode())
    blob_rows=[]
    for file,data in ((POLICY_PATH,json.dumps(policy).encode()),(caller,workflow),(path,b"// fixture")):
        blob=hashlib.sha1(b"blob "+str(len(data)).encode()+b"\0"+data).hexdigest()
        responses[f"/repos/{repo}/git/blobs/{blob}"]={"sha":blob,"size":len(data),
            "encoding":"base64","content":base64.b64encode(data).decode()}
        blob_rows.append({"sha":blob,"size":len(data),"path":file,"mode":"100644","type":"blob"})
    for branch in (base,head):
        t="e"*40 if branch==base else "f"*40
        responses[f"/repos/{repo}/git/commits/{branch}"]={"sha":branch,"tree":{"sha":t}}
        responses[f"/repos/{repo}/git/trees/{t}?recursive=1"]={"sha":t,"truncated":False,"tree":[
            *[{"path":d,"type":"tree","mode":"040000"} for d in (".github",".github/workflows","tests")],
            *[dict(r) for r in blob_rows]]}
    responses[f"/repos/{repo}/actions/runs/17"]={"id":17,"run_attempt":2,"head_sha":head,
        "event":"pull_request","status":"completed","conclusion":"success","path":caller,
        "repository":{"full_name":repo},"pull_requests":[{"number":1,"base":{"sha":base},"head":{"sha":head}}],
        "referenced_workflows":[{"path":shared,"sha":pin}]}
    jobs=f"/repos/{repo}/actions/runs/17/attempts/2/jobs?per_page=100"
    responses[jobs]={"total_count":1,"jobs":[{"id":23,"name":name,"run_id":17,"run_attempt":2,
        "head_sha":head,"status":"completed","conclusion":"success"}]}
    buffer=io.BytesIO()
    with ZipFile(buffer,"w") as z:
        for item in out.iterdir():z.writestr(item.name,item.read_bytes())
    raw=buffer.getvalue()
    artifact={"id":19,"expired":False,"workflow_run":{"id":17,"head_sha":head},
        "digest":"sha256:"+digest(raw),"size_in_bytes":len(raw)}
    identity={"repository":repo,"base_sha":base,"head_sha":head,"base_ref":"develop","pull_request":1}
    chosen={"name":name,"details_url":f"https://github.com/{repo}/actions/runs/17/job/23"}
    return out,identity,chosen,artifact,raw,responses,jobs

def check(fixture,mode="native-github-audit"):
    out,identity,chosen,artifact,raw,responses,_=fixture
    return review.reconstruct_session_index(out,identity,chosen,artifact,raw,mode=mode,
        api=responses.__getitem__,root=out.parent)

def test_authentic_combined_session_uses_only_discriminating_original_cases(fixture):
    index, passed=check(fixture)
    assert index["schema_version"]==2
    assert index["counts"]["passed"]==3 and len(passed)==1

def test_no_installed_policy_blocks_even_when_zip_is_intact(fixture):
    rows=next(v["tree"] for k,v in fixture[5].items() if k.endswith("e"*40+"?recursive=1"))
    rows[:]=[r for r in rows if r["path"]!=POLICY_PATH]
    with pytest.raises(ValueError,match="installed protected runner plan"):
        check(fixture)

def test_changed_extracted_xml_blocks_before_reconstruction(fixture):
    (fixture[0]/"one.xml").write_bytes(b"changed")
    with pytest.raises(ValueError,match="extraction differs"):
        check(fixture)

def test_stale_job_attempt_is_not_accepted(fixture):
    fixture[5][fixture[6]]["jobs"][0]["run_attempt"]=1
    with pytest.raises(ValueError,match="current attempt"):
        check(fixture)

def test_mixed_bundle_does_not_enable_legacy_transport(fixture):
    with pytest.raises(ValueError,match="authenticated original-runner"):
        check(fixture,"certified-handoff")
