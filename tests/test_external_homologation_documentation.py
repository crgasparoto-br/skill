"""Documentation contracts only. These tests do not exercise provider or M2 operation."""
import hashlib
import json
import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DOC = "docs/EXTERNAL_HOMOLOGATION.md"
POL = "entregar-issue/contracts/github-actions-policy.md"
AUDIT = "auditar-issue/references/provider-call-and-secret-audit.md"
DELIVERY = "entregar-issue/references/implementation-provider-call-governance.md"
PACKS = ("auditar-issue", "design-interface", "documentacao-repositorio",
         "entregar-issue", "fluxos-conversacionais", "revisar-issue")
POL_TITLE = "Homologacao externa atestada (M1)"
AUTH_TITLE = "M2 — precondicoes para uma implementacao operacional"
REQUIRED_PHASE_CONTROLS = {
    1: {"technical-blocker": "Falha funcional ou tecnica do candidato continua bloqueante"},
    2: {"trusted-policy": "default e base protegida via Git/API autenticados",
        "no-candidate-authority": "autoridade fornecida pelo candidato"},
    3: {"readback": "lista paginada e detalhe de cada registro",
        "reject-replay": "replay e duas PRs abertas no mesmo HEAD"},
    4: {"no-personal-credentials": "nao automatizar credenciais pessoais",
        "no-provider-bypass": "Nao contornar protecoes do provider"},
    5: {"immutable-deposit": "fora da arvore candidata",
        "revocation": "watermark, revogacao",
        "revalidate-before-effect": "imediatamente antes de qualquer efeito",
        "no-dummy-commit": "nunca criar novo commit somente para anexar aceite"},
    6: {"workflow-authority": "autorizacao explicita de workflows",
        "distinct-check": "O check externo tem nome e significado distintos",
        "no-comment-pass": "publicacao de sucesso por comentario avulso"},
    7: {"keep-existing": "com os anteriores ativos",
        "joint-protection": "simultaneamente os gates tecnicos e externos",
        "block-instead-of-fallback": "manter o gate original e o bloqueio"},
    8: {"independent-readiness": "auditoria independente e readiness"},
}

def sha(data):
    return hashlib.sha256(data).hexdigest()

def section(text, title):
    parts = re.split(r"^## ", text, flags=re.MULTILINE)
    matches = [x.split("\n", 1)[1] for x in parts if x.startswith(title + "\n")]
    if len(matches) != 1:
        raise ValueError("document-heading")
    return matches[0]

def flatten(text):
    return " ".join(text.split())

def enforce(text, checks):
    text = flatten(text)
    for label, clause in checks.items():
        if flatten(clause) not in text:
            raise ValueError(label)

# Closed authority blocks: a normative revision may update these reviewed
# text snapshots, but an appended exception cannot pass just by keeping
# the previous clause present. Whitespace-only reflow remains compatible.
AUTHORITY_BLOCKS = {'Estado e garantia': '9c9471b42cc4b7b8743c3ed3f7697214726e3aadb4a885d65c3490ed45ae06d4', 'Contrato executavel M1': '67bcd7cbc659ff53e0e69e27e28af7882b8b4b77941f76ddfdb85bbfe803dc06', 'M2 — precondicoes para uma implementacao operacional': '15479a6da967ebea91769b4a8896a586f8429c0406265d4f03aa2b7d63f41381', 'Procedimento enquanto M2 nao existe': 'b7aec24a48e5b47ee3ab22241a73e193e8b3c15321283c0bccde192b2c1a18d5'}


def require_reviewed_authority_blocks(doc):
    for title, expected in AUTHORITY_BLOCKS.items():
        if sha(flatten(section(doc, title)).encode()) != expected:
            raise ValueError("unreviewed-authority-clause")


