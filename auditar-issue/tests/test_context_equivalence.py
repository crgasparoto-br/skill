from __future__ import annotations

import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
MATRIX = ROOT / "references/context-equivalence.md"
ROW = re.compile(r"^\|(?!\s*---)(.+)\|\s*$")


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


def exists(root, token):
    return (root / token).exists() or (root / "references" / token).exists() or (root / "tests" / token).exists()


def matrix_gaps(rows, root):
    gaps = []
    for row in rows:
        source, destination, _trigger, control = row
        if not all(cell.strip() for cell in row):
            gaps.append((source, "empty-cell"))
            continue
        if not re.search(r"SKILL\.md|protocolo|`[^`]+\.(md|json|py)`", destination):
            gaps.append((source, "destination-without-anchor"))
        tokens = re.findall(r"`([^`]+)`", destination)
        for token in tokens:
            if token.endswith((".md", ".json", ".py")) and not exists(root, token):
                gaps.append((source, "destination-missing:" + token))
        if re.search(r"\b(tbd|todo|pendente|a definir|sem controle|n/?a)\b", control, re.IGNORECASE):
            gaps.append((source, "control-placeholder"))
        for test_file in re.findall(r"(test_\w+\.py)::", control):
            if not any((root / base / test_file).exists() for base in ("tests", "scripts", ".")):
                gaps.append((source, "control-test-missing:" + test_file))
    return gaps


class AuditContextEquivalenceTests(unittest.TestCase):
    def test_matrix_has_no_dangling_destination_or_control(self):
        rows = table_rows()
        self.assertGreaterEqual(len(rows), 40)
        self.assertEqual(matrix_gaps(rows, ROOT), [])

    def test_removed_destination_is_detected(self):
        rows = [list(row) for row in table_rows()]
        rows[0][1] = "`references/regra-inexistente.md`"
        self.assertIn((rows[0][0], "destination-missing:references/regra-inexistente.md"), matrix_gaps(rows, ROOT))
        rows[0][1] = ""
        self.assertIn((rows[0][0], "empty-cell"), matrix_gaps(rows, ROOT))

    def test_omitted_control_is_detected(self):
        rows = [list(row) for row in table_rows()]
        rows[0][3] = "TBD"
        self.assertIn((rows[0][0], "control-placeholder"), matrix_gaps(rows, ROOT))


if __name__ == "__main__":
    unittest.main()
