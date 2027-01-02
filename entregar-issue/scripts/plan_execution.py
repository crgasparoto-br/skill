#!/usr/bin/env python3
"""Create a deterministic, risk-proportional execution and delegation plan."""
from __future__ import annotations

import argparse
import hashlib
import json
import unicodedata
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import test_path_discovery
from planning_contract_runtime import (
    CONTRACT_VERSION,
    execution_plan_fingerprint,
    validate_controller_context,
    validate_execution_plan,
)
from test_path_discovery import (
    TEST_RUNNER_MANIFESTS,
    is_test_path,
    pytest_discovery_configs_from_git,
)

ROOT = Path(__file__).resolve().parents[1]
pytest_discovery_configs = test_path_discovery.pytest_discovery_configs
CRITICAL = {
    'authorization', 'privacy', 'multi-tenant', 'migration', 'concurrency',
    'parser', 'decoder', 'retry', 'fallback', 'cancellation', 'continuation',
    'provider',
}
SIGNAL_KEYWORDS = {
    'authorization': ('authorization', 'permission', 'role', 'rbac', 'autorizacao', 'permissao'),
    'privacy': ('privacy', 'secret', 'credential', 'pii', 'privacidade', 'segredo', 'credencial'),
    'multi-tenant': ('multi-tenant', 'tenant', 'workspace', 'organizacao'),
    'migration': ('migration', 'backfill', 'schema change', 'migracao'),
    'concurrency': ('concurrency', 'race', 'lock', 'atomic', 'concorrencia', 'atomico'),
    'parser': ('parser', 'parse', 'decoder', 'deserialize', 'lexer', 'tokenizer', 'decodificador'),
    'semantic-saturation': ('static verifier', 'static analyzer', 'static checker', 'static gate', 'ast detector', 'verificador estatico', 'gate estatico', 'semantic mutation', 'metamorphic gate', 'rastreador de proveniencia'),
    'retry': ('retry', 'retries', 'retentativa'),
    'fallback': ('fallback',),
    'cancellation': ('cancel', 'cancellation', 'cancelamento'),
    'continuation': ('callback', 'webhook', 'queue', 'pending', 'conversation', 'message flow', 'fila', 'pendente', 'conversa', 'mensagem futura'),
    'provider': ('provider', 'sdk', 'external api', 'adapter', 'provedor', 'api externa'),
    'performance': (
        'latency', 'latencia', 'performance', 'desempenho', 'benchmark', 'throughput',
        'percentile', 'percentil', 'p50', 'p90', 'p95', 'total_ms', 'db_ms',
        'context_ms', 'llm_ms', 'persist_ms', 'critical path', 'caminho critico',
    ),
    'interface': (
        'interface', 'screen', 'page', 'pagina', 'layout', 'button', 'form', 'accessibility',
        'responsive', 'navigation', 'navegacao', 'dashboard', 'modal', 'dialog', 'card', 'table',
        'grid', 'menu', 'sidebar', 'header', 'footer', 'tab', 'wizard', 'stepper', 'tela', 'botao',
        'formulario', 'acessibilidade', 'responsivo',
    ),
}
DOC_SUFFIXES = ('.md', '.txt', '.rst', '.adoc')
UI_SUFFIXES = ('.tsx', '.jsx', '.vue', '.svelte', '.css', '.scss', '.html', '.hbs', '.erb')
ASSET_SUFFIXES = ('.png', '.jpg', '.jpeg', '.gif', '.svg', '.webp', '.ico', '.pdf')
CODE_SUFFIXES = (
    '.py', '.js', '.mjs', '.cjs', '.ts', '.tsx', '.jsx', '.java', '.kt',
    '.go', '.rs', '.rb', '.php', '.cs', '.c', '.cc', '.cpp', '.h', '.hpp',
    '.swift', '.scala', '.sh', '.bash', '.zsh', '.ps1', '.sql', '.vue', '.svelte',
)
CONFIG_SUFFIXES = ('.json', '.yaml', '.yml', '.toml', '.ini', '.cfg', '.conf', '.xml')
RUNTIME_CONFIG_NAMES = {
    'package.json', 'pyproject.toml', 'dockerfile', 'compose.yaml',
    'compose.yml', 'tsconfig.json', 'vite.config.ts', 'next.config.js',
}
GENERATED_MARKERS = ('/generated/', '/dist/', '/build/', '/coverage/', '.generated.', '.g.')



def now() -> str:
    return datetime.now(UTC).isoformat().replace('+00:00', 'Z')


def load_object(path: Path) -> dict[str, Any]:
    value = json.loads(path.read_text(encoding='utf-8'))
    if not isinstance(value, dict):
        raise ValueError(f'expected object: {path}')
    return value


def load_value(path: Path) -> Any:
    return json.loads(path.read_text(encoding='utf-8'))


def digest(value: Any) -> str:
    raw = json.dumps(value, sort_keys=True, separators=(',', ':'), ensure_ascii=False).encode()
    return hashlib.sha256(raw).hexdigest()


def normalize_text(value: str) -> str:
    decomposed = unicodedata.normalize('NFKD', value.lower())
    return ''.join(char for char in decomposed if not unicodedata.combining(char))


def read_changed_files(path: Path) -> list[str]:
    value = load_value(path)
    changed = value.get('changed_files', []) if isinstance(value, dict) else value
    if not isinstance(changed, list) or any(not isinstance(item, str) for item in changed):
        raise ValueError('changed-files must contain a string array')
    return sorted({item.strip() for item in changed if item.strip()})


