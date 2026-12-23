#!/usr/bin/env python3
"""Valida a política de higiene global, a varredura e o contrato do relatório.

O validador é a parte obrigatória da sequência: ele não julga a dívida do repositório, ele garante
que a política não pode mentir. As regras que fazem esse trabalho:

1. a política é conferida campo a campo, com reprovação controlada, sem exceção e sem aprovação
   silenciosa quando falta a biblioteca de schema;
2. limiar exigido pela classe precisa estar declarado: campo ausente não cai em default escondido no
   código, porque limiar que não está na política não está sob revisão;
3. exclusão de caminho é declaração com motivo escrito e aparece no relatório, porque escopo que
   encolhe em silêncio é indistinguível de aprovação;
4. a varredura roda de verdade, offline, e a mesma árvore precisa produzir o mesmo relatório;
5. classe `gated` não pode ter achado aberto, e classe `reported` precisa ter contagem igual à linha
   de base declarada — nem acima, porque isso é dívida nova, nem abaixo, porque linha de base folgada
   esconde o que já foi corrigido e deixa de medir;
6. classe `reported` não aceita exceção item a item: a dívida dela é agregada, e a catraca é a
   história de linha de base declarada na política, onde crescer exige entrada nova com motivo;
7. arquivo não analisado e exceção órfã reprovam, nos dois sentidos: permissão sem arquivo e arquivo
   sem permissão;
8. o relatório é conferido contra o schema em memória, sem escrever nada na árvore varrida.

A validação é somente leitura: ela não cria, não altera e não remove arquivo na raiz analisada.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
from pathlib import Path, PurePosixPath

# O validador não escreve na árvore analisada, e bytecode de módulo importado é escrita: sem isto, a
# própria execução deixaria `__pycache__` dentro da raiz que ela afirma não alterar.
sys.dont_write_bytecode = True

try:
    from .hygiene_scan import (
        CLASSES,
        DEFAULT_POLICY,
        REQUIRED_CLASS_KEYS,
        HygieneError,
        build_report,
        declared_exclusions,
        load_policy,
        missing_class_keys,
        report_contract_errors,
    )
except ImportError:  # pragma: no cover - execucao direta do script
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "scripts"))
    from hygiene_scan import (
        CLASSES,
        DEFAULT_POLICY,
        REQUIRED_CLASS_KEYS,
        HygieneError,
        build_report,
        declared_exclusions,
        load_policy,
        missing_class_keys,
        report_contract_errors,
    )

SKILL_ROOT = Path(__file__).resolve().parents[1]
SCHEMA = SKILL_ROOT / "schemas" / "hygiene-report.schema.json"
MIN_REASON_CHARS = 40
MIN_REASON_WORDS = 6
MIN_DISTINCT_CHARS = 12
CLASS_STATES = ("gated", "reported")
COMMON_CLASS_KEYS = ("state", "limits")
EXTRA_CLASS_KEYS = {
    "duplication": ("min_body_lines",),
    "complexity": ("max_complexity",),
    "unused-dependency": ("manifest_patterns",),
}
# Chaves específicas validadas por nome, e não por tipo: entram aqui para que a lista de chaves
# conhecidas de cada classe seja uma só, usada tanto pela exigência quanto pela recusa de chave
# desconhecida, e para que a lista não divirja do que a validação de fato lê.
# Chaves de decisão por classe, montadas a partir da mesma tabela que o produtor exige: chave de outra
# classe na classe errada é decisão declarada que ninguém mede, e passaria em silêncio.
CLASS_DECISION_KEYS = {
    # Toda classe pode ser declarada como medida, e medir exige linha de base: as chaves da catraca não
    # podem existir só na classe de complexidade, senão a mesma decisão seria recusada como desconhecida.
    **{
        name: (*keys, "state", "limits", "baseline", "baseline_history")
        for name, keys in REQUIRED_CLASS_KEYS.items()
    },
}
INT_KEYS = ("min_body_lines", "max_complexity", "baseline")
BOOL_KEYS = ("exclude_declared_copies", "exclude_tests", "package_init_is_entry")
LIST_KEYS = ("tool_dependencies", "manifest_patterns")
DICT_KEYS = ("import_name_map",)


def reason_problem(reason: object) -> str | None:
    """Justificativa escrita: extensão, palavras e variedade.

    O gate confere forma, não veracidade — quem julga o mérito é a revisão. Ainda assim, texto curto,
    palavra única repetida e preenchimento de baixa variedade são recusados, porque nenhum deles é
    justificativa escrita, e aceitá-los esvaziaria a exigência.
    """
    if not isinstance(reason, str):
        return "precisa ser texto"
    stripped = reason.strip()
    if len(stripped) < MIN_REASON_CHARS:
        return f"precisa de pelo menos {MIN_REASON_CHARS} caracteres"
    words = [word for word in stripped.split() if any(character.isalpha() for character in word)]
    if len(words) < MIN_REASON_WORDS:
        return f"precisa de pelo menos {MIN_REASON_WORDS} palavras"
    if len({character.lower() for character in stripped if not character.isspace()}) < MIN_DISTINCT_CHARS:
        return "precisa de texto com variedade, e nao de preenchimento repetido"
    return None


def _matches(value: object, expected: type) -> bool:
    """Tipo esperado: inteiro não aceita booleano, lista e mapa exigem conteúdo de texto."""
    if expected is int:
        return isinstance(value, int) and not isinstance(value, bool)
    if expected is list:
        return isinstance(value, list) and all(isinstance(item, str) for item in value)
    if expected is dict:
        return isinstance(value, dict) and all(isinstance(item, str) for item in value.values())
    return isinstance(value, expected)


def _typed_errors(entries: dict, name: str, keys: tuple[str, ...], expected: type, label: str) -> list[str]:
    """Confere tipo de campo opcional, sem confundir booleano com inteiro em Python."""
    return [
        f"politica: classes.{name}.{key} precisa ser {label}"
        for key in keys
        if key in entries and not _matches(entries[key], expected)
    ]


def _history_errors(name: str, entry: dict) -> list[str]:
    """Catraca declarada: a linha de base precisa ser o último valor da história registrada.

    Crescer exige entrada nova com motivo escrito, e diminuir é sempre permitido. A história é a
    única forma de crescimento verificável sem depender do histórico do Git, que o clone raso do CI
    não garante.
    """
    history = entry.get("baseline_history")
    if not isinstance(history, list) or not history:
        return [f"politica: classes.{name}.baseline_history precisa declarar a historia da linha de base"]
    errors: list[str] = []
    values: list[int] = []
    for index, item in enumerate(history):
        if not isinstance(item, dict):
            errors.append(f"politica: classes.{name}.baseline_history[{index}] precisa ser objeto")
            continue
        value = item.get("value")
        if not isinstance(value, int) or isinstance(value, bool):
            errors.append(f"politica: classes.{name}.baseline_history[{index}].value precisa ser inteiro")
            continue
        if value < 0:
            # Contagem negativa não é contagem: a linha de base negativa faria o gate medir contra um
            # alvo impossível e o produtor publicar evidência que o gate recusa.
            errors.append(f"politica: classes.{name}.baseline_history[{index}].value nao pode ser negativo")
            continue
        # Toda medição da linha de base precisa de motivo escrito, inclusive a primeira: a história é a
        # evidência da medição, e valor sem motivo não é conferível por quem audita.
        problem = reason_problem(item.get("reason"))
        if problem is not None:
            errors.append(f"politica: classes.{name}.baseline_history[{index}].reason {problem}")
        values.append(value)
    if values and entry.get("baseline") != values[-1]:
        errors.append(
            f"politica: classes.{name}.baseline precisa ser o ultimo valor da historia declarada"
        )
    return errors


def _class_threshold_errors(name: str, entry: dict) -> list[str]:
    """Limiar específico: duplicação precisa de dois corpos, complexidade de duas rotas."""
    errors: list[str] = []
    minimum = entry.get("min_body_lines")
    if name == "duplication" and isinstance(minimum, int) and minimum < 2:
        errors.append("politica: classes.duplication.min_body_lines precisa ser >= 2")
    baseline = entry.get("baseline")
    if isinstance(baseline, int) and not isinstance(baseline, bool) and baseline < 0:
        errors.append(f"politica: classes.{name}.baseline nao pode ser negativo")
    ceiling = entry.get("max_complexity")
    if name == "complexity" and isinstance(ceiling, int) and ceiling < 2:
        errors.append("politica: classes.complexity.max_complexity precisa ser >= 2")
    # A catraca vale para toda classe medida, e não só para complexidade: classe declarada como medida
    # sem linha de base seria medida contra alvo que ninguém declarou, e a varredura publicaria o
    # relatório antes de o gate reprovar a contagem.
    if entry.get("state") == "reported":
        errors.extend(_history_errors(name, entry))
    elif "baseline" in entry or "baseline_history" in entry:
        # Historia de linha de base é declaração de linha de base: aceitá-la em classe controlada
        # deixaria a mesma decisão entrar por outra chave, sem que ninguém a medisse.
        errors.append(f"politica: classe {entry.get('state')} nao pode declarar baseline")
    return errors


SUPPRESSOR_KEYS = ("entry_points", "ignore_names")


def _manifest_pattern_errors(name: str, entry: dict) -> list[str]:
    """Escopo de manifest declarado: vazio não mede nada e caminho é escopo parcial disfarçado.

    Conjunto de manifestos no código seria escopo escondido, e escopo vazio faria a classe parecer
    aprovada sem ter lido declaração nenhuma. O padrão casa com o nome do arquivo, em qualquer
    diretório: padrão com separador de caminho mediria um diretório só, sem dizer isso.
    """
    patterns = entry.get("manifest_patterns")
    if not isinstance(patterns, list):
        return []
    errors: list[str] = []
    if not patterns:
        errors.append(f"politica: classes.{name}.manifest_patterns nao pode ser vazio")
    for index, pattern in enumerate(patterns):
        if not isinstance(pattern, str) or not pattern:
            errors.append(f"politica: classes.{name}.manifest_patterns[{index}] precisa ser texto")
        elif "/" in pattern:
            errors.append(
                f"politica: classes.{name}.manifest_patterns[{index}] precisa ser padrao de nome de "
                "arquivo, sem separador de caminho"
            )
    return errors


def _suppressor_errors(name: str, entry: dict) -> list[str]:
    """Supressor declarativo precisa dizer o que silencia e por quê.

    Lista de texto solto esconde nome ou caminho arbitrário sem motivo: a decisão continua explícita na
    política, mas sem auditabilidade. Cada entrada declara `name` e `reason` escritos.
    """
    errors: list[str] = []
    for key in SUPPRESSOR_KEYS:
        if key not in entry:
            continue
        entries = entry.get(key)
        if not isinstance(entries, list):
            # Tipo errado não é ausência: declarar supressor como texto ou objeto parece silenciar
            # achado e não silencia nada, e o que parece e não é precisa reprovar.
            errors.append(f"politica: classes.{name}.{key} precisa ser lista de objetos com name e reason")
            continue
        for index, item in enumerate(entries):
            label = f"classes.{name}.{key}[{index}]"
            if not isinstance(item, dict):
                errors.append(f"politica: {label} precisa ser objeto com name e reason")
                continue
            declared = item.get("name")
            if not isinstance(declared, str) or not declared:
                errors.append(f"politica: {label}.name precisa ser texto")
            problem = reason_problem(item.get("reason"))
            if problem is not None:
                errors.append(f"politica: {label}.reason {problem}")
    return errors


def _class_errors(name: str, entry: object) -> list[str]:
    if not isinstance(entry, dict):
        return [f"politica: classes.{name} precisa ser objeto"]
    required = COMMON_CLASS_KEYS + EXTRA_CLASS_KEYS.get(name, ())
    errors = [f"politica: classes.{name}.{key} ausente" for key in required if key not in entry]
    if entry.get("state") not in CLASS_STATES:
        errors.append(f"politica: classes.{name}.state precisa estar em {list(CLASS_STATES)}")
    problem = reason_problem(entry.get("limits"))
    if problem is not None:
        errors.append(f"politica: classes.{name}.limits {problem}: precisa declarar o que a classe nao ve")
    errors.extend(_typed_errors(entry, name, INT_KEYS, int, "inteiro"))
    errors.extend(_typed_errors(entry, name, BOOL_KEYS, bool, "booleano"))
    errors.extend(_typed_errors(entry, name, LIST_KEYS, list, "lista de texto"))
    errors.extend(_typed_errors(entry, name, DICT_KEYS, dict, "mapeamento de texto para texto"))
    errors.extend(_class_threshold_errors(name, entry))
    errors.extend(_suppressor_errors(name, entry))
    errors.extend(_manifest_pattern_errors(name, entry))
    errors.extend(_unknown_class_key_errors(name, entry))
    return errors


def _unknown_class_key_errors(name: str, entry: dict) -> list[str]:
    """Chave desconhecida dentro da classe é erro, e não anotação ignorada.

    Chave escrita com nome parecido, como `accepted` dentro da classe, seria lida como decisão declarada
    por quem escreve e ignorada por quem mede: a política mentiria sem que ninguém percebesse.
    """
    allowed = set(CLASS_DECISION_KEYS.get(name, COMMON_CLASS_KEYS))
    return [
        f"politica: classes.{name}.{key} nao e chave de decisao conhecida"
        for key in sorted(set(entry) - allowed)
    ]


def _path_text_problem(value: str) -> str | None:
    """Caminho declarado precisa ser texto simples.

    NUL e quebra de linha não são caminho: `Path.resolve()` levanta exceção não controlada sobre eles, e
    política inválida precisa reprovar, não derrubar o validador.
    """
    for character, label in (("\x00", "NUL"), ("\n", "quebra de linha"), ("\r", "retorno de carro")):
        if character in value:
            return f"nao pode conter {label}"
    return None


def _exclude_dir_errors(scope: object) -> list[str]:
    """Diretório excluído precisa ser nome de diretório relativo dentro da raiz.

    `.` e caminho absoluto esvaziariam o conjunto analisado por declaração, e escopo vazio declarado
    como se fosse medição é a forma mais barata de esconder dívida.
    """
    if not isinstance(scope, dict):
        # `scope` fora do tipo já reprova por si; sem esta guarda, o gate morreria com exceção crua em
        # vez de reprovar a política, e o mesmo caminho é usado pela varredura e pelo gerador.
        return []
    declared = scope.get("exclude_dirs")
    if not isinstance(declared, list):
        return []
    errors: list[str] = []
    for index, entry in enumerate(declared):
        if not isinstance(entry, str) or not entry:
            errors.append(f"politica: scope.exclude_dirs[{index}] precisa ser texto")
            continue
        problem = _path_text_problem(entry)
        if problem is not None:
            errors.append(f"politica: scope.exclude_dirs[{index}] {problem}")
            continue
        if entry in {".", ".."} or Path(entry).is_absolute():
            errors.append(
                f"politica: scope.exclude_dirs[{index}] precisa ser diretorio relativo dentro da raiz"
            )
            continue
        parts = PurePosixPath(entry).parts
        if (
            entry != PurePosixPath(entry).as_posix()
            or not parts
            or any(part in {".", ".."} for part in parts)
        ):
            # `a/../vendor`, `a/./vendor` e `a//vendor` não são o diretório pretendido: a comparação de
            # escopo usa os componentes declarados, então forma não canônica exclui outra coisa.
            errors.append(
                f"politica: scope.exclude_dirs[{index}] precisa ser diretorio canonico, sem `.`, "
                "`..`, barra duplicada nem barra final"
            )
    return errors


def _scope_errors_with_dirs(scope: dict) -> list[str]:
    """Erros de escopo, incluindo a forma declarada de diretório excluído."""
    return [*_scope_errors(scope), *_exclude_dir_errors(scope)]


def _scope_errors(scope: object) -> list[str]:
    if not isinstance(scope, dict):
        return ["politica: scope precisa ser objeto"]
    errors: list[str] = []
    for key in ("include_suffixes", "exclude_dirs"):
        value = scope.get(key)
        if not isinstance(value, list) or any(not isinstance(item, str) for item in value):
            errors.append(f"politica: scope.{key} precisa ser lista de texto")
    if isinstance(scope.get("include_suffixes"), list) and not scope["include_suffixes"]:
        errors.append("politica: scope.include_suffixes nao pode ser vazio")
    corpus = scope.get("corpus_suffixes")
    if not isinstance(corpus, list) or not corpus:
        errors.append("politica: scope.corpus_suffixes nao pode ser vazio")
    elif any(not isinstance(suffix, str) or not suffix.startswith(".") for suffix in corpus):
        errors.append("politica: scope.corpus_suffixes precisa ser lista de sufixos iniciados por ponto")
    exclusions = scope.get("exclude_paths")
    if not isinstance(exclusions, list):
        return [*errors, "politica: scope.exclude_paths precisa ser lista"]
    for index, entry in enumerate(exclusions):
        if not isinstance(entry, dict):
            errors.append(f"politica: scope.exclude_paths[{index}] precisa ser objeto com path e reason")
            continue
        declared_path = entry.get("path")
        if not isinstance(declared_path, str) or not declared_path:
            errors.append(f"politica: scope.exclude_paths[{index}].path precisa ser texto")
        elif _path_text_problem(declared_path) is not None:
            errors.append(
                f"politica: scope.exclude_paths[{index}].path {_path_text_problem(declared_path)}"
            )
        elif Path(declared_path).is_absolute() or ".." in Path(declared_path).parts:
            # Exclusao que sai da raiz nao exclusao de caminho da arvore auditada: ela aparentaria
            # excluir algo do repositorio sem sair dele.
            errors.append(
                f"politica: scope.exclude_paths[{index}].path precisa ser caminho relativo dentro da raiz"
            )
        elif PurePosixPath(declared_path).as_posix() != declared_path:
            # `./x.py` e `a//b.py` apontam para o mesmo arquivo, mas nao casam com a comparacao do
            # escopo: o relatorio declararia uma exclusao que nao aconteceu.
            errors.append(
                f"politica: scope.exclude_paths[{index}].path precisa ser caminho canonico, sem prefixo nem repeticao"
            )
        problem = reason_problem(entry.get("reason"))
        if problem is not None:
            errors.append(f"politica: scope.exclude_paths[{index}].reason {problem}")
    return errors


def _declaration_errors(policy: dict) -> list[str]:
    """Decisão de escopo e de exceção é declarada, nunca assumida por default no código.

    Campo ausente vira default silencioso na varredura, e a política deixaria de ser a única fonte de
    escopo e de exceção: excluir cópia declarada ou diretório de teste sem dizer isso na política é
    cobertura falsa sem erro.
    """
    errors: list[str] = []
    classes = policy.get("classes") if isinstance(policy.get("classes"), dict) else {}
    for name in sorted(CLASSES):
        if not isinstance(classes.get(name), dict):
            errors.append(f"politica: classes.{name} precisa ser objeto")
    missing = missing_class_keys(policy)
    if missing:
        errors.append("politica: classes sem chave de decisao declarada: " + ", ".join(missing))
    return errors


def _identity_errors(policy: dict) -> list[str]:
    errors: list[str] = []
    version = policy.get("schema_version")
    if not isinstance(version, int) or isinstance(version, bool) or version != 1:
        # `1.0 == 1` em Python: aceitar float deixaria uma política fora do contrato passar como se
        # fosse a versão declarada, e a política é a única fonte de decisão.
        errors.append("politica: schema_version precisa ser o inteiro 1")
    if policy.get("system") != "hygiene-policy":
        errors.append("politica: system precisa ser 'hygiene-policy'")
    problem = reason_problem(policy.get("description"))
    if problem is not None:
        errors.append(f"politica: description {problem}")
    return errors


IDENTITY_RE = re.compile(r"[a-z][a-z-]*:[0-9a-f]{16}")


def _justified_error(
    index: int, entry: object, label: str, declared_class: set[str] | None = None
) -> list[str]:
    """Exceção e cobertura declarada precisam de justificativa escrita, nunca texto vazio."""
    if not isinstance(entry, dict):
        return [f"politica: {label}[{index}] precisa ser objeto"]
    field = "id" if label == "accepted" else "path"
    value = entry.get(field)
    if not isinstance(value, str) or not value:
        return [f"politica: {label}[{index}].{field} precisa ser texto"]
    errors: list[str] = []
    if field == "id" and not IDENTITY_RE.fullmatch(value):
        # A identidade da exceção é a do relatório: texto arbitrário não corresponde a achado nenhum, e
        # aceitá-lo deixaria a política declarar exceção que não pode ser conferida.
        return [
            f"politica: {label}[{index}].id precisa ser identidade de achado no formato "
            "classe:16 digitos hexadecimais"
        ]
    if field == "id" and declared_class and value.split(":")[0] not in declared_class:
        # Classe fora do contrato não é identidade de achado: aceitá-la deixaria declarar exceção para
        # classe que a política não mede, e a coerência com o achado não poderia ser conferida.
        return [
            f"politica: {label}[{index}].id precisa pertencer a uma classe declarada na politica"
        ]
    if field == "path":
        if any(character in value for character in ("\x00", "\n", "\r")):
            # NUL e quebra de linha não são caminho: `Path.resolve()` levanta exceção não controlada, e
            # política inválida precisa reprovar, não derrubar o validador.
            return [f"politica: {label}[{index}].path precisa ser caminho de texto simples"]
        declared_path = Path(value)
        if declared_path.is_absolute() or ".." in declared_path.parts:
            # Caminho absoluto aqui permitiria declarar cobertura de fora da arvore, e o relatorio deixaria
            # de ser comparavel entre raizes equivalentes.
            errors.append(
                f"politica: {label}[{index}].path precisa ser caminho relativo dentro da raiz"
            )
        elif PurePosixPath(value).as_posix() != value:
            errors.append(
                f"politica: {label}[{index}].path precisa ser caminho canonico, sem prefixo nem repeticao"
            )
    problem = reason_problem(entry.get("reason"))
    if problem is not None:
        errors.append(f"politica: {label}[{index}].reason {problem}")
    return errors


def _declared_errors(policy: dict) -> list[str]:
    errors: list[str] = []
    declared_class = set(policy.get("classes") or {})
    measured = {
        name
        for name, config in (policy.get("classes") or {}).items()
        if isinstance(config, dict) and config.get("state") == "reported"
    }
    for label in ("accepted", "not_analyzed_allowed"):
        entries = policy.get(label)
        if not isinstance(entries, list):
            errors.append(f"politica: {label} precisa ser lista")
            continue
        for index, entry in enumerate(entries):
            errors.extend(_justified_error(index, entry, label, declared_class))
            if label == "accepted" and isinstance(entry, dict):
                identity = str(entry.get("id") or "")
                class_name = identity.split(":", 1)[0]
                if class_name in measured:
                    errors.append(
                        f"politica: accepted[{index}] pertence a classe medida contra linha de base "
                        f"({class_name}); a divida agregada se ajusta pela linha de base, nao por excecao"
                    )
        if label == "accepted":
            identities = [
                entry.get("id")
                for entry in entries
                if isinstance(entry, dict) and isinstance(entry.get("id"), str)
            ]
            if len(identities) != len(set(identities)):
                errors.append("politica: accepted tem identidade repetida")
    return errors


def policy_errors(policy: object) -> list[str]:
    """Forma da política: cada campo conferido, nenhuma reprovação por exceção."""
    if not isinstance(policy, dict):
        return ["politica precisa ser objeto"]
    errors = _identity_errors(policy)
    errors.extend(_scope_errors_with_dirs(policy.get("scope")))
    classes = policy.get("classes")
    if not isinstance(classes, dict):
        return [*errors, "politica: classes precisa ser objeto"]
    declared = set(classes)
    errors.extend(f"politica: classe ausente: {name}" for name in sorted(set(CLASSES) - declared))
    errors.extend(f"politica: classe desconhecida: {name}" for name in sorted(declared - set(CLASSES)))
    for name in sorted(declared & set(CLASSES)):
        errors.extend(_class_errors(name, classes[name]))
    errors.extend(_declaration_errors(policy))
    errors.extend(_declared_errors(policy))
    return errors


def _class_shape_errors(entry: dict) -> list[str]:
    """Coerência interna da classe, sem veredito de dívida: contagem por estado e estado declarado."""
    name = entry.get("name")
    members = entry.get("findings") if isinstance(entry.get("findings"), list) else []
    opened = sum(1 for finding in members if finding.get("state") == "open")
    accepted = sum(1 for finding in members if finding.get("state") == "accepted")
    errors: list[str] = []
    if entry.get("open") != opened or entry.get("accepted") != accepted:
        errors.append(f"{name}: contagem por estado nao corresponde aos achados da classe")
    return errors


def _class_coverage_errors(entry: dict, config: dict) -> list[str]:
    name = entry.get("name")
    members = entry.get("findings") if isinstance(entry.get("findings"), list) else []
    opened = sum(1 for finding in members if finding.get("state") == "open")
    accepted = sum(1 for finding in members if finding.get("state") == "accepted")
    errors: list[str] = []
    if entry.get("open") != opened or entry.get("accepted") != accepted:
        errors.append(f"{name}: contagem por estado nao corresponde aos achados da classe")
    state = config.get("state")
    if state == "gated" and opened:
        errors.append(f"{name}: {opened} achado(s) aberto(s) sem excecao declarada")
    if state == "reported":
        baseline = config.get("baseline")
        if opened != baseline:
            direction = "acima" if (opened or 0) > (baseline or 0) else "abaixo"
            errors.append(
                f"{name}: contagem aberta {opened} {direction} da linha de base {baseline}; "
                "a linha de base precisa refletir a contagem real"
            )
        if accepted:
            errors.append(f"{name}: classe medida contra linha de base nao aceita excecao item a item")
    if not state:
        errors.append(f"{name}: classe sem estado declarado")
    return errors


def coverage_errors(root: Path, report: dict, policy: dict, enforce_policy: bool = True) -> list[str]:
    """Estado de cada classe, exclusões declaradas e cobertura do que não foi analisado.

    `enforce_policy=False` devolve apenas a coerência entre relatório, política e árvore, sem o veredito
    de dívida aberta: quem descreve a dívida em work item precisa da coerência, e não da aprovação.
    """
    errors: list[str] = []
    if not report.get("analyzed"):
        errors.append("cobertura: nenhum arquivo analisado; escopo vazio nao e arvore limpa")
    declared = declared_exclusions(policy)
    for path in sorted(declared):
        try:
            candidate = (root / path).resolve()
        except (OSError, RuntimeError, ValueError):
            errors.append(f"cobertura: caminho declarado nao pode ser resolvido ({path})")
            continue
        if not candidate.is_relative_to(root.resolve()) or not candidate.is_file():
            errors.append(f"cobertura: exclusao declarada sem arquivo correspondente: {path}")
    reported_excluded = {
        entry.get("path") for entry in report.get("excluded", []) if isinstance(entry, dict)
    }
    for path in sorted(set(declared) - reported_excluded):
        errors.append(f"cobertura: exclusao declarada ausente do relatorio: {path}")
    allowed = {
        entry["path"]
        for entry in policy.get("not_analyzed_allowed", [])
        if isinstance(entry, dict) and isinstance(entry.get("path"), str)
    }
    missing = {entry.get("path") for entry in report.get("not_analyzed", [])}
    for path in sorted(missing - allowed):
        errors.append(f"cobertura: arquivo nao analisado e nao declarado na politica: {path}")
    for path in sorted(allowed - missing):
        errors.append(f"cobertura: permissao declarada sem arquivo nao analisado correspondente: {path}")
    classes = report.get("classes") if isinstance(report.get("classes"), list) else []
    names = sorted(entry.get("name") for entry in classes if isinstance(entry, dict))
    if names != sorted(CLASSES):
        errors.append("cobertura: relatorio precisa de exatamente uma entrada por classe")
    for entry in classes:
        if isinstance(entry, dict):
            if enforce_policy:
                errors.extend(_class_coverage_errors(entry, policy["classes"].get(entry.get("name"), {})))
            else:
                errors.extend(_class_shape_errors(entry))
    summary = report.get("summary") if isinstance(report.get("summary"), dict) else {}
    totals = {
        state: sum(
            1
            for entry in classes
            for finding in entry.get("findings", [])
            if finding.get("state") == state
        )
        for state in ("open", "accepted")
    }
    for state, total in totals.items():
        if summary.get(state) != total:
            errors.append(f"cobertura: resumo de {state} nao corresponde aos achados do relatorio")
    if summary.get("not_analyzed") != len(report.get("not_analyzed", [])):
        errors.append("cobertura: resumo de nao analisados nao corresponde ao relatorio")
    return errors


def determinism_errors(root: Path, policy: dict, first: dict) -> list[str]:
    """A mesma árvore e a mesma política precisam produzir o mesmo relatório."""
    again, problems = build_report(root, policy)
    if problems:
        return [f"varredura: {problem}" for problem in problems]
    if json.dumps(again, sort_keys=True) != json.dumps(first, sort_keys=True):
        return ["varredura: duas execucoes produziram relatorios diferentes"]
    return []


def float_errors(document: object, path: str = "") -> list[str]:
    """Valor decimal no relatório, recusado como inteiro fora do contrato.

    `jsonschema` aceita `1.0` para `type: integer`, e `1.0 == 1` em Python: sem esta regra, uma
    contagem decimal passaria como a contagem declarada, e a comparação entre relatórios não a pegaria.
    """
    if isinstance(document, bool):
        return []
    if isinstance(document, float):
        return [f"contrato: {path or 'relatorio'} precisa ser inteiro, e nao decimal"]
    if isinstance(document, dict):
        return [
            problem
            for key, value in document.items()
            for problem in float_errors(value, f"{path}.{key}" if path else str(key))
        ]
    if isinstance(document, list):
        return [
            problem
            for index, value in enumerate(document)
            for problem in float_errors(value, f"{path}[{index}]")
        ]
    return []


def schema_errors(report: dict) -> list[str]:
    """Contrato do relatório conferido pela mesma função que o produtor usa antes de gravar."""
    return [*report_contract_errors(report), *float_errors(report)]


def _validated_report(root: Path) -> tuple[dict | None, list[str]]:
    """Validação completa do perfil: política, varredura, cobertura, determinismo e contrato."""
    try:
        policy = load_policy(root)
    except HygieneError as error:
        return None, [str(error)]
    errors = policy_errors(policy)
    if errors:
        # Política quebrada reprova por si só: rodar a varredura sobre ela seria medir outra coisa.
        return None, errors
    try:
        report, problems = build_report(root, policy)
    except HygieneError as error:
        return None, [str(error)]
    errors = [f"varredura: {problem}" for problem in problems]
    errors.extend(coverage_errors(root, report, policy))
    errors.extend(determinism_errors(root, policy, report))
    errors.extend(schema_errors(report))
    return (report if not errors else None), errors


def validate_hygiene(root: Path) -> list[str]:
    """Validação completa do perfil, preservando a API pública de erros."""
    return _validated_report(root)[1]


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Valida a politica e a varredura de higiene global")
    parser.add_argument("--root", type=Path, default=None)
    args = parser.parse_args(argv)
    root = (args.root or Path()).resolve()
    report, errors = _validated_report(root)
    if errors:
        print("Higiene reprovada:")
        for error in sorted(set(errors)):
            print(f"- {error}")
        return 1
    # Imprime o relatório que passou por cobertura, determinismo e contrato.
    assert report is not None
    digest = hashlib.sha256(
        json.dumps(report, ensure_ascii=False, sort_keys=True).encode("utf-8")
    ).hexdigest()[:16]
    print(
        f"Higiene OK: {report['analyzed']} arquivo(s) analisado(s), "
        f"{report['summary']['accepted']} achado(s) aceito(s) por excecao declarada, "
        f"{len(report['excluded'])} exclusao(oes) declarada(s), "
        f"relatorio {digest}, politica {DEFAULT_POLICY.as_posix()}."
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
