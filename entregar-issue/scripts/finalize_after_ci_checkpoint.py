#!/usr/bin/env python3
from __future__ import annotations

import argparse
import json
from pathlib import Path

from validate_delivery_recovery_envelope import validate_envelope


def main() -> int:
    p = argparse.ArgumentParser()
    p.add_argument("--input", required=True)
    a = p.parse_args()
    try:
        v = json.loads(Path(a.input).read_text(encoding="utf-8"))
    except Exception as exc:
        print(f"BLOCK: invalid finalize-after-ci envelope: {exc}")
        return 2
    errors = validate_envelope(v)
    if errors:
        for e in errors: print(f"BLOCK: {e}")
        return 2
    hint = v["recovery_hint"]
    # The returning controller must revisit hygiene on any material change,
    # even when the producer did not request an additional code-growth check.
    if hint["material_change"] is True and hint["resume_from"] != "hygiene":
        print("BLOCK: material change must resume from hygiene")
        return 2
    print("READY: finalize-after-ci checkpoint accepted")
    print(f"material_head_sha={v['material_head_sha']}")
    print(f"resume_from={hint['resume_from']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