def requirement_parts(item: Any) -> tuple[str | None, str]:
    if isinstance(item, str):
        text = item.strip()
        return (text or None, text)
    if not isinstance(item, dict):
        return (None, '')
    identifier = item.get('id')
    identifier = identifier.strip() if isinstance(identifier, str) and identifier.strip() else None
    text_parts = []
    for key in ('statement', 'text', 'title', 'description', 'acceptance_criteria'):
        value = item.get(key)
        if isinstance(value, str) and value.strip():
            text_parts.append(value.strip())
    text = ' '.join(text_parts)
    return (identifier or (text if text else None), text)


def read_requirements(path: Path | None) -> tuple[list[str], str, list[str]]:
    if path is None:
        return [], '', []
    value = load_value(path)
    items = value.get('requirements', []) if isinstance(value, dict) else value
    if not isinstance(items, list):
        raise ValueError('requirements must be an array or an object containing requirements')
    references: list[str] = []
    texts: list[str] = []
    structured_inputs: set[str] = set()
    for item in items:
        reference, text = requirement_parts(item)
        if reference:
            references.append(reference)
            if isinstance(item, dict):
                structured_inputs.add(digest(item))
        if text:
            texts.append(text)
    return sorted(set(references)), ' '.join(texts), sorted(structured_inputs)


def read_work_items(path: Path | None) -> tuple[list[str], list[str]]:
    if path is None:
        return [], []
    value = load_value(path)
    if isinstance(value, dict):
        for key in ('work_items', 'findings', 'items'):
            if key in value:
                value = value[key]
                break
    if not isinstance(value, list):
        raise ValueError('work-items must be an array or an object containing work_items/findings')
    result: list[str] = []
    paths: set[str] = set()
    for item in value:
        if isinstance(item, str) and item.strip():
            result.append(item.strip())
        elif isinstance(item, dict):
            reference = item.get('fingerprint') or item.get('id') or item.get('name') or 'work-item'
            result.append(f'{reference}:{digest(item)}')
            raw_paths = item.get('paths', [])
            if isinstance(raw_paths, list):
                paths.update(str(value).strip() for value in raw_paths if str(value).strip())
    return sorted(set(result)), sorted(paths)


def infer_signals(explicit: set[str], paths: list[str], requirement_text: str) -> set[str]:
    signals = set(explicit)
    corpus = normalize_text(' '.join(paths) + ' ' + requirement_text)
    for signal, keywords in SIGNAL_KEYWORDS.items():
        if any(normalize_text(keyword) in corpus for keyword in keywords):
            signals.add(signal)
    return signals


def read_domain_requests(path: Path | None) -> list[dict[str, Any]]:
    if path is None:
        return []
    value = load_value(path)
    items = value.get('domain_requests', []) if isinstance(value, dict) else value
    if not isinstance(items, list):
        raise ValueError('domain-requests must be an array or an object containing domain_requests')
    return [item for item in items if isinstance(item, dict)]


def normalize_domain_request(item: dict[str, Any]) -> dict[str, Any]:
    skill = item.get('skill')
    if not isinstance(skill, str) or not skill.strip():
        raise ValueError('domain request skill is required')
    raw_requirements = item.get('requirements', [])
    if not isinstance(raw_requirements, list):
        raise ValueError('domain request requirements must be an array')
    requirements = sorted({str(value).strip() for value in raw_requirements if str(value).strip()})
    raw_paths = item.get('paths', [])
    if not isinstance(raw_paths, list):
        raise ValueError('domain request paths must be an array')
    paths = sorted({str(value).strip() for value in raw_paths if str(value).strip()})
    reason = item.get('reason', 'domain-impact')
    if not isinstance(reason, str) or not reason.strip():
        reason = 'domain-impact'
    mode = item.get('mode', 'internal-verification')
    if not isinstance(mode, str) or not mode.strip():
        mode = 'internal-verification'
    phase = item.get('phase', 'post-implementation')
    if phase not in {'pre-implementation', 'post-implementation'}:
        raise ValueError('domain request phase must be pre-implementation or post-implementation')
    payload = {
        'skill': skill.strip(),
        'requirements': requirements,
        'paths': paths,
        'reason': reason.strip(),
        'mode': mode.strip(),
        'phase': phase,
    }
    payload['input_fingerprint'] = digest({
        'skill': payload['skill'],
        'requirements': payload['requirements'],
        'paths': payload['paths'],
        'mode': payload['mode'],
        'phase': payload['phase'],
    })
    return payload


def deduplicate_domain_requests(items: list[dict[str, Any]]) -> list[dict[str, Any]]:
    by_key: dict[tuple[str, str], dict[str, Any]] = {}
    for item in items:
        normalized = normalize_domain_request(item)
        key = (normalized['skill'], normalized['input_fingerprint'])
        if key not in by_key:
            by_key[key] = normalized
            continue
        reasons = sorted(set(by_key[key]['reason'].split('; ') + normalized['reason'].split('; ')))
        by_key[key]['reason'] = '; '.join(reasons)
    return sorted(by_key.values(), key=lambda item: (item['skill'], item['input_fingerprint']))


def is_generated_path(path: str) -> bool:
    normalized = '/' + path.replace('\\', '/').lower().lstrip('/')
    return any(marker in normalized for marker in GENERATED_MARKERS)


