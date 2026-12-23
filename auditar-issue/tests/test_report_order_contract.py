import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


class ReportOrderContractTests(unittest.TestCase):
    def test_report_starts_with_result(self):
        text = (ROOT / "references" / "report-template.md").read_text(encoding="utf-8")
        first = next(line.strip() for line in text.splitlines() if line.strip())
        self.assertTrue(first.startswith("# RESULTADO:"), first)

    def test_skill_requires_result_before_any_preamble(self):
        text = (ROOT / "SKILL.md").read_text(encoding="utf-8")
        self.assertIn("A primeira informacao visivel deve ser o resultado", text)
        self.assertIn("# RESULTADO: APROVADA", text)
        self.assertIn("# RESULTADO: INCONCLUSIVA", text)
        self.assertIn("# RESULTADO: REPROVADA", text)
        self.assertIn("references/report-template.md", text)

    def test_conclusion_block_is_visible_right_after_result(self):
        text = (ROOT / "references" / "report-template.md").read_text(encoding="utf-8")
        lines = [line.strip() for line in text.splitlines() if line.strip()]
        self.assertTrue(lines[0].startswith("# RESULTADO:"), lines[0])
        block = lines[1:4]
        self.assertEqual(3, len(block), block)
        for linha, marcador in zip(block, ("**Conclusao:**", "**Motivo determinante:**", "**Libera merge/release:**"), strict=True):
            self.assertTrue(linha.startswith("> " + marcador), linha)
        cruas = text.splitlines()
        fim = cruas.index("> **Libera merge/release:** [SIM | NAO]")
        self.assertEqual("", cruas[fim + 1], "o bloco de conclusao precisa terminar em linha propria")
        self.assertTrue(cruas[fim + 2].startswith("**Validade:**"), cruas[fim + 2])

    def test_template_is_the_only_form_and_must_be_loaded_to_write_the_report(self):
        skill = (ROOT / "SKILL.md").read_text(encoding="utf-8")
        template = (ROOT / "references" / "report-template.md").read_text(encoding="utf-8")
        section = skill.split("## Padrao obrigatorio da resposta\n", 1)[1].split("\n## ", 1)[0]
        self.assertIn("Ao redigir o parecer, carregar obrigatoriamente", section)
        self.assertIn("references/report-template.md", section)
        self.assertIn("bloco de conclusao em destaque", section)
        self.assertIn("imediatamente abaixo", section)
        self.assertIn("antes dos metadados", section)
        self.assertIn("divergencia entre eles e defeito do parecer", section)
        self.assertNotIn("> **Conclusao:**", section)
        self.assertNotIn("> **Motivo determinante:**", section)
        self.assertNotIn("> **Libera merge/release:**", section)
        self.assertIn("**Validade:**", template)
        self.assertIn("**Triagem:** bloqueadores comprovados:", template)

    def test_classification_loads_canonical_triage_before_verdict(self):
        skill = (ROOT / "SKILL.md").read_text(encoding="utf-8")
        report = (ROOT / "references" / "report-template.md").read_text(encoding="utf-8")
        classifier = skill.split("### 6. Classificar\n", 1)[1].split("\n### ", 1)[0]
        trigger = "Antes de classificar o resultado, carregar obrigatoriamente"
        ref = "references/report-template.md#triagem-do-resultado"
        self.assertIn(trigger, classifier)
        self.assertIn(ref, classifier)
        self.assertLess(classifier.index(trigger), classifier.index("Parecer independente:"))
        triage = report.split("### Triagem do resultado\n", 1)[1].split("\n### ", 1)[0]
        for invariant in (
            "inclusive analise estatica conclusiva",
            "Hipoteses sem prova sao `riscos inferidos`, nao blockers",
            "so limitacao material: `INCONCLUSIVA`",
            "DNS ou bundle ausente no auditor nunca e falha do candidato",
        ):
            self.assertIn(invariant, triage)
        for invariant in (
            "bloqueador comprovado do candidato/entrega por evidencia independente exige `REPROVADA`",
            "descrever o cenario e a prova pendente",
            "registrar a limitacao em separado e manter merge bloqueado",
        ):
            self.assertIn(invariant, skill)

    def test_internal_approval_never_releases(self):
        text = (ROOT / "SKILL.md").read_text(encoding="utf-8")
        self.assertIn("Para `APROVADA INTERNAMENTE`, `INCONCLUSIVA` e `REPROVADA`, usar sempre `NAO`", text)

    def test_rejected_report_preserves_delivery_origin(self):
        skill = (ROOT / "SKILL.md").read_text(encoding="utf-8")
        report = (ROOT / "references" / "report-template.md").read_text(encoding="utf-8")
        direct = "@Entregar Issue implementar pendencias desta auditoria"
        self.assertIn(direct, skill)
        self.assertIn(direct, report)
        self.assertIn("delivery_origin=standalone-unknown", report)
        self.assertNotIn("Orquestrador", skill + report)
        self.assertIn("Nao exibir opcao em `APROVADA`", skill)
        self.assertIn("Omitir toda esta secao em `APROVADA`", report)


if __name__ == "__main__":
    unittest.main()
