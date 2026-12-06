from __future__ import annotations

import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SKILL = ROOT / "SKILL.md"
INVARIANTS = ROOT / "references/controller-invariants.md"
MATRIX = ROOT / "references/context-equivalence.md"

ROW = re.compile(r"^\|(?!\s*---)(.+)\|\s*$")
SKILL_REF = re.compile(r"`SKILL\.md`\s+invariantes?\s+([0-9.\-]+)")
INVARIANT_REF = re.compile(r"`controller-invariants\.md`\s+([0-9.\-]+)")


def table_rows():
    rows = []
    for line in MATRIX.read_text(encoding="utf-8").splitlines():
        match = ROW.match(line)
        if not match:
            continue
        cells = [cell.strip() for cell in match.group(1).split("|")]
        if len(cells) != 4 or cells[0] in ("Fonte anterior",):
            continue
        rows.append(cells)
    return rows


def numbers(raw):
    if "-" in raw:
        start, end = raw.split("-", 1)
        return list(range(int(start), int(end) + 1))
    return [int(raw)] if raw.isdigit() else []


def invariant_lines():
    lines = SKILL.read_text(encoding="utf-8").splitlines()
    try:
        start = next(index for index, line in enumerate(lines) if line.strip() == "## Autoridade e invariantes")
    except StopIteration:
        return []
    section = []
    for line in lines[start + 1:]:
        if line.startswith("## "):
            break
        section.append(line)
    return section


class ContextEquivalenceMatrixTests(unittest.TestCase):
    def test_context_equivalence_matrix(self):
        rows = table_rows()
        self.assertGreaterEqual(len(rows), 20)
        sources = [row[0] for row in rows]
        self.assertEqual(len(sources), len(set(sources)))

    def test_matrix_has_rows(self):
        self.assertGreaterEqual(len(table_rows()), 20)

    def test_each_previous_obligation_has_exactly_one_destination(self):
        sources = [row[0] for row in table_rows()]
        duplicates = {source for source in sources if sources.count(source) > 1}
        self.assertEqual(duplicates, set())

    def test_skill_invariant_destinations_exist(self):
        declared = set()
        for line in invariant_lines():
            match = re.match(r"^(\d+)\.\s", line)
            if match:
                declared.add(int(match.group(1)))
        missing = []
        for row in table_rows():
            for raw in SKILL_REF.findall(row[1]):
                missing.extend(number for number in numbers(raw) if number not in declared)
        self.assertEqual(missing, [], f"SKILL.md nao declara as invariantes {sorted(set(missing))}")

    def test_controller_invariant_destinations_exist(self):
        declared = set()
        for line in INVARIANTS.read_text(encoding="utf-8").splitlines():
            match = re.match(r"^#{2,3}\s+([0-9.]+)\.?\s", line)
            if match:
                declared.add(match.group(1).rstrip("."))
        missing = []
        for row in table_rows():
            for raw in INVARIANT_REF.findall(row[1]):
                if raw not in declared:
                    missing.append(raw)
        self.assertEqual(missing, [], f"controller-invariants.md nao declara {sorted(set(missing))}")

    def test_skill_numbering_is_contiguous(self):
        declared = []
        for line in invariant_lines():
            match = re.match(r"^(\d+)\.\s", line)
            if match:
                declared.append(int(match.group(1)))
        self.assertTrue(declared)
        self.assertEqual(declared, list(range(1, max(declared) + 1)))


if __name__ == "__main__":
    unittest.main()