def classify_changes(
    changed: list[str], signals: set[str], *,
    pytest_configs: dict[str, tuple[str, ...]] | None = None,
) -> dict[str, bool]:
    lower_paths = [item.lower() for item in changed]
    docs_only = bool(changed) and all(
        path.endswith(DOC_SUFFIXES) or '/docs/' in f'/{path}' for path in lower_paths
    )
    if not changed and signals & {'documentation-only', 'docs-only'}:
        docs_only = True
    assets_only = bool(changed) and all(path.endswith(ASSET_SUFFIXES) for path in lower_paths)
    generated_only = bool(changed) and all(is_generated_path(path) for path in lower_paths)
    test_only = bool(changed) and all(
        is_test_path(path, pytest_configs=pytest_configs) and Path(path).name not in TEST_RUNNER_MANIFESTS
        for path in lower_paths
    )
    tests_touched = any(is_test_path(path, pytest_configs=pytest_configs) for path in lower_paths)
    code_touched = any(path.endswith(CODE_SUFFIXES) for path in lower_paths)
    runtime_config_touched = any(
        path.endswith(CONFIG_SUFFIXES)
        or Path(path).name in RUNTIME_CONFIG_NAMES
        or '/migrations/' in f'/{path}'
        or '/schema/' in f'/{path}'
        for path in lower_paths
    )
    behavioral_change = code_touched or runtime_config_touched or bool(signals & (CRITICAL | {'interface'}))
    if docs_only and not signals & CRITICAL:
        behavioral_change = False
    hygiene_applicable = code_touched and not generated_only and not test_only
    return {
        'docs_only': docs_only,
        'assets_only': assets_only,
        'generated_only': generated_only,
        'test_only': test_only,
        'tests_touched': tests_touched,
        'code_touched': code_touched,
        'runtime_config_touched': runtime_config_touched,
        'behavioral_change': behavioral_change,
        'hygiene_applicable': hygiene_applicable,
    }


def semantic_identity(identity: dict[str, Any]) -> dict[str, Any]:
    return {
        'head_sha': identity.get('head_sha'),
        'base_sha': identity.get('base_sha'),
        'merge_preview_sha': identity.get('merge_preview_sha'),
    }


def declared_work_item_start(context: dict[str, Any]) -> str | None:
    start = context.get('work_item_start_sha')
    if start is None:
        return None
    if not isinstance(start, str) or len(start) != 40 or any(char not in '0123456789abcdef' for char in start):
        raise ValueError('context work_item_start_sha must be a lowercase 40-hex SHA or null')
    return start


def fingerprint_context(context: dict[str, Any]) -> dict[str, str]:
    """The context fingerprints used by the planner and read-only inspection."""
    identity = semantic_identity(context['identity'])
    start = declared_work_item_start(context)
    if start is not None:
        identity['work_item_start_sha'] = start
    return {
        'identity': digest(identity),
        'sources': digest(context['source_manifest']),
        'baseline': digest(context['baseline']),
        'workflows': digest(context['workflow_inventory']),
        'policy': digest(context['workflow_policy']),
        'permissions': digest(context['permissions']),
    }


def preflight_stage_inputs(context: dict[str, Any], fingerprints: dict[str, str]) -> list[Any]:
    inputs = [
        context['contract_version'], context['controller_context_id'],
        context['repository'], context['repository_path'], context['issue'],
        context['base_ref'], context['branch'], context.get('pull_request'),
        fingerprints['permissions'], fingerprints['policy'],
    ]
    start = declared_work_item_start(context)
    if start is not None:
        inputs.append({'work_item_start_sha': start})
    return inputs


def stage_input_fingerprint(name: str, inputs: Any) -> str:
    return digest({'stage': name, 'inputs': inputs})


def previous_scope_matches(
    previous: dict[str, Any] | None, context: dict[str, Any], fingerprints: dict[str, str],
) -> bool:
    if previous is None:
        return False
    declared = previous['stages'].get('preflight', {}).get('input_fingerprint')
    # Scope belongs to the same target/start, not to its permissions or workflow policy.
    scope_fingerprints = fingerprints | {
        key: previous['context_fingerprints'][key] for key in ('permissions', 'policy')
    }
    return declared == stage_input_fingerprint('preflight', preflight_stage_inputs(context, scope_fingerprints))


def stage_fingerprint(name: str, input_fingerprint: str, dependency_fingerprints: dict[str, str]) -> str:
    return digest({
        'stage': name,
        'input_fingerprint': input_fingerprint,
        'dependency_fingerprints': dependency_fingerprints,
    })


def build_stages(
    deps: dict[str, Any],
    stage_inputs: dict[str, Any],
    previous: dict[str, Any] | None,
) -> tuple[dict[str, Any], list[str], list[str], list[str]]:
    stages: dict[str, Any] = {}
    order: list[str] = []
    previous_stages = previous.get('stages', {}) if previous else {}
    for name, cfg in deps['stages'].items():
        dependencies = cfg.get('depends_on', [])
        missing = [dependency for dependency in dependencies if dependency not in stages]
        if missing:
            raise ValueError(f'stage dependency graph is not topological for {name}: {missing}')
        input_fingerprint = stage_input_fingerprint(name, stage_inputs[name])
        dependency_fingerprints = {
            dependency: stages[dependency]['fingerprint'] for dependency in dependencies
        }
        fingerprint = stage_fingerprint(name, input_fingerprint, dependency_fingerprints)
        previous_item = previous_stages.get(name, {}) if isinstance(previous_stages, dict) else {}
        reused = previous_item.get('fingerprint') == fingerprint
        invalidated_by: list[str] = []
        if not previous:
            invalidated_by.append('no-previous-plan')
        elif not reused:
            if previous_item.get('input_fingerprint') != input_fingerprint:
                invalidated_by.append('stage-input-changed')
            previous_dependencies = previous_item.get('dependency_fingerprints', {})
            for dependency, dependency_fingerprint in dependency_fingerprints.items():
                if previous_dependencies.get(dependency) != dependency_fingerprint:
                    invalidated_by.append(f'dependency-changed:{dependency}')
            if not invalidated_by:
                invalidated_by.append('fingerprint-format-or-contract-changed')
        stages[name] = {
            'fingerprint': fingerprint,
            'input_fingerprint': input_fingerprint,
            'depends_on': dependencies,
            'dependency_fingerprints': dependency_fingerprints,
            'reused': reused,
            'invalidated_by': invalidated_by,
        }
        order.append(name)
    reusable = [name for name in order if stages[name]['reused']]
    invalidated = [name for name in order if not stages[name]['reused']]
    return stages, order, reusable, invalidated


