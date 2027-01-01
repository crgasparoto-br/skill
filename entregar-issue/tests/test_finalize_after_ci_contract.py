import json
import subprocess
import sys
from pathlib import Path

import pytest

ROOT=Path(__file__).resolve().parents[1]

def payload(material_change=True):
    return {'schema_version':2,'contract_version':'2026-08-20.3','return_control_to':'entregar-issue','next_phase':'finalize-after-ci','ci_owner_closed':True,'reason':'post-ci-refreeze' if material_change else 'handoff-only','previous_frozen_sha':'abcdef1','material_head_sha':'abcdef2' if material_change else 'abcdef1','ci_state':'green','recovery_hint':{'checkpoint_ledger_path':'.audit/entregar-issue/stage-checkpoints.json','material_change':material_change,'changed_files':['app.py'] if material_change else [],'code_growth_recheck':material_change,'resume_from':'hygiene' if material_change else 'handoff'}}

def test_finalize_checkpoint_accepts_closed_ci_owner(tmp_path):
    p=tmp_path/'e.json';p.write_text(json.dumps(payload()),encoding='utf-8')
    r=subprocess.run([sys.executable,str(ROOT/'scripts/finalize_after_ci_checkpoint.py'),'--input',str(p)],check=False, capture_output=True,text=True)
    assert r.returncode==0,r.stdout+r.stderr
    assert 'finalize-after-ci checkpoint accepted' in r.stdout

def test_finalize_checkpoint_rejects_open_ci_owner(tmp_path):
    v=payload();v['ci_owner_closed']=False
    p=tmp_path/'e.json';p.write_text(json.dumps(v),encoding='utf-8')
    r=subprocess.run([sys.executable,str(ROOT/'scripts/finalize_after_ci_checkpoint.py'),'--input',str(p)],check=False, capture_output=True,text=True)
    assert r.returncode!=0

def test_skill_forbids_ping_pong_controller():
    text=(ROOT/'SKILL.md').read_text(encoding='utf-8')
    ref=(ROOT/'references/finalize-after-ci.md').read_text(encoding='utf-8')
    assert 'next_phase=finalize-after-ci' in text
    assert 'nao pode invocar `entregar-issue` de volta' in text.lower()
    assert 'ping-pong' in ref

@pytest.mark.parametrize("head,changed,reason,expected", [
    ('a'*40,False,'handoff-only',True),
    ('b'*40,True,'post-ci-refreeze',True),
    ('b'*40,False,'handoff-only',False),
    ('b'*40,False,'post-ci-refreeze',False),
    ('b'*40,True,'handoff-only',False),
    ('a'*7,False,'handoff-only',False),
    ('A'*40,False,'handoff-only',False),
])
def test_finalize_checkpoint_requires_consistent_material_identity(tmp_path,head,changed,reason,expected):
    v=payload(changed);v.update(previous_frozen_sha='a'*40,material_head_sha=head,reason=reason)
    p=tmp_path/'recovery.json';p.write_text(json.dumps(v),encoding='utf-8')
    r=subprocess.run([sys.executable,str(ROOT/'scripts/finalize_after_ci_checkpoint.py'),'--input',str(p)],check=False,capture_output=True,text=True)
    assert r.returncode==(0 if expected else 2),r.stdout+r.stderr
    assert ('READY:' if expected else 'BLOCK:') in r.stdout

@pytest.mark.parametrize("field,value", [
    ('reason','other'), ('previous_frozen_sha',None), ('material_head_sha','abc'),
    ('material_change','false'),
])
def test_finalize_checkpoint_rejects_invalid_material_fields(tmp_path,field,value):
    v=payload()
    if field=='material_change':
        v['recovery_hint'][field]=value
    else:
        v[field]=value
    p=tmp_path/'recovery.json';p.write_text(json.dumps(v),encoding='utf-8')
    r=subprocess.run([sys.executable,str(ROOT/'scripts/finalize_after_ci_checkpoint.py'),'--input',str(p)],check=False,capture_output=True,text=True)
    assert r.returncode==2,r.stdout+r.stderr
    assert 'BLOCK:' in r.stdout


