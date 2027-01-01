from __future__ import annotations

import errno
import importlib.util
import json
import signal
import stat
import subprocess
import sys
import tempfile
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
CLASSIFIER = ROOT / 'scripts' / 'delivery_target_binding.py'
CONTROLLER = ROOT / 'scripts' / 'controller_cli.py'


def _write(path: Path, payload: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, indent=2) + '\n', encoding='utf-8')


def _foreign_package(repo: Path) -> None:
    audit = repo / '.audit' / 'entregar-issue'
    _write(audit / 'handoff-ready.json', {
        'schema_version': 2,
        'status': 'ready',
        'subject': {
            'repository': 'owner/repo',
            'work_item_kind': 'issue',
            'work_item_number': 359,
            'pull_request': 359,
            'base_ref': 'develop',
            'head_ref': 'fix/admin-adipometry-responsibility',
        },
    })
    _write(audit / 'specification-snapshot.json', {
        'schema_version': 1,
        'repository': 'owner/repo',
        'issue': 359,
        'sources': [],
    })


def test_classifier_rejects_foreign_target_package() -> None:
    with tempfile.TemporaryDirectory() as td:
        repo = Path(td)
        _foreign_package(repo)
        proc = subprocess.run([
            sys.executable, str(CLASSIFIER),
            '--audit-dir', str(repo / '.audit' / 'entregar-issue'),
            '--repository', 'owner/repo',
            '--work-item-kind', 'issue',
            '--work-item-number', '363',
            '--pull-request', '364',
            '--base-ref', 'develop',
            '--head-ref', 'feat/issue-363-professor-manual-ux',
        ], check=False, text=True, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
        assert proc.returncode == 3
        payload = json.loads(proc.stdout)
        assert payload['status'] == 'foreign-target'
        assert payload['reuse_allowed'] is False
        assert payload['requires_fresh_handoff'] is True
        assert payload['foreign_target_detected'] is True
        assert any('work_item_number differs' in reason for reason in payload['reasons'])


def test_classifier_accepts_current_target_only_as_reuse_candidate() -> None:
    with tempfile.TemporaryDirectory() as td:
        repo = Path(td)
        audit = repo / '.audit' / 'entregar-issue'
        _write(audit / 'handoff-ready.json', {
            'schema_version': 2,
            'status': 'ready',
            'subject': {
                'repository': 'owner/repo',
                'work_item_kind': 'issue',
                'work_item_number': 363,
                'pull_request': 364,
                'base_ref': 'develop',
                'head_ref': 'feat/issue-363-professor-manual-ux',
            },
        })
        _write(audit / 'specification-snapshot.json', {
            'schema_version': 1,
            'repository': 'owner/repo',
            'issue': 363,
            'sources': [],
        })
        proc = subprocess.run([
            sys.executable, str(CLASSIFIER),
            '--audit-dir', str(audit),
            '--repository', 'owner/repo',
            '--work-item-kind', 'issue',
            '--work-item-number', '363',
            '--pull-request', '364',
            '--base-ref', 'develop',
            '--head-ref', 'feat/issue-363-professor-manual-ux',
        ], check=False, text=True, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
        assert proc.returncode == 0, proc.stdout
        payload = json.loads(proc.stdout)
        assert payload['status'] == 'current-target'
        assert payload['reuse_allowed'] is True
        assert payload['requires_fresh_handoff'] is False


def test_partial_snapshot_requires_fresh_handoff() -> None:
    with tempfile.TemporaryDirectory() as td:
        repo = Path(td)
        audit = repo / '.audit' / 'entregar-issue'
        _write(audit / 'specification-snapshot.json', {
            'schema_version': 1,
            'repository': 'owner/repo',
            'issue': 363,
            'sources': [],
        })
        proc = subprocess.run([
            sys.executable, str(CLASSIFIER),
            '--audit-dir', str(audit),
            '--repository', 'owner/repo',
            '--work-item-kind', 'issue',
            '--work-item-number', '363',
        ], check=False, text=True, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
        assert proc.returncode == 3
        payload = json.loads(proc.stdout)
        assert payload['status'] == 'partial-current-target'
        assert payload['requires_fresh_handoff'] is True


def test_init_context_records_foreign_target_and_forbids_reuse() -> None:
    with tempfile.TemporaryDirectory() as td:
        repo = Path(td)
        _foreign_package(repo)
        out = repo / '.audit' / 'entregar-issue' / 'controller-context-new.json'
        proc = subprocess.run([
            sys.executable, str(CONTROLLER), 'init-context',
            '--repository', 'owner/repo',
            '--repository-path', str(repo),
            '--issue', '363',
            '--work-item-kind', 'issue',
            '--work-item-number', '363',
            '--base-ref', 'develop',
            '--branch', 'feat/issue-363-professor-manual-ux',
            '--pull-request', '364',
            '--out', str(out),
        ], check=False, text=True, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
        assert proc.returncode == 0, proc.stdout
        payload = json.loads(out.read_text(encoding='utf-8'))
        assert payload['artifact_reuse']['status'] == 'foreign-target'
        assert payload['artifact_reuse']['reuse_allowed'] is False
        assert payload['artifact_reuse']['requires_fresh_handoff'] is True
        assert 'artifact-reuse=foreign-target' in proc.stdout


def test_refresh_context_reclassifies_binding_when_pull_request_changes() -> None:
    with tempfile.TemporaryDirectory() as td:
        repo = Path(td)
        audit = repo / '.audit' / 'entregar-issue'
        _write(audit / 'handoff-ready.json', {
            'schema_version': 2,
            'status': 'ready',
            'subject': {
                'repository': 'owner/repo',
                'work_item_kind': 'issue',
                'work_item_number': 363,
                'pull_request': None,
                'base_ref': 'develop',
                'head_ref': 'feature/current-target',
            },
        })
        _write(audit / 'specification-snapshot.json', {
            'schema_version': 1,
            'repository': 'owner/repo',
            'issue': 363,
            'sources': [],
        })
        context = audit / 'controller-context.json'
        init = subprocess.run([
            sys.executable, str(CONTROLLER), 'init-context',
            '--repository', 'owner/repo',
            '--repository-path', str(repo),
            '--issue', '363',
            '--work-item-kind', 'issue',
            '--work-item-number', '363',
            '--base-ref', 'develop',
            '--branch', 'feature/current-target',
            '--out', str(context),
        ], check=False, text=True, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
        assert init.returncode == 0, init.stdout
        assert json.loads(context.read_text(encoding='utf-8'))['artifact_reuse']['status'] == 'current-target'

        refresh = subprocess.run([
            sys.executable, str(CONTROLLER), 'refresh-context',
            '--context', str(context),
            '--pull-request', '364',
        ], check=False, text=True, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
        assert refresh.returncode == 0, refresh.stdout
        payload = json.loads(context.read_text(encoding='utf-8'))
        assert payload['pull_request'] == 364
        assert payload['artifact_reuse']['status'] == 'foreign-target'
        assert payload['artifact_reuse']['reuse_allowed'] is False
        assert 'artifact-reuse=foreign-target' in refresh.stdout


def test_refresh_context_reclassifies_after_foreign_package_is_rebuilt() -> None:
    with tempfile.TemporaryDirectory() as td:
        repo = Path(td)
        _foreign_package(repo)
        audit = repo / '.audit' / 'entregar-issue'
        context = audit / 'controller-context.json'
        init = subprocess.run([
            sys.executable, str(CONTROLLER), 'init-context',
            '--repository', 'owner/repo',
            '--repository-path', str(repo),
            '--issue', '363',
            '--work-item-kind', 'issue',
            '--work-item-number', '363',
            '--base-ref', 'develop',
            '--branch', 'feat/current-target',
            '--pull-request', '364',
            '--out', str(context),
        ], check=False, text=True, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
        assert init.returncode == 0, init.stdout
        assert json.loads(context.read_text(encoding='utf-8'))['artifact_reuse']['status'] == 'foreign-target'

        _write(audit / 'handoff-ready.json', {
            'schema_version': 2,
            'status': 'ready',
            'subject': {
                'repository': 'owner/repo',
                'work_item_kind': 'issue',
                'work_item_number': 363,
                'pull_request': 364,
                'base_ref': 'develop',
                'head_ref': 'feat/current-target',
            },
        })
        _write(audit / 'specification-snapshot.json', {
            'schema_version': 1,
            'repository': 'owner/repo',
            'issue': 363,
            'sources': [],
        })

        refresh = subprocess.run([
            sys.executable, str(CONTROLLER), 'refresh-context',
            '--context', str(context),
        ], check=False, text=True, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
        assert refresh.returncode == 0, refresh.stdout
        payload = json.loads(context.read_text(encoding='utf-8'))
        assert payload['artifact_reuse']['status'] == 'current-target'
        assert payload['artifact_reuse']['reuse_allowed'] is True
        assert 'artifact-reuse=current-target' in refresh.stdout


def _git(repo: Path, *args: str) -> str:
    proc = subprocess.run(
        ['git', '-C', str(repo), *args],
        check=False, text=True,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
    )
    assert proc.returncode == 0, proc.stdout
    return proc.stdout.strip()


def _init_repo_with_foreign_audit_on_base(repo: Path) -> tuple[Path, str]:
    _git(repo, 'init')
    _git(repo, 'config', 'user.email', 'test@example.invalid')
    _git(repo, 'config', 'user.name', 'Skill Test')
    audit = repo / '.audit' / 'entregar-issue'
    _write(audit / 'handoff-ready.json', {
        'schema_version': 2,
        'status': 'ready',
        'subject': {
            'repository': 'owner/repo',
            'issue_number': 101,
            'pull_request_number': 102,
            'work_item_kind': 'issue',
            'work_item_number': 101,
            'pull_request': 102,
            'base_ref': 'develop',
            'head_ref': 'feature/previous-delivery',
        },
    })
    _write(audit / 'specification-snapshot.json', {
        'schema_version': 1,
        'repository': 'owner/repo',
        'issue': 101,
        'sources': [],
    })
    (repo / 'README.md').write_text('base\n', encoding='utf-8')
    _git(repo, 'add', '.')
    _git(repo, 'commit', '-m', 'base with historical delivery artifacts')
    base_sha = _git(repo, 'rev-parse', 'HEAD')
    _git(repo, 'checkout', '-b', 'feature/current-delivery')
    (repo / 'feature.txt').write_text('current delivery material change\n', encoding='utf-8')
    _git(repo, 'add', 'feature.txt')
    _git(repo, 'commit', '-m', 'current delivery material change')
    return audit, base_sha


def test_classifier_marks_byte_identical_foreign_base_artifacts_as_inherited_history() -> None:
    with tempfile.TemporaryDirectory() as td:
        repo = Path(td)
        audit, base_sha = _init_repo_with_foreign_audit_on_base(repo)
        proc = subprocess.run([
            sys.executable, str(CLASSIFIER),
            '--audit-dir', str(audit),
            '--repository', 'owner/repo',
            '--issue-number', '201',
            '--work-item-kind', 'issue',
            '--work-item-number', '201',
            '--pull-request', '202',
            '--base-ref', 'develop',
            '--head-ref', 'feature/current-delivery',
            '--repository-path', str(repo),
            '--base-sha', base_sha,
        ], check=False, text=True, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
        assert proc.returncode == 3, proc.stdout
        payload = json.loads(proc.stdout)
        assert payload['status'] == 'inherited-base-artifact'
        assert payload['reuse_allowed'] is False
        assert payload['requires_fresh_handoff'] is True
        assert payload['foreign_target_detected'] is True
        assert payload['inherited_from_base'] is True
        assert payload['base_origin']['checked'] is True
        assert payload['base_origin']['comparison_mode'] == 'git-exact-base-sha'
        assert sorted(payload['base_origin']['inherited_paths']) == [
            'handoff-ready.json',
            'specification-snapshot.json',
        ]


def test_classifier_does_not_call_head_modified_foreign_certificate_inherited() -> None:
    with tempfile.TemporaryDirectory() as td:
        repo = Path(td)
        audit, base_sha = _init_repo_with_foreign_audit_on_base(repo)
        certificate = json.loads((audit / 'handoff-ready.json').read_text(encoding='utf-8'))
        certificate['producer_note'] = 'written on current branch'
        _write(audit / 'handoff-ready.json', certificate)
        proc = subprocess.run([
            sys.executable, str(CLASSIFIER),
            '--audit-dir', str(audit),
            '--repository', 'owner/repo',
            '--issue-number', '201',
            '--work-item-kind', 'issue',
            '--work-item-number', '201',
            '--pull-request', '202',
            '--base-ref', 'develop',
            '--head-ref', 'feature/current-delivery',
            '--repository-path', str(repo),
            '--base-sha', base_sha,
        ], check=False, text=True, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
        assert proc.returncode == 3, proc.stdout
        payload = json.loads(proc.stdout)
        assert payload['status'] == 'foreign-target'
        assert payload['inherited_from_base'] is False
        assert payload['base_origin']['all_present_identity_artifacts_inherited'] is False


def test_classifier_supports_connector_materialized_base_comparison() -> None:
    with tempfile.TemporaryDirectory() as td:
        root = Path(td)
        head_audit = root / 'head' / '.audit' / 'entregar-issue'
        base_audit = root / 'base' / '.audit' / 'entregar-issue'
        for audit in (head_audit, base_audit):
            _write(audit / 'handoff-ready.json', {
                'schema_version': 2,
                'status': 'ready',
                'subject': {
                    'repository': 'owner/repo',
                    'issue_number': 11,
                    'pull_request_number': 12,
                    'work_item_kind': 'issue',
                    'work_item_number': 11,
                    'pull_request': 12,
                    'base_ref': 'develop',
                    'head_ref': 'feature/previous',
                },
            })
            _write(audit / 'specification-snapshot.json', {
                'schema_version': 1,
                'repository': 'owner/repo',
                'issue': 11,
                'sources': [],
            })
        proc = subprocess.run([
            sys.executable, str(CLASSIFIER),
            '--audit-dir', str(head_audit),
            '--base-audit-dir', str(base_audit),
            '--repository', 'owner/repo',
            '--issue-number', '21',
            '--work-item-kind', 'issue',
            '--work-item-number', '21',
            '--pull-request', '22',
            '--base-ref', 'develop',
            '--head-ref', 'feature/current',
        ], check=False, text=True, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
        assert proc.returncode == 3, proc.stdout
        payload = json.loads(proc.stdout)
        assert payload['status'] == 'inherited-base-artifact'
        assert payload['base_origin']['comparison_mode'] == 'materialized-base'
        assert payload['inherited_from_base'] is True


def test_controller_init_context_propagates_exact_base_origin_classification() -> None:
    with tempfile.TemporaryDirectory() as td:
        repo = Path(td)
        audit, base_sha = _init_repo_with_foreign_audit_on_base(repo)
        context = audit / 'controller-context-current.json'
        head_sha = _git(repo, 'rev-parse', 'HEAD')
        proc = subprocess.run([
            sys.executable, str(CONTROLLER), 'init-context',
            '--repository', 'owner/repo',
            '--repository-path', str(repo),
            '--issue', '201',
            '--work-item-kind', 'issue',
            '--work-item-number', '201',
            '--base-ref', 'develop',
            '--branch', 'feature/current-delivery',
            '--pull-request', '202',
            '--head-sha', head_sha,
            '--base-sha', base_sha,
            '--out', str(context),
        ], check=False, text=True, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
        assert proc.returncode == 0, proc.stdout
        payload = json.loads(context.read_text(encoding='utf-8'))
        assert payload['artifact_reuse']['status'] == 'inherited-base-artifact'
        assert payload['artifact_reuse']['reuse_allowed'] is False
        assert payload['artifact_reuse']['inherited_from_base'] is True
        assert 'artifact-reuse=inherited-base-artifact' in proc.stdout


def test_controller_refresh_rebinds_artifact_origin_to_new_base_immediately() -> None:
    with tempfile.TemporaryDirectory() as td:
        repo = Path(td)
        audit, base_sha = _init_repo_with_foreign_audit_on_base(repo)
        head_sha = _git(repo, 'rev-parse', 'HEAD')
        _git(repo, 'checkout', '-b', 'base-advanced', base_sha)
        certificate = json.loads((audit / 'handoff-ready.json').read_text(encoding='utf-8'))
        certificate['producer_note'] = 'different historical bytes on new base'
        _write(audit / 'handoff-ready.json', certificate)
        _git(repo, 'add', '.audit/entregar-issue/handoff-ready.json')
        _git(repo, 'commit', '-m', 'new base with different historical certificate')
        advanced_base = _git(repo, 'rev-parse', 'HEAD')
        _git(repo, 'checkout', 'feature/current-delivery')
        assert _git(repo, 'rev-parse', 'HEAD') == head_sha

        context = audit / 'controller-context-current.json'
        identity_file = repo / 'identity-refresh.json'
        init = subprocess.run([
            sys.executable, str(CONTROLLER), 'init-context',
            '--repository', 'owner/repo', '--repository-path', str(repo),
            '--issue', '201', '--work-item-kind', 'issue', '--work-item-number', '201',
            '--base-ref', 'develop', '--branch', 'feature/current-delivery',
            '--pull-request', '202', '--head-sha', head_sha, '--base-sha', base_sha,
            '--out', str(context),
        ], check=False, text=True, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
        assert init.returncode == 0, init.stdout
        initial = json.loads(context.read_text(encoding='utf-8'))
        assert initial['artifact_reuse']['status'] == 'inherited-base-artifact'
        assert initial['artifact_reuse']['base_origin']['base_sha'] == base_sha

        refresh_args = [
            sys.executable, str(CONTROLLER), 'refresh-context',
            '--context', str(context), '--identity-file', str(identity_file),
        ]
        for revision, target, expected, paths in (
            (2, advanced_base, 'foreign-target', ['specification-snapshot.json']),
            (3, base_sha, 'inherited-base-artifact', ['handoff-ready.json', 'specification-snapshot.json']),
        ):
            _write(identity_file, {
                'head_sha': head_sha, 'base_sha': target,
                'observed_at': f'2026-08-05T12:00:0{revision}Z',
            })
            result = subprocess.run(
                refresh_args, check=False, text=True, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
            )
            assert result.returncode == 0, result.stdout
            assert f'artifact-reuse={expected}' in result.stdout
            current = json.loads(context.read_text(encoding='utf-8'))
            binding = current['artifact_reuse']
            assert current['identity']['head_sha'] == head_sha
            assert current['identity']['base_sha'] == target
            assert current['controller_revision'] == revision
            assert binding['status'] == expected
            assert binding['base_origin']['base_sha'] == target
            assert binding['base_origin']['checked'] is True
            assert binding['base_origin']['comparison_mode'] == 'git-exact-base-sha'
            assert sorted(binding['base_origin']['inherited_paths']) == paths
            assert binding['inherited_from_base'] is (expected == 'inherited-base-artifact')
            assert binding['reuse_allowed'] is False
            assert binding['requires_fresh_handoff'] is True
            assert binding['foreign_target_detected'] is True
            assert binding['expected_subject'] == initial['artifact_reuse']['expected_subject']
            assert current['permissions'] == initial['permissions']
            assert current['workflow_policy'] == initial['workflow_policy']
            exact = context.read_bytes()
            repeated = subprocess.run(
                refresh_args, check=False, text=True, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
            )
            assert repeated.returncode == 0, repeated.stdout
            assert 'context-unchanged' in repeated.stdout
            assert context.read_bytes() == exact

        _write(identity_file, {'base_sha': ['not-an-identity']})
        invalid = subprocess.run(
            refresh_args, check=False, text=True, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
        )
        assert invalid.returncode == 2, invalid.stdout
        assert 'identity.base_sha must be a string or null' in invalid.stdout
        assert context.read_bytes() == exact
        assert _git(repo, 'rev-parse', 'HEAD') == head_sha


def test_controller_refresh_updates_fresh_artifact_origin_without_extra_revision() -> None:
    with tempfile.TemporaryDirectory() as td:
        repo = Path(td)
        context = repo / 'controller-context.json'
        identity_file = repo / 'identity-refresh.json'
        init = subprocess.run([
            sys.executable, str(CONTROLLER), 'init-context',
            '--repository', 'owner/repo', '--repository-path', str(repo),
            '--issue', '201', '--base-ref', 'develop', '--branch', 'feature/current-delivery',
            '--base-sha', 'a' * 40, '--out', str(context),
        ], check=False, text=True, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
        assert init.returncode == 0, init.stdout
        _write(identity_file, {'base_sha': 'b' * 40, 'observed_at': '2026-08-05T12:00:00Z'})
        refresh_args = [
            sys.executable, str(CONTROLLER), 'refresh-context',
            '--context', str(context), '--identity-file', str(identity_file),
        ]
        result = subprocess.run(
            refresh_args, check=False, text=True, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
        )
        assert result.returncode == 0, result.stdout
        payload = json.loads(context.read_text(encoding='utf-8'))
        binding = payload['artifact_reuse']
        assert payload['identity']['base_sha'] == 'b' * 40
        assert binding['base_origin']['base_sha'] == 'b' * 40
        assert binding['base_origin']['checked'] is False
        assert binding['status'] == 'fresh'
        assert binding['reuse_allowed'] is False
        assert binding['requires_fresh_handoff'] is True
        assert payload['controller_revision'] == 2
        exact = context.read_bytes()
        repeated = subprocess.run(
            refresh_args, check=False, text=True, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
        )
        assert repeated.returncode == 0, repeated.stdout
        assert 'context-unchanged' in repeated.stdout
        assert context.read_bytes() == exact


def _recovery_cli(script: str, *args: str, expected: int = 0):
    result = subprocess.run(
        [sys.executable, str(ROOT / 'scripts' / script), *args],
        check=False, capture_output=True, text=True,
    )
    assert result.returncode == expected, result.stdout + result.stderr
    return result


@pytest.mark.skipif(
    sys.platform != 'linux' or importlib.util.find_spec('resource') is None
    or not hasattr(signal, 'SIGXFSZ'),
    reason='requires Linux atomic context writes and a file-size limit',
)
def test_local_checkpoint_failure_reclassify_replan_and_resume(tmp_path: Path) -> None:
    # Disposable Git, no remote CI; same real Linux harness as test_controller_context.
    repo = tmp_path / 'repo'
    repo.mkdir()
    audit, base1 = _init_repo_with_foreign_audit_on_base(repo)
    _git(repo, 'branch', '-f', 'develop', base1)
    source = repo / 'src' / 'service.py'
    source.parent.mkdir()
    source.write_text('value = 1\n', encoding='utf-8')
    _git(repo, 'add', 'src/service.py')
    _git(repo, 'commit', '-m', 'first local material')
    head1 = _git(repo, 'rev-parse', 'HEAD')
    # Local Git object, not an authenticated GitHub preview.
    preview1 = _git(repo, 'commit-tree', _git(repo, 'rev-parse', 'HEAD^{tree}'),
                    '-p', base1, '-p', head1, '-m', 'local merge preview')
    context = tmp_path / 'controller.json'
    _recovery_cli(
        'controller_cli.py', 'init-context', '--repository', 'owner/repo',
        '--repository-path', str(repo), '--issue', '201', '--pull-request', '202',
        '--base-ref', 'develop', '--branch', 'feature/current-delivery',
        '--head-sha', head1, '--base-sha', base1, '--merge-preview-sha', preview1,
        '--out', str(context),
    )
    context.chmod(0o660)
    alias = tmp_path / 'controller-alias.json'
    alias.symlink_to(context.name)
    changed = tmp_path / 'changed.json'
    changed.write_text(json.dumps(['src/service.py']), encoding='utf-8')
    requirements = tmp_path / 'requirements.json'
    _write(requirements, {'requirements': [
        {'id': 'LOCAL-1', 'statement': 'Ajustar o valor do serviço.'},
    ]})

    def plan(path: Path, previous: Path | None = None):
        args = ['--controller-context', str(context), '--changed-files', str(changed),
                '--requirements', str(requirements), '--out', str(path)]
        if previous is not None:
            args.extend(['--previous-plan', str(previous)])
        _recovery_cli('plan_execution.py', *args)
        return json.loads(path.read_bytes())

    def inspect(path: Path, stage: str, expected: int = 0):
        return _recovery_cli('controller_cli.py', 'inspect-stage', '--context', str(context),
                             '--plan', str(path), '--stage', stage, expected=expected)

    plan1_path = tmp_path / 'plan1.json'
    plan1 = plan(plan1_path)
    original = context.read_bytes()
    initial = json.loads(original)
    assert initial['artifact_reuse']['status'] == 'inherited-base-artifact'
    assert initial['artifact_reuse']['base_origin']['base_sha'] == base1
    assert initial['identity']['merge_preview_sha'] == preview1
    assert json.loads(inspect(plan1_path, 'implementation').stdout)['authorization'] is False
    plan1_bytes = plan1_path.read_bytes()
    inputs = (changed.read_bytes(), requirements.read_bytes())
    _assert_failed_recovery_advance(tmp_path, repo, context, alias)
    assert plan1_path.read_bytes() == plan1_bytes
    assert json.loads(inspect(plan1_path, 'implementation').stdout)['authorization'] is False

    # New observed local material/base, target names and planned inputs unchanged.
    _git(repo, 'checkout', 'develop')
    certificate = json.loads((audit / 'handoff-ready.json').read_bytes())
    certificate['producer_note'] = 'different historical certificate on advanced base'
    _write(audit / 'handoff-ready.json', certificate)
    _git(repo, 'add', '.audit/entregar-issue/handoff-ready.json')
    _git(repo, 'commit', '-m', 'advanced base')
    base2 = _git(repo, 'rev-parse', 'develop')
    _git(repo, 'checkout', 'feature/current-delivery')
    source.write_text('value = 2\n', encoding='utf-8')
    _git(repo, 'add', 'src/service.py')
    _git(repo, 'commit', '-m', 'second local material')
    head2 = _git(repo, 'rev-parse', 'HEAD')
    assert head2 != head1 and base2 != base1
    assert _git(repo, 'diff', '--name-only', head1, head2) == 'src/service.py'
    identity = tmp_path / 'identity.json'
    _write(identity, {'head_sha': head2, 'base_sha': base2, 'observed_at': '2026-08-05T12:00:00Z'})
    _recovery_cli('controller_cli.py', 'refresh-context', '--context', str(alias),
                  '--identity-file', str(identity))
    refreshed = json.loads(context.read_bytes())
    _assert_recovery_refresh(initial, refreshed, head2, base2)
    stale = inspect(plan1_path, 'implementation', expected=2)
    assert 'controller_revision mismatch' in stale.stderr
    assert stale.stdout == '' and plan1_path.read_bytes() == plan1_bytes
    plan2_path = tmp_path / 'plan2.json'
    plan2 = plan(plan2_path, plan1_path)
    assert plan2['invalidated_stages'] == [
        'final-gate', 'internal-adversarial-gate', 'freeze', 'remote-gate', 'decision',
    ]
    assert plan2['stages']['implementation']['fingerprint'] == plan1['stages']['implementation']['fingerprint']
    assert plan2['stages']['implementation']['reused'] is True
    assert json.loads(inspect(plan2_path, 'final-gate').stdout)['authorization'] is False

    # Simulated caller remediation: remove the artificial child-only size limit.
    # The advance CLI has no remediation-reason argument.
    _assert_resumed_recovery_advance(tmp_path, repo, context, alias)
    assert (changed.read_bytes(), requirements.read_bytes()) == inputs
    plan3_path = tmp_path / 'plan3.json'
    plan3 = plan(plan3_path, plan2_path)
    assert plan3['invalidated_stages'] == ['decision']
    view = json.loads(inspect(plan3_path, 'decision').stdout)
    assert view['authorization'] is False
    for field in ('checkpoint', 'remote_identity', 'next_action', 'plan_provenance'):
        assert view[field] == 'UNKNOWN'
    _assert_declared_recovery_and_completion(tmp_path, head1, head2)


def _assert_failed_recovery_advance(temp: Path, repo: Path, context: Path, alias: Path) -> None:
    original = context.read_bytes()
    files = set(temp.iterdir())
    refs = _git(repo, 'show-ref')
    failed = subprocess.run([
        sys.executable, '-c',
        'import os, resource, runpy, signal, sys; limit = int(sys.argv.pop(1)); '
        'signal.signal(signal.SIGXFSZ, signal.SIG_IGN); '
        'resource.setrlimit(resource.RLIMIT_FSIZE, (limit, limit)); '
        'sys.path.insert(0, os.path.dirname(sys.argv[1])); '
        "del sys.argv[0]; runpy.run_path(sys.argv[0], run_name='__main__')",
        str(len(original) // 2), str(CONTROLLER), 'advance-cycle', '--context', str(alias),
    ], check=False, capture_output=True, text=True)
    assert failed.returncode == 2 and f'[Errno {errno.EFBIG}]' in failed.stderr
    assert failed.stdout == ''
    assert context.read_bytes() == original
    assert stat.S_IMODE(context.stat().st_mode) == 0o660
    assert alias.readlink() == Path(context.name) and set(temp.iterdir()) == files
    assert _git(repo, 'show-ref') == refs


def _assert_resumed_recovery_advance(temp: Path, repo: Path, context: Path, alias: Path) -> None:
    expected = json.loads(context.read_bytes())
    files = set(temp.iterdir())
    refs = _git(repo, 'show-ref')
    _recovery_cli('controller_cli.py', 'advance-cycle', '--context', str(alias))
    resumed = json.loads(context.read_bytes())
    expected['controller_cycle'] += 1
    expected['controller_revision'] += 1
    expected['updated_at'] = resumed['updated_at']
    assert resumed == expected
    assert stat.S_IMODE(context.stat().st_mode) == 0o660
    assert alias.readlink() == Path(context.name) and set(temp.iterdir()) == files
    assert _git(repo, 'show-ref') == refs


def _assert_recovery_refresh(initial: dict, refreshed: dict, head: str, base: str) -> None:
    assert refreshed['controller_revision'] == initial['controller_revision'] + 1
    assert refreshed['controller_cycle'] == initial['controller_cycle']
    assert refreshed['identity']['head_sha'] == head
    assert refreshed['identity']['base_sha'] == base
    assert refreshed['identity']['merge_preview_sha'] is None
    binding = refreshed['artifact_reuse']
    assert binding['status'] == 'foreign-target'
    assert binding['base_origin']['base_sha'] == base
    assert binding['base_origin']['checked'] is True
    assert binding['base_origin']['comparison_mode'] == 'git-exact-base-sha'
    assert binding['base_origin']['inherited_paths'] == ['specification-snapshot.json']
    assert binding['reuse_allowed'] is False and binding['requires_fresh_handoff'] is True
    assert binding['expected_subject'] == initial['artifact_reuse']['expected_subject']
    for field in ('repository', 'issue', 'base_ref', 'branch', 'pull_request', 'permissions',
                  'workflow_policy', 'work_item_start_sha'):
        assert refreshed[field] == initial[field]


def _assert_declared_recovery_and_completion(temp: Path, head1: str, head2: str) -> None:
    # Local contract calls only, not an authenticated CI result or a coupled
    # remote execution: green/READY inputs are explicitly synthetic declarations.
    envelope = {
        'schema_version': 2, 'contract_version': '2026-08-20.3',
        'return_control_to': 'entregar-issue', 'next_phase': 'finalize-after-ci',
        'ci_owner_closed': True, 'reason': 'post-ci-refreeze',
        'previous_frozen_sha': head1, 'material_head_sha': head2, 'ci_state': 'green',
        'recovery_hint': {
            'checkpoint_ledger_path': '.audit/entregar-issue/stage-checkpoints.json',
            'material_change': True, 'changed_files': ['src/service.py'],
            'code_growth_recheck': True, 'resume_from': 'hygiene',
        },
    }
    path = temp / 'recovery.json'
    _write(path, envelope)
    assert 'READY:' in _recovery_cli('validate_delivery_recovery_envelope.py', '--input', str(path)).stdout
    final = _recovery_cli('finalize_after_ci_checkpoint.py', '--input', str(path))
    assert f'material_head_sha={head2}\nresume_from=hygiene\n' in final.stdout
    envelope['recovery_hint']['checkpoint_ledger_path'] = 'other/stage-checkpoints.json'
    _write(path, envelope)
    for script in ('validate_delivery_recovery_envelope.py', 'finalize_after_ci_checkpoint.py'):
        result = _recovery_cli(script, '--input', str(path), expected=2)
        assert 'BLOCK: unexpected checkpoint ledger path' in result.stdout
    args = ('--audit-transport', 'native-github-audit', '--ci-state', 'green',
            '--repository', 'owner/repo', '--issue-number', '201', '--pull-request-number', '202',
            '--current-head-sha', head2, '--terminal-native-audit-ready', 'READY')
    stale = _recovery_cli('validate_delivery_completion.py', *args,
                          '--material-head-sha', head1, expected=2)
    assert 'current_head_sha == material_head_sha' in stale.stdout
    current = _recovery_cli('validate_delivery_completion.py', *args, '--material-head-sha', head2)
    assert f'material={head2} current={head2}' in current.stdout