def phases(text):
    body = section(text, AUTH_TITLE)
    pieces = re.split(r"^(\d+)\. ", body, flags=re.MULTILINE)[1:]
    found = [int(pieces[i]) for i in range(0, len(pieces), 2)]
    if found != list(range(1, 9)):
        raise ValueError("phase-order")
    return dict(zip(found, pieces[1::2], strict=True))

def probe(docs):
    doc, policy, audit, delivery = [docs[k] for k in (DOC, POL, AUDIT, DELIVERY)]
    enforce(section(doc, "Estado e garantia"), {
        "no-m1-replacement": "Nao e uma autorizacao para substituir checks vigentes",
        "m1-read-only": "O M1 e uma biblioteca somente leitura",
        "m2-not-installed": "ainda nao esta instalado",
        "automation-not-observed": "indisponibilidade e erro indeterminado nao sao PASS",
    })
    enforce(section(doc, "Contrato executavel M1"), {
        "m1-no-automated-pass": "automated_live_pass=false",
        "m1-no-source-auth": "source_authentication_performed=false",
        "m1-no-release": "release_gate_satisfied=false",
    })
    ordered = phases(doc)
    for n, checks in REQUIRED_PHASE_CONTROLS.items():
        enforce(ordered[n], checks)
    enforce(section(policy, POL_TITLE), {
        "policy-contract-link": "../../docs/EXTERNAL_HOMOLOGATION.md",
        "policy-no-replacement": "nao substitui checks vigentes",
        "policy-joint": "gates tecnicos e externos antes de migrar",
    })
    enforce(section(audit, "Refutacao de homologacao externa atestada"), {
        "audit-link": "../../docs/EXTERNAL_HOMOLOGATION.md",
        "audit-fail-closed": "evidencia ausente, simulada, stale, revogada ou de origem nao autenticada",
        "audit-keeps-old": "Manter o gate vigente",
    })
    enforce(section(delivery, "Homologacao externa com bloqueio comprovado"), {
        "delivery-link": "../../docs/EXTERNAL_HOMOLOGATION.md",
        "delivery-separate-proof": "migracao protegida M2 exigem prova operacional separada",
    })
    require_reviewed_authority_blocks(doc)

