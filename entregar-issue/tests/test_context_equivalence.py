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


def heading_exists(skill_text, section):
    wanted = section.strip().strip("`").lower()
    headings = [line[3:].strip().lower() for line in skill_text.splitlines() if line.startswith("## ")]
    if any(heading.startswith(wanted) for heading in headings):
        return True
    parts = [part.strip() for part in wanted.split(" e ") if part.strip()]
    return len(parts) > 1 and all(any(heading.startswith(part) for heading in headings) for part in parts)


def matrix_gaps(rows, skill_text, root):
    """Return rows whose destination, trigger or control cannot be located."""
    gaps = []
    for row in rows:
        source, destination, trigger, control = row
        if not all(cell.strip() for cell in row):
            gaps.append((source, "empty-cell"))
            continue
        tokens = re.findall(r"`([^`]+)`", destination)
        if not tokens:
            gaps.append((source, "destination-without-token"))
            continue
        if "SKILL.md" in tokens:
            section = destination.split("SKILL.md", 1)[1].replace("`", "").strip()
            section = re.split(r"\s+e\s+", section)[0] if " e `" in destination.split("SKILL.md", 1)[1] else section
            section = section.removeprefix("secao ").strip('"')
            if section and not section.startswith(("invariante", "etapa")) and not heading_exists(skill_text, section):
                gaps.append((source, "skill-section-missing:" + section))
        for token in tokens:
            if token.startswith("SKILL.md") or " " in token:
                continue
            base = root / token if token.startswith(("references/", "contracts/")) else root / "references" / token
            if token.endswith((".md", ".json")) and not base.exists():
                gaps.append((source, "destination-missing:" + token))
        if not re.search(r"`[^`]+`", control):
            gaps.append((source, "control-without-token"))
        if not trigger.strip():
            gaps.append((source, "trigger-missing"))
    return gaps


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


CANONICAL_STATE_ARTIFACTS = (
    "controller-context.json",
    "source-manifest.json",
    "specification-snapshot.json",
    "requirement-closure.json",
    "execution-plan.json",
    "documentation-impact.json",
    "requirement-attack-matrix.json",
    "evidence-provenance.json",
    "risk-saturation.json",
    "inherited-controls.json",
    "audit-escape-pattern-catalog.json",
    "learning-closure.json",
    "handoff-ready.json",
)


def state_artifact_gaps(text):
    gaps = [name for name in CANONICAL_STATE_ARTIFACTS if f"`{name}`" not in text]
    for retired in ("risk-profile.json", "applicability-ledger.json"):
        if retired not in text:
            gaps.append("retired-undeclared:" + retired)
    if "consolidado" not in text:
        gaps.append("consolidation-missing")
    return gaps


class ContextEquivalenceControlTests(unittest.TestCase):
    def test_matrix_has_no_dangling_destination_trigger_or_control(self):
        gaps = matrix_gaps(table_rows(), SKILL.read_text(encoding="utf-8"), ROOT)
        self.assertEqual(gaps, [])

    def test_removed_rule_destination_is_detected(self):
        rows = [list(row) for row in table_rows()]
        rows[0][1] = "`SKILL.md` Objetivo removido pela mutacao"
        self.assertTrue(matrix_gaps(rows, SKILL.read_text(encoding="utf-8"), ROOT))

    def test_missing_destination_file_is_detected(self):
        rows = [list(row) for row in table_rows()]
        rows[0][1] = "`SKILL.md` Objetivo e Fechamento integral e `references/regra-inexistente.md`"
        gaps = matrix_gaps(rows, SKILL.read_text(encoding="utf-8"), ROOT)
        self.assertIn((rows[0][0], "destination-missing:references/regra-inexistente.md"), gaps)

    def test_state_artifact_inventory_is_complete(self):
        text = (ROOT / "references/composition-contract.md").read_text(encoding="utf-8")
        self.assertEqual(state_artifact_gaps(text), [])

    def test_removed_state_artifact_is_detected(self):
        text = (ROOT / "references/composition-contract.md").read_text(encoding="utf-8")
        mutated = text.replace("`controller-context.json`", "`contexto-removido.json`", 1)
        self.assertIn("controller-context.json", state_artifact_gaps(mutated))

    def test_omitted_gate_or_control_is_detected(self):
        rows = [list(row) for row in table_rows()]
        rows[0][3] = "sem controle executavel"
        self.assertTrue(matrix_gaps(rows, SKILL.read_text(encoding="utf-8"), ROOT))

if __name__ == "__main__":
    unittest.main()