def stage_action(stages: dict[str, Any], stage: str, applicable: bool = True) -> str:
    if not applicable:
        return 'not-applicable'
    return 'reuse-candidate' if stages[stage]['reused'] else 'run'



def evaluate_gate_rule(rule: dict[str, Any], *, profile: str, classification: dict[str, bool], signals: set[str]) -> bool:
    kind = rule.get('kind')
    if kind == 'always':
        return True
    if kind == 'classification':
        field = rule.get('field')
        return classification.get(field) == rule.get('equals')
    if kind == 'profile-in':
        values = rule.get('values', [])
        return profile in values
    if kind == 'signal-any':
        values = set(rule.get('values', []))
        return bool(signals & values)
    if kind == 'any':
        rules = rule.get('rules', [])
        return bool(rules) and any(
            evaluate_gate_rule(item, profile=profile, classification=classification, signals=signals)
            for item in rules
        )
    if kind == 'all':
        rules = rule.get('rules', [])
        return bool(rules) and all(
            evaluate_gate_rule(item, profile=profile, classification=classification, signals=signals)
            for item in rules
        )
    raise ValueError(f'unsupported gate activation rule: {kind}')


def required_gates_from_registry(registry: dict[str, Any], *, profile: str, classification: dict[str, bool], signals: set[str]) -> list[str]:
    if registry.get('contract_version') != CONTRACT_VERSION:
        raise ValueError('gate registry contract version mismatch')
    raw = registry.get('gates')
    if not isinstance(raw, list):
        raise ValueError('gate registry gates must be an array')
    result: list[str] = []
    seen: set[str] = set()
    for item in raw:
        if not isinstance(item, dict) or not isinstance(item.get('id'), str):
            raise ValueError('gate registry entry is invalid')
        gate_id = item['id']
        if gate_id in seen:
            raise ValueError(f'duplicate gate id: {gate_id}')
        seen.add(gate_id)
        rule = item.get('activate_when')
        if not isinstance(rule, dict):
            raise ValueError(f'gate {gate_id} activation rule is invalid')
        if evaluate_gate_rule(rule, profile=profile, classification=classification, signals=signals):
            result.append(gate_id)
    return sorted(result)


def domain_skill_plan_item(request: dict[str, Any], stages: dict[str, Any]) -> dict[str, Any]:
    stage = 'domain-guidance' if request['phase'] == 'pre-implementation' else 'domain-validation'
    return {
        'skill': request['skill'],
        'action': stage_action(stages, stage, True),
        'reason': request['reason'],
        'input_fingerprint': digest([stages[stage]['fingerprint'], request['input_fingerprint']]),
        'requirements': request['requirements'],
        'paths': request['paths'],
        'mode': request['mode'],
        'phase': request['phase'],
    }


def stage_inputs_for_plan(
    context: dict[str, Any], context_fingerprints: dict[str, str], *,
    requirements: list[str], requirement_inputs: list[Any] | None,
    implementation_scope: list[str], changed: list[str],
    guidance_requests: list[dict[str, Any]], validation_requests: list[dict[str, Any]],
    work_item_fingerprint: str, profile: str, classification: dict[str, bool],
    gates: list[str],
) -> dict[str, Any]:
    """Rebuild planner inputs; complete structured requirements may be unavailable in a view."""
    inputs = {
        'preflight': preflight_stage_inputs(context, context_fingerprints),
        # Observed changed files are implementation outputs. Keeping them out of this
        # fingerprint prevents a successful edit from invalidating its own stage.
        'domain-guidance': [guidance_requests, profile, work_item_fingerprint],
        'implementation': [implementation_scope, requirements, work_item_fingerprint],
        'documentation': [changed, classification['docs_only'], requirements, work_item_fingerprint],
        'domain-validation': [validation_requests, profile, work_item_fingerprint],
        'hygiene': [changed, classification['hygiene_applicable'], work_item_fingerprint],
        'final-gate': [sorted(set(gates)), profile, context_fingerprints['baseline'], classification,
                       context['identity'].get('head_sha')],
        'internal-adversarial-gate': [semantic_identity(context['identity']), profile, requirements, work_item_fingerprint, sorted(set(gates))],
        'freeze': [semantic_identity(context['identity'])],
        'remote-gate': [context_fingerprints['policy'], context_fingerprints['workflows'], context.get('pull_request')],
        'decision': [context['controller_cycle'], profile],
    }
    if requirement_inputs is not None:
        inputs['contract'] = [context['issue'], context_fingerprints['sources'], *requirement_inputs]
    return inputs


INSPECTION_INTERNAL_STAGES = {
    'implementation': 'implementation',
    'documentation-delta': 'documentation',
    'hygiene': 'hygiene',
}
INSPECTION_SKILL_PHASES = {
    'pre-contract': 'contract',
    'pre-implementation': 'domain-guidance',
    'post-implementation': 'domain-validation',
}


def validate_inspection_context(context: dict[str, Any], plan: dict[str, Any]) -> dict[str, Any]:
    validate_controller_context(context)
    # The historic lightweight plan validator can raise TypeError for
    # malformed nested declarations (for example an unhashable enum value).
    try:
        validate_execution_plan(plan)
    except TypeError as exc:
        raise ValueError('invalid execution plan declaration') from exc
    for field in ('contract_version', 'controller_context_id', 'controller_revision', 'controller_cycle'):
        if plan[field] != context[field]:
            raise ValueError(f'plan/context {field} mismatch')
    fingerprints = fingerprint_context(context)
    if plan['context_fingerprints'] != fingerprints:
        raise ValueError('plan/context material fingerprints mismatch')
    return fingerprints


