"""Read-only adapter for reconciliation. Its transport is supplied by trusted code."""
from collections.abc import Callable

from scripts.history_reconciliation_proof import (
    Commit,
    HistoryProof,
    ReconciliationError,
    Snapshot,
    _oid,
    _require,
    prove_reconciliation,
)


def read_history_proof(
    api_get: Callable[[str], dict], *, repository: str, number: int
) -> HistoryProof:
    """Read canonical objects twice around collection; never fetch a candidate URL.

    Authentication and authorization must come from the existing protected caller.
    The supplied GET transport may not be selected, overridden, or configured by a PR.
    """
    parts = repository.split("/")
    _require(
        len(parts) == 2
        and all(part and part not in {".", ".."} and part.isascii()
                and all(c.isalnum() or c in "_.-" for c in part) for part in parts)
        and type(number) is int and number > 0,
        "invalid protected route identity",
    )
    route = f"/repos/{repository}"

    def canonical_ref(name: str) -> str:
        value = api_get(f"{route}/git/ref/heads/{name}")
        obj = value["object"]
        _require(
            value["ref"] == f"refs/heads/{name}" and obj["type"] == "commit" and _oid(obj["sha"]),
            "invalid canonical ref",
        )
        return obj["sha"]

    def snapshot() -> Snapshot:
        develop = canonical_ref("develop")
        main = canonical_ref("main")
        pr = api_get(f"{route}/pulls/{number}")
        base, head = pr["base"], pr["head"]
        _require(
            pr["state"] == "open" and pr["draft"] is False and
            pr["number"] == number and base["repo"]["full_name"] == repository and
            base["ref"] == "develop" and base["sha"] == develop,
            "PR and protected develop do not identify the same open ready base",
        )
        return Snapshot(repository, pr["number"], base["ref"], head["repo"]["full_name"], head["ref"],
                        develop, main, head["sha"], pr["merge_commit_sha"], pr["changed_files"])

    def load_commit(oid: str) -> Commit:
        _require(_oid(oid), "bad Git object identity")
        obj = api_get(f"{route}/git/commits/{oid}")
        _require(obj["sha"] == oid, "Git returned a foreign commit")
        return Commit(obj["sha"], obj["tree"]["sha"], tuple(parent["sha"] for parent in obj["parents"]))

    try:
        first = snapshot()
        develop, main, head, preview = (
            load_commit(oid) for oid in (first.develop, first.main, first.head, first.preview)
        )
        return prove_reconciliation(
            first, snapshot(), expected_repository=repository, expected_pull_request=number,
            develop=develop, main=main, head=head, preview=preview,
        )
    except (KeyError, TypeError, AttributeError) as exc:
        raise ReconciliationError("required GitHub evidence is missing or malformed") from exc