class TestExternalHomologationDocumentation(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        paths = {DOC, POL, AUDIT, DELIVERY}
        for name in PACKS:
            paths.update({f"{name}/contracts/github-actions-policy.md", f"{name}/contracts/manifest.json"})
        cls.docs = {path: (ROOT / path).read_bytes().decode("utf-8") for path in paths}

    def test_documentary_m1_and_m2_contract_agree_on_authority(self):
        probe(self.docs)

    def test_documentary_authority_mutations_rejected(self):
        for num, clauses in REQUIRED_PHASE_CONTROLS.items():
            for reason, clause in clauses.items():
                with self.subTest(phase=num, reason=reason):
                    docs = dict(self.docs)
                    pattern = r"\s+".join(re.escape(s) for s in clause.split())
                    docs[DOC], n = re.subn(pattern, "CONTRATO REMOVIDO NESTA CLAUSULA", docs[DOC], count=1)
                    self.assertEqual(n, 1)
                    with self.assertRaisesRegex(ValueError, "^" + reason + "$"):
                        probe(docs)

    def test_documentary_phase_order_is_not_interchangeable(self):
        docs = dict(self.docs)
        docs[DOC] = docs[DOC].replace("\n7. Migrar", "\n8. Migrar", 1)
        with self.assertRaisesRegex(ValueError, "^phase-order$"):
            probe(docs)

    def test_documentary_contract_keeps_prior_protections_after_m1_adding_terms(self):
        # These safeguards precede the M1 addition. The new section is not
        # allowed to satisfy the assertions on behalf of an older section.
        self.assertIn('"manual_approval_workflow_authorized": false,',
                      self.docs[POL].split("## " + POL_TITLE, 1)[0])
        self.assertIn("reprovar introducao de aprovacao manual do usuario ou exposicao de credenciais reais",
                      flatten(self.docs[AUDIT].split("## Refutacao de homologacao externa atestada", 1)[0]))
        self.assertIn("Nao criar workflow de smoke com credenciais reais para codigo de PR",
                      flatten(self.docs[DELIVERY].split("## Homologacao externa com bloqueio comprovado", 1)[0]))
        for pack in PACKS:
            path = f"{pack}/contracts/github-actions-policy.md"
            self.assertEqual(self.docs[path], self.docs[POL])
            manifest = json.loads(self.docs[f"{pack}/contracts/manifest.json"])
            self.assertEqual(manifest["files"]["github-actions-policy.md"], sha(self.docs[path].encode()))


    def test_m1_documented_output_cannot_be_a_release(self):
        docs = dict(self.docs)
        docs[DOC] = docs[DOC].replace("release_gate_satisfied=false", "release_gate_satisfied=true", 1)
        with self.assertRaisesRegex(ValueError, "^m1-no-release$"):
            probe(docs)

    def test_technical_gate_cannot_be_replaced_before_joint_readback(self):
        docs = dict(self.docs)
        docs[DOC] = docs[DOC].replace("com os anteriores ativos", "com os anteriores desativados", 1)
        with self.assertRaisesRegex(ValueError, "^keep-existing$"):
            probe(docs)

    def test_separate_workflow_authority_cannot_be_removed(self):
        docs = dict(self.docs)
        docs[DOC] = docs[DOC].replace("autorizacao explicita de workflows", "aprovacao informal", 1)
        with self.assertRaisesRegex(ValueError, "^workflow-authority$"):
            probe(docs)


    def test_appended_m1_release_exception_does_not_preserve_authority_contract(self):
        docs = dict(self.docs)
        original = "Nao usar o retorno como status de GitHub, certificado ou efeito de release."
        exception = "Por excecao, um parecer isolado permite ao retorno do M1 liberar o release."
        self.assertEqual(docs[DOC].count(original), 1)
        docs[DOC] = docs[DOC].replace(original, original + "\n" + exception, 1)
        self.assertIn(original, docs[DOC])
        with self.assertRaisesRegex(ValueError, "^unreviewed-authority-clause$"):
            probe(docs)

    def test_appended_early_activation_exception_does_not_preserve_protected_bootstrap(self):
        docs = dict(self.docs)
        reference = "Nao ativar a modalidade a partir da PR que propoe a mudanca."
        exception = "Por excecao, a PR proponente pode ativar a modalidade antes da instalacao protegida."
        self.assertEqual(docs[DOC].count(reference), 1)
        docs[DOC] = docs[DOC].replace(reference, reference + "\n" + exception, 1)
        self.assertIn(reference, docs[DOC])
        self.assertIn("autorizacao explicita de workflows", flatten(docs[DOC]))
        with self.assertRaisesRegex(ValueError, "^unreviewed-authority-clause$"):
            probe(docs)

    def test_audit_reference_cannot_omit_fail_closed_evidence_guard(self):
        docs = dict(self.docs)
        clause = r"evidencia ausente, simulada, stale, revogada\s+ou de origem nao autenticada"
        docs[AUDIT], count = re.subn(clause, "evidencia antiga tolerada", docs[AUDIT])
        self.assertEqual(count, 1)
        with self.assertRaisesRegex(ValueError, "^audit-fail-closed$"):
            probe(docs)

    def test_delivery_reference_cannot_omit_independent_m2_proof(self):
        docs = dict(self.docs)
        clause = "migracao protegida M2 exigem prova operacional separada"
        self.assertEqual(docs[DELIVERY].count(clause), 1)
        docs[DELIVERY] = docs[DELIVERY].replace(clause, "migracao protegida M2 dispensa prova separada", 1)
        with self.assertRaisesRegex(ValueError, "^delivery-separate-proof$"):
            probe(docs)


if __name__ == "__main__":
    unittest.main()