def validate_inspection_graph(
    context: dict[str, Any], plan: dict[str, Any], fingerprints: dict[str, Any]
) -> None:
    deps = load_object(ROOT / 'contracts/stage-dependencies.json')
    if deps.get('contract_version') != CONTRACT_VERSION:
        raise ValueError('stage dependency contract version mismatch')
    expected = deps['stages']
    if plan['execution_order'] != list(expected):
        raise ValueError('execution plan stage order differs from canonical stage dependencies')
    stages = plan['stages']
    for name, cfg in expected.items():
        item = stages[name]
        parents = cfg['depends_on']
        parent_fingerprints = {parent: stages[parent]['fingerprint'] for parent in parents}
        if item['depends_on'] != parents or item['dependency_fingerprints'] != parent_fingerprints:
            raise ValueError(f'plan stage dependencies mismatch: {name}')
        if item['fingerprint'] != stage_fingerprint(name, item['input_fingerprint'], parent_fingerprints):
            raise ValueError(f'plan stage fingerprint mismatch: {name}')
    if stages['preflight']['input_fingerprint'] != stage_input_fingerprint(
        'preflight', preflight_stage_inputs(context, fingerprints)
    ):
        raise ValueError('plan/context preflight identity mismatch')
    if plan['work_item_fingerprint'] != digest(plan['work_items']):
        raise ValueError('plan work item fingerprint mismatch')


def inspection_gate_declarations(plan: dict[str, Any]) -> tuple[dict[str, Any], list[str]]:
    # Historical v2 plans remain readable by the planner, but their missing
    # classification cannot establish the current registry's gate declarations.
    if 'tests_touched' not in plan['change_classification']:
        raise ValueError('stage inspection requires current classification; regenerate historical plan')
    registry = load_object(ROOT / 'contracts/gate-registry.json')
    gates = required_gates_from_registry(
        registry, profile=plan['profile'], classification=plan['change_classification'],
        signals=set(plan['risk_signals']),
    )
    if plan['required_gates'] != gates:
        raise ValueError('plan required gates differ from gate registry for declared inputs')

    return registry, gates


def inspection_internal_work(plan: dict[str, Any]) -> tuple[list[str], list[str], list[str]]:
    stages = plan['stages']
    # The producer's internal-plan documentation-delta entry corresponds to
    # the canonical documentation stage. All other source names are exact.
    if sorted(item['stage'] for item in plan['internal_plan']) != sorted(INSPECTION_INTERNAL_STAGES):
        raise ValueError('plan internal stage entries mismatch')
    for item in plan['internal_plan']:
        name = INSPECTION_INTERNAL_STAGES[item['stage']]
        if item['input_fingerprint'] != stages[name]['fingerprint']:
            raise ValueError(f'plan internal stage fingerprint mismatch: {name}')
        applicable = item['action'] != 'not-applicable'
        if item['action'] != stage_action(stages, name, applicable):
            raise ValueError(f'plan internal stage action mismatch: {name}')
        # These are consistency checks of producer declarations, not grants.
        if name in {'implementation', 'hygiene'} and item['write_owner'] != 'entregar-issue':
            raise ValueError(f'plan internal stage owner mismatch: {name}')
        if name == 'implementation' and not applicable:
            raise ValueError('plan implementation must be applicable')
        if name == 'hygiene' and applicable != plan['change_classification']['hygiene_applicable']:
            raise ValueError('plan hygiene applicability mismatch')
        if name == 'documentation':
            expected_owner = 'entregar-issue' if applicable else 'documentacao-repositorio'
            if item['write_owner'] != expected_owner:
                raise ValueError('plan documentation owner mismatch')

    by_stage = {item['stage']: item for item in plan['internal_plan']}
    implementation = by_stage['implementation']
    documentation = by_stage['documentation-delta']
    hygiene = by_stage['hygiene']
    requirements = implementation['requirements']
    changed = documentation['paths']
    if hygiene['paths'] != changed or any(
        item['requirements'] != requirements for item in plan['internal_plan']
    ):
        raise ValueError('plan internal requirements or changed paths disagree')
    return requirements, implementation['paths'], changed


def inspection_domain_requests(plan: dict[str, Any]) -> list[dict[str, Any]]:
    # Validate nested phase/mode explicitly: the historic runtime validator
    # checks request fingerprints, but does not constrain these fields.
    for request in plan['domain_requests']:
        if (not isinstance(request.get('phase'), str)
                or request['phase'] not in {'pre-implementation', 'post-implementation'}
                or not isinstance(request.get('mode'), str) or not request['mode']):
            raise ValueError('plan domain request phase or mode is invalid')
    requests = deduplicate_domain_requests(plan['domain_requests'])
    if requests != plan['domain_requests']:
        raise ValueError('plan domain request declarations are not canonical')
    return requests


def validate_inspection_inputs(
    context: dict[str, Any], plan: dict[str, Any], fingerprints: dict[str, Any],
    requirements: list[str], implementation_scope: list[str], changed: list[str],
    requests: list[dict[str, Any]], gates: list[str],
) -> None:
    stages = plan['stages']
    guidance = [item for item in requests if item['phase'] == 'pre-implementation']
    validation = [item for item in requests if item['phase'] == 'post-implementation']
    reconstructed = stage_inputs_for_plan(
        context, fingerprints, requirements=requirements, requirement_inputs=None,
        implementation_scope=implementation_scope, changed=changed,
        guidance_requests=guidance, validation_requests=validation,
        work_item_fingerprint=plan['work_item_fingerprint'], profile=plan['profile'],
        classification=plan['change_classification'], gates=gates,
    )
    for name, inputs in reconstructed.items():
        if stages[name]['input_fingerprint'] != stage_input_fingerprint(name, inputs):
            raise ValueError(f'plan stage input declaration mismatch: {name}')


