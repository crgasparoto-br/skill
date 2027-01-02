#!/usr/bin/env python3
"""Registra o artefato oficial da baseline baixado do run do GitHub Actions (#245).

O run grava `baseline-identity.json` antes do upload, então o ID e o digest do artefato só
existem depois que o upload termina. Este script lê o run e o artefato pela API oficial, confere
que o HEAD do run é o material medido, calcula o sha256 de cada arquivo baixado, acrescenta
`artifact` à identidade e grava `baseline-artifact.json`. O relatório canônico recusa identidade
com artefato sem esse registro, e recusa o registro quando o JUnit lido não é o arquivo do run.

Uso: `python entregar-issue/scripts/record_baseline_artifact.py --run <id> --attempt <n>\n--zip <ZIP original> --dir <diretório baixado>`. A API e o ZIP são conferidos na aquisição;\no recibo gravado não é uma assinatura, e a leitura posterior do relatório não autentica sua origem.
"""
from __future__ import annotations

import argparse
import hashlib
import io
import json
import stat
import subprocess
import zipfile
from pathlib import Path

from report_controller_baseline import (
    DIGEST,
    MAX_INPUT,
    SHA,
    parse_junit,
    strict_object,
    validate_facts,
    validate_identity,
    validate_junit_material,
    wall_comparison,
)

REPO = "crgasparoto-br/skill"
ARTIFACT_PREFIX = "controller-baseline"
WORKFLOW_PATH = ".github/workflows/controller-baseline.yml"
JOB_NAME = "Measure controller baseline"
MAX_ARCHIVE = 128 * 1024 * 1024
FILES = ("junit.xml", "baseline.json", "baseline.md", "baseline-facts.json", "baseline-identity.json")


def gh_api(path: str) -> dict:
    result = subprocess.run(
        ["gh", "api", f"repos/{REPO}/{path}"], check=False, capture_output=True, text=True,
    )
    if result.returncode != 0:
        raise SystemExit(f"record-baseline-artifact: gh api {path} falhou: {result.stderr.strip()}")
    return json.loads(result.stdout)


def digest(raw: bytes) -> str:
    return "sha256:" + hashlib.sha256(raw).hexdigest()


def positive_int(value: object) -> bool:
    return isinstance(value, int) and not isinstance(value, bool) and value > 0


def validate_run_identity(requested: int, attempt: int, run: dict, identity: object) -> None:
    if not isinstance(run, dict) or not positive_int(run.get("id")) or run["id"] != requested:
        raise ValueError("ID do run da API difere do solicitado")
    if not positive_int(run.get("run_attempt")) or run["run_attempt"] != attempt:
        raise ValueError("run_attempt explícito da API difere do solicitado")
    workflow = identity.get("workflow") if isinstance(identity, dict) else None
    if not isinstance(workflow, dict) or not positive_int(workflow.get("run_id")) or not positive_int(workflow.get("attempt")):
        raise ValueError("identidade exige workflow.run_id e workflow.attempt inteiros positivos")
    if workflow["run_id"] != requested or workflow["attempt"] != attempt:
        raise ValueError("run/attempt da identidade diverge da API")


def complete_collection(payload: object, key: str) -> list[dict]:
    if not isinstance(payload, dict) or not isinstance(payload.get(key), list):
        raise ValueError(f"coleção incompleta da API: {key}")
    items = payload[key]
    total = payload.get("total_count")
    if not positive_int(total) or total != len(items) or total > 100 or not all(isinstance(item, dict) for item in items):
        raise ValueError(f"coleção incompleta da API: {key}")
    return items


def validate_run_metadata(run: dict, subject: str) -> int:
    repository, head_repository = run.get("repository"), run.get("head_repository")
    if not isinstance(repository, dict) or not positive_int(repository.get("id")) or repository.get("full_name") != REPO:
        raise ValueError("repositório do run diverge")
    if not isinstance(head_repository, dict) or not positive_int(head_repository.get("id")) or head_repository["id"] != repository["id"] or head_repository.get("full_name") != REPO:
        raise ValueError("repositório do HEAD diverge")
    if run.get("head_sha") != subject or SHA.fullmatch(subject) is None:
        raise ValueError("HEAD do run difere do material da identidade")
    if (run.get("path"), run.get("event"), run.get("status"), run.get("conclusion")) != (
        WORKFLOW_PATH, "workflow_dispatch", "completed", "success",
    ):
        raise ValueError("workflow/evento/conclusão do run incompatíveis")
    return repository["id"]


def validate_measure_job(payload: object, requested: int, attempt: int, subject: str) -> int:
    matches = [item for item in complete_collection(payload, "jobs") if item.get("name") == JOB_NAME]
    if len(matches) != 1:
        raise ValueError("job de medição não é único")
    job = matches[0]
    if not positive_int(job.get("id")) or not positive_int(job.get("run_id")) or job["run_id"] != requested:
        raise ValueError("job de medição pertence a outro run")
    if not positive_int(job.get("run_attempt")) or job["run_attempt"] != attempt or job.get("head_sha") != subject:
        raise ValueError("job de medição pertence a outro attempt/material")
    if (job.get("status"), job.get("conclusion")) != ("completed", "success"):
        raise ValueError("job de medição não terminou com sucesso")
    return job["id"]