@pytest.mark.parametrize(
    ("mutation", "schema_valid", "producer_ready", "consumer_ready", "diagnostic"), [
        ("changed_valid", True, True, True, None),
        ("unchanged_valid", True, True, True, None),
        ("unchanged_null_resume", True, True, True, None),
        ("changed_no_growth_hygiene", True, True, True, None),
        ("changed_no_growth_handoff", True, True, False, "material change must resume from hygiene"),
        ("changed_growth_handoff", True, False, False, "code growth recheck must resume from hygiene"),
        ("wrong_ledger", False, False, False, "unexpected checkpoint ledger path"),
        ("missing_ledger", False, False, False, "recovery_hint missing checkpoint_ledger_path"),
        ("duplicate_files", False, False, False, "changed_files must be an array of unique strings"),
        ("nonstring_files", False, False, False, "changed_files must be an array of unique strings"),
        ("missing_growth", False, False, False, "recovery_hint missing code_growth_recheck"),
        ("nonboolean_growth", False, False, False, "code_growth_recheck must be boolean"),
        ("extra_top", False, False, False, "unexpected field extra"),
        ("extra_hint", False, False, False, "recovery_hint unexpected field extra"),
        ("unchanged_missing_resume", False, False, False, "recovery_hint missing resume_from"),
        ("nonobject_null", False, False, False, "recovery envelope must be object"),
        ("nonobject_array", False, False, False, "recovery envelope must be object"),
        ("nonobject_text", False, False, False, "recovery envelope must be object"),
        ("nonobject_number", False, False, False, "recovery envelope must be object"),
        ("unhashable_reason_array", False, False, False, "reason is invalid"),
        ("unhashable_reason_object", False, False, False, "reason is invalid"),
    ],
)
def test_finalize_checkpoint_consumes_the_canonical_recovery_contract(
    tmp_path, mutation, schema_valid, producer_ready, consumer_ready, diagnostic,
):
    # Both packaged entrypoints consume the exact same synthetic JSON. The
    # canonical schema decides structural validity; the producer adds semantic
    # constraints, and the terminal controller may impose its stronger guard.
    v=payload(not mutation.startswith("unchanged"))
    h=v["recovery_hint"]
    marker="synthetic-untrusted-value"
    if mutation == "unchanged_null_resume":
        h["resume_from"]=None
    elif mutation == "changed_no_growth_hygiene":
        h["code_growth_recheck"]=False
    elif mutation == "changed_no_growth_handoff":
        h.update(code_growth_recheck=False,resume_from="handoff")
    elif mutation == "changed_growth_handoff":
        h["resume_from"]="handoff"
    elif mutation == "wrong_ledger":
        h["checkpoint_ledger_path"]="other/stage-checkpoints.json"
    elif mutation == "missing_ledger":
        del h["checkpoint_ledger_path"]
    elif mutation == "duplicate_files":
        h["changed_files"]=["app.py","app.py"]
    elif mutation == "nonstring_files":
        h["changed_files"]=["app.py",{"value":marker}]
    elif mutation == "missing_growth":
        del h["code_growth_recheck"]
    elif mutation == "nonboolean_growth":
        h["code_growth_recheck"]="true"
    elif mutation == "extra_top":
        v["extra"]=marker
    elif mutation == "extra_hint":
        h["extra"]=marker
    elif mutation == "unchanged_missing_resume":
        del h["resume_from"]
    elif mutation == "nonobject_null":
        v=None
    elif mutation == "nonobject_array":
        v=[marker]
    elif mutation == "nonobject_text":
        v=marker
    elif mutation == "nonobject_number":
        v=42
    elif mutation == "unhashable_reason_array":
        v["reason"]=[marker]
    elif mutation == "unhashable_reason_object":
        v["reason"]={"value":marker}

    local_copy=ROOT/"scripts/validate_delivery_recovery_envelope.py"
    path=tmp_path/"same-envelope.json"
    path.write_text(json.dumps(v),encoding="utf-8")
    original=path.read_bytes()
    produced=subprocess.run([sys.executable,str(local_copy),"--input",str(path)],check=False,capture_output=True,text=True)
    consumed=subprocess.run([sys.executable,str(ROOT/"scripts/finalize_after_ci_checkpoint.py"),"--input",str(path)],check=False,capture_output=True,text=True)
    _assert_catalog_recovery_parity(local_copy, path, v, schema_valid, produced)
    assert path.read_bytes()==original
    assert produced.returncode==(0 if producer_ready else 2),produced.stdout+produced.stderr
    assert consumed.returncode==(0 if consumer_ready else 2),consumed.stdout+consumed.stderr
    for result, ready in ((produced,producer_ready),(consumed,consumer_ready)):
        assert "Traceback" not in result.stderr+result.stdout
        assert marker not in result.stderr+result.stdout
        if not ready:
            assert "READY:" not in result.stdout
            assert f"BLOCK: {diagnostic}" in result.stdout
    if producer_ready:
        assert produced.stdout=="READY: delivery recovery envelope returns to finalize-after-ci\n"
    if consumer_ready:
        assert consumed.stdout==(
            "READY: finalize-after-ci checkpoint accepted\n"
            f"material_head_sha={v['material_head_sha']}\n"
            f"resume_from={v['recovery_hint']['resume_from']}\n"
        )


def _assert_catalog_recovery_parity(local_copy, path, value, schema_valid, produced):
    # The standalone package includes this skill's tests and local shared validator,
    # not the other skill's source or schema. The official catalog must prove parity.
    catalog=ROOT.parent
    producer=catalog/"corrigir-ci"
    if not (catalog/"config/shared-files.json").exists() and not producer.exists():
        return

    from jsonschema import Draft202012Validator

    canonical=producer/"scripts/validate_delivery_recovery_envelope.py"
    schema_path=producer/"schemas/delivery-recovery-envelope.schema.json"
    assert canonical.is_file() and schema_path.is_file()
    assert local_copy.read_bytes()==canonical.read_bytes()
    schema=Draft202012Validator(json.loads(schema_path.read_text(encoding="utf-8")))
    assert schema.is_valid(value) is schema_valid
    original=subprocess.run([sys.executable,str(canonical),"--input",str(path)],check=False,capture_output=True,text=True)
    assert (original.returncode,original.stdout,original.stderr)==(
        produced.returncode,produced.stdout,produced.stderr,
    )
