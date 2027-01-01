#!/usr/bin/env python3
"""Registra o artefato oficial da baseline baixado do run do GitHub Actions (#245).

O run grava `baseline-identity.json` antes do upload, então o ID e o digest do artefato só
existem depois que o upload termina. Este script lê o run e o artefato pela API oficial, confere
que o HEAD do run é o material medido, calcula o sha256 de cada arquivo baixado, acrescenta
`artifact` à identidade e grava `baseline-artifact.json`. O relatório canônico recusa identidade
com artefato sem esse registro, e recusa o registro quando o JUnit lido não é o arquivo do run.

Uso: `python scripts/record_baseline_artifact.py --run <id> --dir <diretório baixado>`.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import subprocess
from pathlib import Path

REPO = "crgasparoto-br/skill"
ARTIFACT_PREFIX = "controller-baseline"
FILES = ("junit.xml", "baseline.json", "baseline.md", "baseline-facts.json", "baseline-identity.json")


def gh_api(path: str) -> dict:
    result = subprocess.run(
        ["gh", "api", f"repos/{REPO}/{path}"], check=False, capture_output=True, text=True,
    )
    if result.returncode != 0:
        raise SystemExit(f"record-baseline-artifact: gh api {path} falhou: {result.stderr.strip()}")
    return json.loads(result.stdout)


def sha256_file(path: Path) -> str:
    return "sha256:" + hashlib.sha256(path.read_bytes()).hexdigest()


def positive_int(value: object) -> bool:
    return isinstance(value, int) and not isinstance(value, bool) and value > 0


def validate_run_identity(requested: int, run: dict, identity: object) -> None:
    if not isinstance(run, dict) or not positive_int(run.get("id")) or run["id"] != requested:
        raise SystemExit("record-baseline-artifact: ID do run da API difere do solicitado")
    if not positive_int(run.get("run_attempt")):
        raise SystemExit("record-baseline-artifact: run_attempt explícito e inteiro positivo obrigatório na API")
    workflow = identity.get("workflow") if isinstance(identity, dict) else None
    if not isinstance(workflow, dict) or not positive_int(workflow.get("run_id")) or not positive_int(workflow.get("attempt")):
        raise SystemExit("record-baseline-artifact: identidade exige workflow.run_id e workflow.attempt inteiros positivos")
    if workflow["run_id"] != requested or workflow["attempt"] != run["run_attempt"]:
        raise SystemExit("record-baseline-artifact: run/attempt da identidade diverge da API")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--run", type=int, required=True, help="ID do run que produziu o artefato")
    parser.add_argument("--dir", required=True, help="diretório com os arquivos baixados")
    parser.add_argument("--output", default="baseline-artifact.json")
    args = parser.parse_args()
    if not positive_int(args.run):
        raise SystemExit("record-baseline-artifact: run solicitado deve ser inteiro positivo")
    directory = Path(args.dir).resolve()
    run = gh_api(f"actions/runs/{args.run}")
    artifacts = gh_api(f"actions/runs/{args.run}/artifacts")["artifacts"]
    # O upload acrescenta run e SHA ao nome; o prefixo é estável e o run já foi conferido.
    matches = [item for item in artifacts if str(item.get("name", "")).startswith(ARTIFACT_PREFIX)
               and not item.get("expired")]
    if len(matches) != 1:
        raise SystemExit(f"record-baseline-artifact: esperado um artefato {ARTIFACT_PREFIX}, encontrado {len(matches)}")
    artifact = matches[0]
    identity_path = directory / "baseline-identity.json"
    identity = json.loads(identity_path.read_text(encoding="utf-8"))
    validate_run_identity(args.run, run, identity)
    if run.get("head_sha") != identity.get("subject_sha"):
        raise SystemExit("record-baseline-artifact: HEAD do run difere do material da identidade")
    if not str(artifact.get("digest", "")).startswith("sha256:"):
        raise SystemExit("record-baseline-artifact: artefato sem digest sha256 na API")
    files = {}
    for name in FILES:
        path = directory / name
        if not path.is_file():
            raise SystemExit(f"record-baseline-artifact: arquivo ausente no download: {name}")
        files[name] = sha256_file(path)
    record = {
        "schema_version": 1,
        "source": f"gh api actions/runs/{args.run} e actions/runs/{args.run}/artifacts",
        "run_id": run["id"],
        "attempt": run["run_attempt"],
        "head_sha": run["head_sha"],
        "artifact": {"id": artifact["id"], "digest": artifact["digest"], "size_in_bytes": artifact.get("size_in_bytes")},
        "files": files,
    }
    identity["artifact"] = {"id": artifact["id"], "digest": artifact["digest"]}
    identity_path.write_text(json.dumps(identity, indent=2) + "\n", encoding="utf-8")
    Path(args.output).write_text(json.dumps(record, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    print(args.output)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