def validate_inspection_skill_work(
    plan: dict[str, Any], requests: list[dict[str, Any]], requirements: list[str]
) -> None:
    stages = plan['stages']
    expected_domain_work = [domain_skill_plan_item(request, stages) for request in requests]
    for item in plan['skill_plan']:
        if (not isinstance(item.get('phase'), str) or item['phase'] not in INSPECTION_SKILL_PHASES
                or not isinstance(item.get('mode'), str) or not item['mode']):
            raise ValueError('plan skill phase or mode is invalid')
    readiness = [item for item in plan['skill_plan'] if item.get('phase') == 'pre-contract']
    if len(readiness) != 1:
        raise ValueError('plan pre-contract entry count mismatch')
    initial = readiness[0]
    if (initial['skill'] != 'revisar-issue' or initial['action'] != 'conditional'
            or initial.get('mode') != 'orchestrated-readiness-remediation'
            or initial['requirements'] != requirements or initial['paths']):
        raise ValueError('plan pre-contract entry is invalid')
    expected_skills = sorted([initial, *expected_domain_work], key=lambda item: (
        item['skill'], item['input_fingerprint']
    ))
    if plan['skill_plan'] != expected_skills:
        raise ValueError('plan skill entries disagree with domain request declarations')
    if plan['applicable_skills'] != sorted({request['skill'] for request in requests}):
        raise ValueError('plan applicable skills disagree with domain request declarations')


def project_inspection_stage(
    context: dict[str, Any], plan: dict[str, Any], stage: str,
    fingerprints: dict[str, Any], registry: dict[str, Any], gates: list[str],
) -> dict[str, Any]:
    stages = plan['stages']
    # Do not emit commands, arbitrary reasons, source contents, repository
    # paths, publication flags, or any executable instruction.
    work = [
        {key: item[key] for key in ('stage', 'action', 'requirements', 'paths', 'write_owner',
                                    'input_fingerprint')}
        for item in plan['internal_plan'] if INSPECTION_INTERNAL_STAGES[item['stage']] == stage
    ]
    skills = [
        {key: item[key] for key in ('skill', 'action', 'requirements', 'paths', 'phase',
                                    'mode', 'input_fingerprint')}
        for item in plan['skill_plan'] if INSPECTION_SKILL_PHASES[item['phase']] == stage
    ]
    return {
        'kind': 'stage-inspection',
        'scope': 'local-plan-declarations-only',
        'contract_version': plan['contract_version'],
        'controller_context_id': plan['controller_context_id'],
        'controller_revision': plan['controller_revision'],
        'controller_cycle': plan['controller_cycle'],
        'plan_fingerprint': plan['plan_fingerprint'],
        'context_fingerprints': fingerprints,
        'identity': {
            'repository': context['repository'],
            'issue': context['issue'],
            'pull_request': context.get('pull_request'),
            'base_ref': context['base_ref'],
            'branch': context['branch'],
            'work_item_start_sha': context.get('work_item_start_sha'),
            **semantic_identity(context['identity']),
        },
        # A matching local declaration is not authenticated history or remote authority.
        'work_item_start_sha_binding': 'LOCAL_DECLARED' if declared_work_item_start(context) is not None else 'UNKNOWN',
        'stage': stage,
        'stage_declaration': {
            key: stages[stage][key] for key in (
                'fingerprint', 'input_fingerprint', 'depends_on', 'dependency_fingerprints',
                'reused', 'invalidated_by',
            )
        },
        'declared_permissions': context['permissions'],
        'profile': plan['profile'],
        'plan_applicable_skills': plan['applicable_skills'],
        'plan_work_items': plan['work_items'],
        'planned_internal_work': work,
        'planned_skill_work': skills,
        'plan_required_gates': gates,
        # Invalidation is the registry's relationship; it does not specify
        # which gate executes during a stage or grant authority to run it.
        'gate_invalidation_controls': [
            {'gate': item['id'], 'controls': item['controls']}
            for item in registry['gates']
            if item['id'] in gates and stage in item['invalidates']
        ],
        'contract_inputs': 'UNKNOWN',
        'required_sources': 'UNKNOWN',
        'capability_evidence': 'UNKNOWN',
        'checkpoint': 'UNKNOWN',
        'remote_identity': 'UNKNOWN',
        'next_action': 'UNKNOWN',
        'plan_provenance': 'UNKNOWN',
        'authorization': False,
    }


def validate_current_plan_declarations(
    context: dict[str, Any], plan: dict[str, Any]
) -> tuple[dict[str, Any], dict[str, Any], list[str]]:
    """Validate current declarative plan identity and consistency, not provenance."""
    fingerprints = validate_inspection_context(context, plan)
    validate_inspection_graph(context, plan, fingerprints)
    registry, gates = inspection_gate_declarations(plan)
    requirements, implementation_scope, changed = inspection_internal_work(plan)
    requests = inspection_domain_requests(plan)
    validate_inspection_inputs(
        context, plan, fingerprints, requirements, implementation_scope, changed, requests, gates,
    )
    validate_inspection_skill_work(plan, requests, requirements)
    return fingerprints, registry, gates