def select_artifact(payload: object, requested: int, attempt: int, subject: str, repository_id: int) -> dict:
    name = f"{ARTIFACT_PREFIX}-{requested}-{attempt}-{subject}"
    matches = [item for item in complete_collection(payload, "artifacts") if item.get("name") == name]
    if len(matches) != 1 or matches[0].get("expired") is not False:
        raise ValueError("artefato exato ausente, expirado ou ambíguo")
    artifact = matches[0]
    if not positive_int(artifact.get("id")) or not DIGEST.fullmatch(str(artifact.get("digest", ""))):
        raise ValueError("artefato exige ID positivo e digest sha256")
    size = artifact.get("size_in_bytes")
    if not positive_int(size) or size > MAX_ARCHIVE:
        raise ValueError("tamanho do artefato fora do limite")
    workflow = artifact.get("workflow_run")
    if not isinstance(workflow, dict):
        raise ValueError("artefato sem run de origem")
    for key, expected in (("id", requested), ("repository_id", repository_id), ("head_repository_id", repository_id)):
        if not positive_int(workflow.get(key)) or workflow[key] != expected:
            raise ValueError("artefato pertence a outra origem")
    if workflow.get("head_sha") != subject:
        raise ValueError("artefato pertence a outro material")
    return artifact


def bounded_file(path: Path, limit: int) -> bytes:
    if path.is_symlink() or not path.is_file():
        raise ValueError("arquivo de evidência deve ser regular")
    with path.open("rb") as stream:
        raw = stream.read(limit + 1)
    if len(raw) > limit:
        raise ValueError("arquivo de evidência excede limite")
    return raw


def validate_members(members: list[zipfile.ZipInfo]) -> None:
    if len(members) != len(FILES) or {item.filename for item in members} != set(FILES):
        raise ValueError("ZIP deve conter exatamente os cinco arquivos únicos")
    if sum(item.file_size for item in members) > MAX_ARCHIVE:
        raise ValueError("ZIP excede limite descomprimido")
    for item in members:
        mode = stat.S_IFMT(item.external_attr >> 16)
        if item.orig_filename != item.filename or item.is_dir() or item.flag_bits & 1 or item.external_attr & 0x10:
            raise ValueError("ZIP contém membro não regular ou cifrado")
        if mode not in (0, stat.S_IFREG) or item.file_size > MAX_INPUT:
            raise ValueError("ZIP contém membro não regular ou fora do limite")


def read_original_zip(path: Path, artifact: dict) -> dict[str, bytes]:
    raw = bounded_file(path, MAX_ARCHIVE)
    if len(raw) != artifact["size_in_bytes"] or digest(raw) != artifact["digest"]:
        raise ValueError("ZIP original difere do tamanho/digest da API")
    with zipfile.ZipFile(io.BytesIO(raw)) as archive:
        members = archive.infolist()
        validate_members(members)
        result = {}
        for member in members:
            with archive.open(member) as stream:
                data = stream.read(MAX_INPUT + 1)
            if len(data) != member.file_size or len(data) > MAX_INPUT:
                raise ValueError("membro ZIP difere do tamanho declarado")
            result[member.filename] = data
    return result


def validate_direct_report(original: dict[str, bytes], identity: dict, suite: dict, facts: dict) -> None:
    if sum(map(len, original.values())) > 16 * 1024 * 1024:
        raise ValueError("direct-main: conteúdo do artefato excede o limite")
    report = strict_object(original["baseline.json"], "baseline")
    if report.get("schema_version") != 1 or report.get("report") != "controller-baseline" or report.get("identity") != identity:
        raise ValueError("direct-main: relatório/identidade divergem do original")
    binding = report.get("binding") or {}
    checkout = binding.get("checkout") or {}
    if (checkout.get("status") != "verified" or checkout.get("head") != identity["subject_sha"]
            or checkout.get("tree") != identity["tree_sha"]
            or binding.get("junit_sha256") != digest(original["junit.xml"])
            or binding.get("facts") != "validated"):
        raise ValueError("direct-main: vínculo do relatório ao material/JUnit/fatos diverge")
    declared = report.get("suite") or {}
    for field in ("cases", "counts", "sum_case_seconds", "cases_without_time"):
        if declared.get(field) != suite[field]:
            raise ValueError(f"direct-main: relatório diverge do JUnit em {field}")
    if (identity.get("wall_seconds") != facts.get("pytest_seconds")
            or report.get("wall_comparison") != wall_comparison(
                identity.get("wall_seconds"), suite["sum_case_seconds"], cases_without_time=suite["cases_without_time"],
            )):
        raise ValueError("direct-main: tempo de parede diverge dos fatos/JUnit")


