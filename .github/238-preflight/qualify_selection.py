"""Run exact collector selection on a clean, disposable, trusted Skill checkout.

Use the pinned collector environment. Do not use a PR checkout or execute a
candidate-controlled script with credentials. This tests selection, not promotion.
"""
import ast, hashlib, json, os, re, shlex, subprocess, sys, tempfile
from pathlib import Path
import xml.etree.ElementTree as ET
from importlib.metadata import version

ROOT = Path(__file__).absolute().parent
PIN = "8a18facf1528487977529711a3719eb8c4a20dc3"
CANDIDATE_BLOB = "59406d68c1a6a1def9cb4d4b9998e9d2fe6fcfd6"
COLLECTOR = "scripts/run_main_evidence_tests.py"
MODULES = {"test_validate_native_actions_evidence.py",
           "test_issue_acceptance_criteria_reconciliation.py",
           "test_publish_actions_handoff.py"}

def targets(source):
    for n in ast.parse(source).body:
        if isinstance(n, ast.Assign) and any(isinstance(t,ast.Name) and t.id=="TEST_TARGETS" for t in n.targets):
            return shlex.split(" ".join(ast.literal_eval(n.value)))
    raise RuntimeError("selection missing")

def run(cwd, args):
    env={k:v for k,v in os.environ.items() if not k.startswith(("GITHUB_", "ACTIONS_", "RUNNER_", "PYTEST_"))}
    return subprocess.run([sys.executable,"-m","pytest",*args],cwd=cwd,env=env,text=True,
                          stdout=subprocess.PIPE,stderr=subprocess.STDOUT,timeout=840)

def nodes(cwd,args,tag,out):
    r=run(cwd,["--collect-only","-q",*args])
    (out/(tag+".log")).write_text(r.stdout)
    if r.returncode:
        raise RuntimeError(tag+": collection failed")
    hits=[l for l in r.stdout.splitlines() if re.match(r"^[-\w/]+\.py::",l)]
    if not hits or len(hits)!=len(set(hits)):
        raise RuntimeError(tag+": missing or duplicate collected IDs")
    return set(hits)

def main(cwd,out):
    if version("pytest")!="9.2.0":
        raise RuntimeError("Use pytest 9.2.0 from the pinned collector")
    head=subprocess.check_output(["git","rev-parse","HEAD"],cwd=cwd,text=True).strip()
    if head!=PIN or subprocess.check_output(["git","status","--porcelain"],cwd=cwd,text=True):
        raise RuntimeError("Checkout must be clean and exact")
    old=targets((cwd/COLLECTOR).read_text())
    raw=(ROOT/"candidate-run-main-evidence-tests.py").read_bytes()
    if hashlib.sha1(f"blob {len(raw)}\0".encode()+raw).hexdigest()!=CANDIDATE_BLOB:
        raise RuntimeError("Untrusted candidate fixture")
    new=targets(raw.decode())
    if out.is_relative_to(cwd):
        raise RuntimeError("Result directory must be outside checkout")
    out.mkdir(parents=True,exist_ok=False)
    previous=nodes(cwd,old,"previous",out)
    current=nodes(cwd,new,"candidate",out)
    additions=current-previous
    if previous-current or not any(x.startswith("entregar-issue/tests/test_publish_actions_handoff.py::") for x in additions):
        raise RuntimeError("Expected additive selection with original IDs preserved")
    def applicable(node):
        path=Path(node.split("::",1)[0])
        return ((path.parent==Path("entregar-issue/tests") and path.name in MODULES)
                or node.startswith(("auditar-issue/tests/test_controller_audit_result.py::",
                                    "tests/test_catalog_governance.py::",
                                    "tests/test_context_budget.py::")))
    if any(not applicable(k) for k in additions):
        raise RuntimeError("Unauthorized test selection")
    sample=cwd/"entregar-issue/tests"
    # Fixtures exist only for this run and are never committed or taken from user inputs.
    unrelated=sample/"test_1341_fixture_excluded.py"
    nested=sample/"g0_collector_fixture_nested"
    required=cwd/"tests/test_main_native_session_route.py"
    if unrelated.exists() or nested.exists() or not required.is_file():
        raise RuntimeError("Disposable checkout not in expected condition")
    nested.mkdir()
    homonym=nested/"test_publish_actions_handoff.py"
    try:
        unrelated.write_text("raise AssertionError('unrelated module must not be imported')\n")
        homonym.write_text("raise AssertionError('nested homonym must not be imported')\n")
        if nodes(cwd,new,"excluded",out)!=current:
            raise RuntimeError("Unrelated/nested fixtures changed selection")
    finally:
        unrelated.unlink(missing_ok=True)
        homonym.unlink(missing_ok=True)
        nested.rmdir()
    parked=required.with_suffix(".hidden")
    if parked.exists():
        raise RuntimeError("Unexpected placeholder file")
    required.rename(parked)
    try:
        absent=run(cwd,["--collect-only","-q",*new])
        (out/"missing-original.log").write_text(absent.stdout)
        if absent.returncode==0 or str(required.relative_to(cwd)) not in absent.stdout:
            raise RuntimeError("Missing explicit target did not fail as expected")
    finally:
        parked.rename(required)
    xml=out/"candidate.xml"
    execution=run(cwd,["-vv",f"--junitxml={xml}",*new])
    (out/"candidate-execution.log").write_text(execution.stdout)
    if execution.returncode:
        raise RuntimeError("Candidate execution failed")
    cases=list(ET.parse(xml).getroot().iter("testcase"))
    ids=[(t.get("classname"),t.get("name")) for t in cases]
    if len(ids)!=len(set(ids)) or len(ids)!=len(current):
        raise RuntimeError("JUnit identities do not cover collected IDs uniquely")
    idx=out/"candidate-index.json"
    subprocess.run([sys.executable,str(cwd/"entregar-issue/scripts/build_test_candidate_index.py"),
                    "--junit",str(xml),"--head-sha",head,"--out",str(idx)],cwd=cwd,check=True)
    rec=json.loads(idx.read_text())
    if (rec["source"]["sha256"]!=hashlib.sha256(xml.read_bytes()).hexdigest()
            or rec["subject_sha"]!=head or {x["id"] for x in rec["tests"]}!={a+"::"+b for a,b in ids}):
        raise RuntimeError("Official index does not match exact JUnit IDs")
    (out/"inventory.json").write_text(json.dumps(dict(unit="selection-only",head=head,previous=sorted(previous),candidate=sorted(current),added=sorted(additions),junit_count=len(ids)),indent=2)+"\n")

if __name__=="__main__":
    main(Path(sys.argv[1]).resolve(),Path(sys.argv[2]).resolve())
