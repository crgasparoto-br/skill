"""Stage a single hash-locked wheel requirement from the trusted tooling lock."""
from __future__ import annotations

import re
import subprocess
import sys
import tempfile
from pathlib import Path

PIN = re.compile(r"pyyaml==([0-9]+(?:\.[0-9]+)*) \\")
DIGEST = re.compile(r"    --hash=sha256:([0-9a-f]{64})")


def locked_yaml_requirement(raw: str) -> str:
    lines = raw.splitlines()
    candidates = [i for i, line in enumerate(lines) if line.strip().casefold().startswith("pyyaml")]
    if len(candidates) != 1:
        raise ValueError("trusted lock must contain exactly one PyYAML requirement")
    index = candidates[0]
    package = PIN.fullmatch(lines[index])
    digest = DIGEST.fullmatch(lines[index + 1]) if index + 1 < len(lines) else None
    if not package or not digest:
        raise ValueError("trusted PyYAML requirement is not exactly wheel-hash pinned")
    return f"pyyaml=={package[1]} --hash=sha256:{digest[1]}\n"


def install(lock: Path) -> None:
    if lock.is_symlink() or not lock.is_file():
        raise ValueError("trusted lock must be a regular file")
    requirement = locked_yaml_requirement(lock.read_text(encoding="utf-8"))
    with tempfile.TemporaryDirectory(prefix="trusted-yaml-") as scratch:
        pin = Path(scratch) / "pyyaml.lock"
        pin.write_text(requirement, encoding="utf-8")
        subprocess.run(
            [sys.executable, "-I", "-m", "pip", "--isolated", "--disable-pip-version-check",
             "install", "--only-binary=:all:", "--no-deps", "--force-reinstall",
             "--require-hashes", "-r", str(pin)],
            check=True,
        )


def main() -> int:
    try:
        install(Path(sys.argv[1]))
    except (ValueError, OSError, IndexError, subprocess.CalledProcessError) as err:
        print(f"BLOCK: trusted workflow PyYAML provisioning failed: {err}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