def validate_download(directory: Path, original: dict[str, bytes], identity: dict, identity_raw: bytes) -> dict:
    if original["baseline-identity.json"] != identity_raw:
        raise ValueError("identidade lida difere do membro original")
    for name, raw in original.items():
        if bounded_file(directory / name, MAX_INPUT) != raw:
            raise ValueError(f"arquivo baixado difere do membro original: {name}")
    # Reusar a mesma validação que o relatório exerce; o ZIP, não uma
    # coleção de arquivos reescritos com digests próprios, funda a aquisição.
    facts = strict_object(original["baseline-facts.json"], "facts")
    validate_facts(facts, identity, digest(original["junit.xml"]))
    if facts.get("tree_sha") != identity["tree_sha"] or facts.get("command") != identity["command"]:
        raise ValueError("facts: tree/comando diverge da identidade")
    suite = parse_junit(original["junit.xml"])
    validate_junit_material(suite, identity)
    if identity.get("route") == "direct-main":
        validate_direct_report(original, identity, suite, facts)
    return {name: digest(original[name]) for name in FILES}


def acquire(args: argparse.Namespace) -> tuple[dict, dict]:
    if not positive_int(args.run) or not positive_int(args.attempt):
        raise ValueError("run/attempt solicitado deve ser inteiro positivo")
    directory = Path(args.dir).resolve()
    identity_path = directory / "baseline-identity.json"
    identity_raw = bounded_file(identity_path, MAX_INPUT)
    identity = validate_identity(strict_object(identity_raw, "identity"))
    if (identity.get("repository") != REPO or identity["environment"]["runner"] != "github-hosted"
            or identity["provenance"] != "observed" or identity.get("artifact") is not None):
        raise ValueError("identidade deve ser original, GitHub-hosted e do repositório autorizado")
    attempt_path = f"actions/runs/{args.run}/attempts/{args.attempt}"
    run = gh_api(attempt_path)
    validate_run_identity(args.run, args.attempt, run, identity)
    subject = identity["subject_sha"]
    repository_id = validate_run_metadata(run, subject)
    direct = identity.get("route") == "direct-main"
    if direct and (run.get("head_branch") != "main" or args.attempt != 1):
        raise ValueError("direct-main: ref/attempt da API diverge")
    job_id = validate_measure_job(gh_api(attempt_path + "/jobs?per_page=100"), args.run, args.attempt, subject)
    artifact = select_artifact(gh_api(f"actions/runs/{args.run}/artifacts?per_page=100"),
                               args.run, args.attempt, subject, repository_id)
    if direct and artifact["size_in_bytes"] > 16 * 1024 * 1024 + 65536:
        raise ValueError("direct-main: ZIP excede limite de armazenamento")
    original = read_original_zip(Path(args.zip), artifact)
    files = validate_download(directory, original, identity, identity_raw)
    record = {
        "schema_version": 1,
        "source": f"gh api {attempt_path}, {attempt_path}/jobs e actions/runs/{args.run}/artifacts",
        "run_id": args.run,
        "attempt": args.attempt,
        "head_sha": subject,
        "artifact": {"id": artifact["id"], "digest": artifact["digest"], "size_in_bytes": artifact["size_in_bytes"]},
        "files": files,
    }
    if direct:
        record["job_id"] = job_id
        record["route"] = "direct-main"
    identity["artifact"] = {"id": artifact["id"], "digest": artifact["digest"]}
    return identity, record


def paths_alias(left: Path, right: Path) -> bool:
    return left.resolve() == right.resolve() or (left.exists() and right.exists() and left.samefile(right))


def validate_write_targets(directory: Path, identity_path: Path, output: Path, zip_path: Path) -> None:
    # Detect existing pathname/inode aliases, not a guarantee against concurrent
    # changes to the filesystem between validation and the subsequent writes.
    originals = [zip_path, *(directory / name for name in FILES if name != identity_path.name)]
    if any(paths_alias(output, source) for source in [identity_path, *originals]):
        raise ValueError("saída não pode substituir a evidência original")
    if any(paths_alias(identity_path, source) for source in originals):
        raise ValueError("identidade não pode compartilhar inode com outra evidência original")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--run", type=int, required=True, help="ID do run que produziu o artefato")
    parser.add_argument("--attempt", type=int, required=True, help="tentativa exata do run")
    parser.add_argument("--zip", required=True, help="arquivo ZIP original do artefato oficial")
    parser.add_argument("--dir", required=True, help="diretório com os arquivos baixados")
    parser.add_argument("--output", default="baseline-artifact.json")
    args = parser.parse_args()
    directory = Path(args.dir).resolve()
    identity_path = directory / "baseline-identity.json"
    output = Path(args.output)
    try:
        validate_write_targets(directory, identity_path, output, Path(args.zip))
        identity, record = acquire(args)
        validate_write_targets(directory, identity_path, output, Path(args.zip))
    except (ValueError, OSError, zipfile.BadZipFile, RuntimeError, EOFError) as exc:
        raise SystemExit(f"record-baseline-artifact: {exc}") from exc
    identity_path.write_text(json.dumps(identity, indent=2) + "\n", encoding="utf-8")
    output.write_text(json.dumps(record, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    print(args.output)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