def inspect_stage(context: dict[str, Any], plan: dict[str, Any], stage: str) -> dict[str, Any]:
    """Project plan declarations for one exact stage; never authorize execution.

    Neither a self-consistent fingerprint nor an observed local file establishes
    provenance, remote currency, capabilities, or a completed checkpoint.
    """
    fingerprints, registry, gates = validate_current_plan_declarations(context, plan)
    if stage not in plan['stages']:
        raise ValueError(f'unknown stage: {stage}')
    return project_inspection_stage(context, plan, stage, fingerprints, registry, gates)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--controller-context', required=True)
    parser.add_argument('--changed-files', required=True, help='JSON array or object with changed_files')
    parser.add_argument('--requirements', help='JSON array or object with requirements')
    parser.add_argument('--work-items', help='JSON array or object with work_items/findings')
    parser.add_argument('--scope-paths', help='Stable planned implementation paths; observed changed files are outputs, not implementation inputs')
    parser.add_argument('--domain-requests', help='JSON array or object with domain_requests')
    parser.add_argument('--signal', action='append', default=[])
    parser.add_argument('--previous-plan')
    parser.add_argument('--local-green', action='store_true')
    parser.add_argument('--material-change', action='store_true')
    parser.add_argument('--out', required=True)
    args = parser.parse_args()

    context = load_object(Path(args.controller_context).resolve())
    validate_controller_context(context)
    context_fingerprints = fingerprint_context(context)
    changed = read_changed_files(Path(args.changed_files).resolve())
    requirements, requirement_text, structured_requirements = read_requirements(
        Path(args.requirements).resolve() if args.requirements else None
    )
    requirement_inputs = [requirements]
    if structured_requirements:
        requirement_inputs.append(structured_requirements)
    work_items, work_item_paths = read_work_items(Path(args.work_items).resolve() if args.work_items else None)
    work_item_fingerprint = digest(work_items)
    previous = load_object(Path(args.previous_plan).resolve()) if args.previous_plan else None
    # Validate before inheriting scope or comparing any stage fingerprints.
    # A legitimate revision of this same context may still invalidate stages.
    if previous is not None:
        validate_execution_plan(previous)
        if previous['controller_context_id'] != context['controller_context_id']:
            raise ValueError('previous plan belongs to a different controller context')
        if (previous['controller_revision'] > context['controller_revision']
                or previous['controller_cycle'] > context['controller_cycle']):
            raise ValueError('previous plan belongs to a newer controller context revision or cycle')
        if (previous['controller_revision'] == context['controller_revision']
                and (previous['controller_cycle'] != context['controller_cycle']
                     or previous['context_fingerprints'] != context_fingerprints)):
            raise ValueError('previous plan conflicts with the same revision of the controller context')
    if args.scope_paths:
        implementation_scope = read_changed_files(Path(args.scope_paths).resolve())
    elif previous_scope_matches(previous, context, context_fingerprints):
        prior_scope: list[str] = []
        for item in previous.get('internal_plan', []):
            if isinstance(item, dict) and item.get('stage') == 'implementation':
                raw_paths = item.get('paths', [])
                if isinstance(raw_paths, list):
                    prior_scope = [str(value).strip() for value in raw_paths if str(value).strip()]
                break
        implementation_scope = sorted(set(prior_scope) | set(work_item_paths))
        if previous.get('work_item_fingerprint') != work_item_fingerprint:
            implementation_scope = sorted(set(implementation_scope) | set(changed))
    else:
        implementation_scope = sorted(set(changed) | set(work_item_paths))
    explicit_signals = {item.strip().lower() for item in args.signal if item.strip()}
    planning_paths = sorted(set(changed) | set(implementation_scope) | set(work_item_paths))
    signals = infer_signals(explicit_signals, planning_paths, requirement_text)
    # Do not infer completeness from filenames: use immutable runner configuration
    # when the project checkout is available. The deterministic gate validates the
    # same discovery against both Git revisions.
    repo_path = Path(context['repository_path'])
    head_sha = context['identity'].get('head_sha')
    pytest_configs = pytest_discovery_configs_from_git(changed, repo_path, head_sha)
    classification = classify_changes(changed, signals, pytest_configs=pytest_configs)
    lower_paths = [item.lower() for item in changed]
    planning_lower_paths = [item.lower() for item in planning_paths]

    ui = any(path.endswith(UI_SUFFIXES) for path in planning_lower_paths) or 'interface' in signals
    continuation = 'continuation' in signals
    parser_risk = bool(signals & {'parser', 'decoder'})
    critical = bool(signals & CRITICAL) or parser_risk or continuation
    if (classification['docs_only'] or classification['assets_only']) and not critical:
        profile = 'light'
    elif critical:
        profile = 'critical'
    else:
        profile = 'standard'

    applicable: list[str] = []
    broad_documentation = bool(signals & {'documentation-broad', 'docs-global', 'adr', 'runbook', 'api-docs'})
    broad_documentation = broad_documentation or sum(
        1 for path in lower_paths if path.endswith(DOC_SUFFIXES) or '/docs/' in f'/{path}'
    ) >= 4
    raw_domain_requests = read_domain_requests(Path(args.domain_requests).resolve() if args.domain_requests else None)

    def add_heuristic_request(
        skill: str,
        reason: str,
        *,
        mode: str,
        phase: str,
        paths: list[str],
    ) -> None:
        canonical_paths = sorted(set(paths))
        for request in raw_domain_requests:
            if request.get('skill') != skill:
                continue
            if request.get('mode', 'internal-verification') != mode:
                continue
            if request.get('phase', 'post-implementation') != phase:
                continue
            request_paths = request.get('paths', [])
            if isinstance(request_paths, list) and sorted(set(request_paths)) == canonical_paths:
                existing_requirements = request.get('requirements', [])
                if not isinstance(existing_requirements, list):
                    existing_requirements = []
                request['requirements'] = sorted(set(existing_requirements) | set(requirements))
                existing_reason = request.get('reason', 'domain-impact')
                request['reason'] = f'{existing_reason}; {reason}'
                return
        raw_domain_requests.append({
            'skill': skill,
            'requirements': requirements,
            'reason': reason,
            'paths': canonical_paths,
            'mode': mode,
            'phase': phase,
        })

    if ui:
        applicable.append('design-interface')
        add_heuristic_request(
            'design-interface',
            'visible-interface-impact; define visual constraints before editing',
            mode='guidance',
            phase='pre-implementation',
            paths=implementation_scope,
        )
        add_heuristic_request(
            'design-interface',
            'visible-interface-impact; verify implemented interface before freeze',
            mode='internal-verification',
            phase='post-implementation',
            paths=changed or implementation_scope,
        )
    if continuation:
        applicable.append('fluxos-conversacionais')
        add_heuristic_request(
            'fluxos-conversacionais',
            'continued-state-impact',
            mode='internal-verification',
            phase='post-implementation',
            paths=changed or implementation_scope,
        )
    if broad_documentation:
        applicable.append('documentacao-repositorio')
        add_heuristic_request(
            'documentacao-repositorio',
            'broad-documentation-impact',
            mode='internal-verification',
            phase='post-implementation',
            paths=changed or implementation_scope,
        )
    domain_requests = deduplicate_domain_requests(raw_domain_requests)
    applicable.extend(item['skill'] for item in domain_requests)
    guidance_requests = [item for item in domain_requests if item['phase'] == 'pre-implementation']
    validation_requests = [item for item in domain_requests if item['phase'] == 'post-implementation']

    gate_registry = load_object(ROOT / 'contracts/gate-registry.json')
    gates = required_gates_from_registry(
        gate_registry, profile=profile, classification=classification, signals=signals
    )

    deps = load_object(ROOT / 'contracts/stage-dependencies.json')
    stage_inputs = stage_inputs_for_plan(
        context, context_fingerprints, requirements=requirements, requirement_inputs=requirement_inputs,
        implementation_scope=implementation_scope, changed=changed, guidance_requests=guidance_requests,
        validation_requests=validation_requests, work_item_fingerprint=work_item_fingerprint,
        profile=profile, classification=classification, gates=gates,
    )
    missing_stage_inputs = set(deps['stages']) - set(stage_inputs)
    if missing_stage_inputs:
        raise ValueError(f'missing stage inputs: {sorted(missing_stage_inputs)}')
    # Historical v2 plans may omit tests_touched; read them, but never reuse their gates.
    previous_for_reuse = previous
    if previous and 'tests_touched' not in previous.get('change_classification', {}):
        previous_for_reuse = None
    stages, execution_order, reusable, invalidated = build_stages(deps, stage_inputs, previous_for_reuse)

    internal_plan: list[dict[str, Any]] = [
        {
            'stage': 'implementation',
            'action': stage_action(stages, 'implementation', True),
            'reason': 'internal implementation work for the current contract',
            'input_fingerprint': stages['implementation']['fingerprint'],
            'requirements': requirements,
            'paths': implementation_scope,
            'write_owner': 'entregar-issue',
        },
        {
            'stage': 'documentation-delta',
            'action': stage_action(stages, 'documentation', not broad_documentation),
            'reason': 'small documentation updates remain inside the delivery controller' if not broad_documentation else 'broad documentation delegated once to documentacao-repositorio',
            'input_fingerprint': stages['documentation']['fingerprint'],
            'requirements': requirements,
            'paths': changed,
            'write_owner': 'entregar-issue' if not broad_documentation else 'documentacao-repositorio',
        },
        {
            'stage': 'hygiene',
            'action': stage_action(stages, 'hygiene', classification['hygiene_applicable']),
            'reason': 'internal focused safe-fix inspection for touched code' if classification['hygiene_applicable'] else 'no eligible executable code outside generated or test-only paths',
            'input_fingerprint': stages['hygiene']['fingerprint'],
            'requirements': requirements,
            'paths': changed,
            'write_owner': 'entregar-issue',
        },
    ]

    skill_plan: list[dict[str, Any]] = [{
        'skill': 'revisar-issue',
        'action': 'conditional',
        'reason': 'run only when readiness has a material decision gap',
        'input_fingerprint': digest([context_fingerprints['sources'], *requirement_inputs]),
        'requirements': requirements,
        'paths': [],
        'mode': 'orchestrated-readiness-remediation',
        'phase': 'pre-contract',
    }]
    for request in domain_requests:
        skill_plan.append(domain_skill_plan_item(request, stages))
    skill_plan.sort(key=lambda item: (item['skill'], item['input_fingerprint']))

    publication_allowed = bool(args.local_green and args.material_change)
    stable_plan = {
        'schema_version': 2,
        'contract_version': context['contract_version'],
        'controller_context_id': context['controller_context_id'],
        'controller_revision': context['controller_revision'],
        'controller_cycle': context['controller_cycle'],
        'profile': profile,
        'risk_signals': sorted(signals),
        'applicable_skills': sorted(set(applicable)),
        'required_gates': sorted(set(gates)),
        'domain_requests': domain_requests,
        'execution_order': execution_order,
        'stages': stages,
        'reusable_stages': reusable,
        'invalidated_stages': invalidated,
        'context_fingerprints': context_fingerprints,
        'change_classification': classification,
        'work_items': work_items,
        'work_item_fingerprint': work_item_fingerprint,
        'internal_plan': internal_plan,
        'skill_plan': skill_plan,
        'publication': {
            'allowed': publication_allowed,
            'reason': 'material locally-green candidate' if publication_allowed else 'requires material change and local green gates',
        },
    }
    plan = dict(stable_plan)
    plan['plan_fingerprint'] = execution_plan_fingerprint(plan)
    plan['generated_at'] = now()
    validate_execution_plan(plan)
    out = Path(args.out).resolve()
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(plan, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
    print(out)
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
