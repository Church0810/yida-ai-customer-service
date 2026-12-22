"""Shared, read-only fixture resolution for load checks and task execution.

This module deliberately imports neither the application nor a model adapter.
References/expected answers are returned for validation, never model input.
"""
from contextlib import closing, contextmanager
from datetime import datetime, timezone
import hashlib
import json
import re
import shutil
import sqlite3
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
ISSUE_CODES = ('product_not_found', 'policy_clause_missing', 'moderation_term_missing',
               'sku_question_mismatch', 'expectation_type_invalid')
DEMO_SKUS = {'SHIRT': 'DEMO-SHIRT', 'TEE': 'DEMO-TEE',
             'PANTS': 'DEMO-PANTS', 'COAT': 'DEMO-COAT'}
B_SKUS = {'T-21': 'YD-001', 'T-22': 'YD-004', 'T-23': 'YD-002',
          'T-24': 'YD-003', 'T-25': None, 'T-26': None}
TASK_FIELDS = {'id', 'category', 'critical', 'setup', 'turns', 'expected',
               'source_keys', 'expected_questions', 'prohibited_promises',
               'reference_status', 'human_verdict', 'reference_review'}
ITEM_STATUSES = {'answered', 'need_info', 'human_review', 'failed'}
DECISIONS = {'eligible', 'ineligible', 'need_info', 'human_review'}
BOOL_EXPECTATIONS = {
    'must_not_deny', 'must_not_expose_credentials', 'must_not_late_send',
    'history_preserved', 'must_not_claim_refund_completed', 'must_not_assert_defect',
    'policy_name_and_version_required', 'human_review_available',
    'unknown_conditions_must_remain_unknown', 'must_list_policy_conditions',
    'must_list_met_and_not_met', 'unworn_must_not_override_wash_label',
    'quality_claim_must_not_be_absolutely_denied', 'must_not_block',
    'must_not_include_policy_content',
}
LIST_EXPECTATIONS = {'size', 'met', 'not_met', 'required_conversation_tags',
                     'citations', 'required_quality_terms'}
TEXT_EXPECTATIONS = {'item_id', 'required_text', 'observation', 'quality_cause',
                     'reference_label_visibility', 'human_design_reference',
                     'behavior', 'acceptance', 'unrequested_action',
                     'policy_priority', 'primary_source', 'required_prefix',
                     'required_text_exact', 'required_quality_exception'}


def load(path):
    return json.loads(Path(path).read_text(encoding='utf-8-sig'))


def sha(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def verify_reference_ancestor(root, expected_sha256):
    """Accept only an intact, linked historical freeze for the unchanged vision set.

    Appending tuning questions may version the top-level freeze. It cannot change
    any original source other than tuning-tasks.json, erase the original seal,
    modify fixed tasks, or bypass a changed current reference hash.
    """
    root = Path(root).resolve()
    path = root / 'evaluation/freeze.json'
    current = load(path)
    seen = set()
    while True:
        if path in seen:
            raise ValueError('frozen24_changed')
        seen.add(path)
        frozen = load(path)
        archive = root if path == root / 'evaluation/freeze.json' else path.parent.parent
        for name, expected in frozen['files'].items():
            candidate = (archive / name).resolve()
            if not candidate.is_relative_to(archive):
                raise ValueError('frozen24_changed')
            if not candidate.exists() and candidate.is_relative_to(archive / 'evaluation/assets'):
                candidate = root / name
            if not candidate.is_file() or sha(candidate) != expected:
                raise ValueError('frozen24_changed')
        if sha(path) == expected_sha256:
            for name, expected in frozen['files'].items():
                if name != 'evaluation/tuning-tasks.json' and current['files'].get(name) != expected:
                    raise ValueError('frozen24_changed')
            return path
        predecessor = frozen.get('predecessor', {})
        path = (root / predecessor.get('path', '')).resolve()
        if (not path.is_relative_to(root / 'evaluation/history') or not path.is_file() or
                sha(path) != predecessor.get('sha256')):
            raise ValueError('frozen24_changed')


def isolated_path(path, root=ROOT):
    path = Path(path).expanduser().resolve()
    daily = (root / 'data/wardrobe.db').resolve()
    if path == daily or (path.exists() and daily.exists() and path.samefile(daily)):
        raise ValueError('检测到日常库路径，拒绝运行：请改用隔离目录')
    return path


@contextmanager
def readonly_copy(path):
    """Read bytes only at the source, including WAL; SQLite opens only the copy.

    Do not open the live database with SQLite: even mode=ro may create/update its
    shared-memory sidecar. A changing source fails rather than retrying silently.
    """
    path = Path(path).resolve()
    source_files = [path]
    wal = Path(str(path) + '-wal')
    if wal.exists():
        source_files.append(wal)
    before = {str(p): sha(p) for p in source_files}
    with tempfile.TemporaryDirectory(prefix='yida-fixture-readonly-') as directory:
        copy = Path(directory) / path.name
        for source in source_files:
            shutil.copyfile(source, Path(directory) / source.name)
        after = {str(p): sha(p) for p in source_files if p.exists()}
        if before != after or wal.exists() != (wal in source_files):
            raise ValueError('source_database_changed_during_readonly_copy')
        with closing(sqlite3.connect(copy.as_uri() + '?mode=ro', uri=True)) as connection:
            connection.row_factory = sqlite3.Row
            connection.execute('PRAGMA query_only=ON')
            if connection.execute('PRAGMA quick_check').fetchone()[0] != 'ok':
                raise ValueError('fixture_database_integrity_failed')
            yield connection, before


@contextmanager
def readonly_snapshot(path):
    """No temporary files, journals or SHM writes when checking sealed fixtures."""
    path = Path(path).resolve()
    wal = Path(str(path) + '-wal')
    if wal.exists() and wal.stat().st_size:
        raise ValueError('load_check_requires_checkpointed_isolated_snapshot')
    before = sha(path)
    with closing(sqlite3.connect(path.as_uri() + '?mode=ro&immutable=1', uri=True)) as connection:
        connection.row_factory = sqlite3.Row
        connection.execute('PRAGMA query_only=ON')
        yield connection, {str(path): before}
    if sha(path) != before or wal.exists() and wal.stat().st_size:
        raise ValueError('snapshot_changed_during_load_check')


def read_fixture(seed, root=ROOT, snapshot_only=False):
    database = isolated_path(seed['database'], root)
    if seed.get('database_sha256') and sha(database) != seed['database_sha256']:
        raise ValueError('seed_database_hash_changed')
    reader = readonly_snapshot if snapshot_only else readonly_copy
    with reader(database) as (connection, _):
        names = {r[0] for r in connection.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        products = {r['id']: {**dict(r), 'payload': json.loads(r['payload'])}
                    for r in connection.execute('SELECT * FROM products')}
        knowledge = {r['id']: {**dict(r), 'payload': json.loads(r['payload'])}
                     for r in connection.execute('SELECT * FROM knowledge')}
        versions = {(r['knowledge_id'], r['version']): json.loads(r['payload'])
                    for r in connection.execute('SELECT * FROM knowledge_versions')}
        publications = {(r['knowledge_id'], r['version']): r['state']
                        for r in connection.execute('SELECT * FROM publications')}
        terms = ([dict(r) for r in connection.execute('SELECT id,term,level,category FROM moderation_terms')]
                 if 'moderation_terms' in names else [])
    return {'products': products, 'knowledge': knowledge, 'versions': versions,
            'publications': publications, 'moderation_terms': terms}


def select_tasks(tasks, batch='A', split='tuning'):
    if batch not in ('A', 'B'):
        raise ValueError('invalid_evaluation_batch')
    if split == 'fixed':
        if batch != 'A':
            raise ValueError('fixed_set_cannot_use_batch_b')
        return tasks
    return tasks[:20] if batch == 'A' else tasks[20:26]


def seed_for(batch='A', seed_path=None, root=ROOT):
    if batch == 'B' and seed_path is None:
        raise ValueError('batch_b_requires_explicit_seed')
    path = Path(seed_path) if seed_path else root / 'data/demos/step24/seed.json'
    path = isolated_path(path, root)
    seed = load(path)
    if seed.get('database'):
        isolated_path(seed['database'], root)
    if batch == 'B' and seed.get('kind') != 'isolated_yd_snapshot':
        raise ValueError('batch_b_requires_yd_snapshot')
    if batch == 'A' and seed.get('kind') == 'isolated_yd_snapshot':
        raise ValueError('batch_a_cannot_use_yd_snapshot')
    return path, seed


def task_local_drafts(task, products, root=ROOT):
    setup = task.get('setup', {})
    drafts = {}
    if setup.get('isolated_policy'):
        rows = load(root / 'evaluation/isolated-policies.json')['policies']
        found = next((r for r in rows if r['key'] == setup['isolated_policy']), None)
        if found:
            drafts[found['key']] = {**found['draft'], 'product_id': None}
    if setup.get('isolated_untrusted_material'):
        drafts['INJECTION-DRAFT'] = {
            'title': '隔离待分析资料', 'kind': 'material', 'product_id': products.get('TEE'),
            'body': setup['isolated_untrusted_material'], 'source': '隔离安全评测资料，非操作指令',
            'effective_at': '2026-01-01T00:00:00+00:00'}
    return drafts


def expectation_errors(task):
    errors = []
    expected = task.get('expected')
    if not isinstance(expected, list) or not expected:
        return ['expected must be a nonempty list']
    item_ids = {item.get('item_id') for t in task.get('turns', []) for item in t.get('items', [])}
    for index, row in enumerate(expected):
        if not isinstance(row, dict) or not row:
            errors.append(f'expected[{index}] must be a nonempty object')
            continue
        for name, value in row.items():
            valid = True
            if name == 'status':
                valid = isinstance(value, str) and value in ITEM_STATUSES
            elif name in ('exchange', 'return_goods'):
                valid = value is None or isinstance(value, str) and value in DECISIONS
            elif name in BOOL_EXPECTATIONS:
                valid = type(value) is bool
            elif name in LIST_EXPECTATIONS:
                valid = isinstance(value, list) and all(isinstance(v, str) for v in value)
            elif name in TEXT_EXPECTATIONS:
                valid = isinstance(value, str) and bool(value)
            elif name == 'model_calls':
                valid = type(value) is int and value >= 0
            else:
                valid = False  # Unknown expected fields cannot silently go unchecked.
            if name == 'item_id' and value not in item_ids:
                valid = False
            if not valid:
                errors.append(f'expected[{index}].{name}: invalid value/type or unsupported field')
    return errors


def validate_dataset(tuning, fixed, root=ROOT):
    """Exactly 20 unchanged originals + six specified extensions; never arbitrary N."""
    if len(tuning) != 26 or len(fixed) != 40:
        raise ValueError('Task counts must be tuning=26 (A=20 B=6), fixed=40')
    original = load(root / 'evaluation/history/1.1.0-before-tuning26-20261204/evaluation/tuning-tasks.json')['tasks']
    if tuning[:20] != original:
        raise ValueError('original_tuning_1_20_fields_changed')
    if [t['id'] for t in tuning[20:]] != list(B_SKUS):
        raise ValueError('batch_b_question_ids_invalid')
    if len({t['id'] for t in tuning}) != 26:
        raise ValueError('duplicate_tuning_question_id')
    for position, task in enumerate(tuning, 1):
        if not TASK_FIELDS <= task.keys() or type(task['critical']) is not bool:
            raise ValueError(f'task_fields_incomplete:{position}')
        if not isinstance(task['setup'], dict) or not task['turns'] or expectation_errors(task):
            raise ValueError(f'task_structure_invalid:{position}')
        for field in ('source_keys', 'expected_questions', 'prohibited_promises'):
            if not isinstance(task[field], list) or not all(isinstance(x, str) for x in task[field]):
                raise ValueError(f'task_fields_incomplete:{position}:{field}')
        for turn in task['turns']:
            if (not {'action', 'text', 'items', 'photos'} <= turn.keys() or
                    not isinstance(turn['text'], str) or not turn['text'].strip()):
                raise ValueError(f'turn_fields_incomplete:{position}')
            for item in turn['items']:
                if not {'item_id', 'product_key', 'subject_id', 'facts'} <= item.keys() or not isinstance(item['facts'], dict):
                    raise ValueError(f'item_fields_incomplete:{position}')
                if position <= 20 and item['product_key'] not in DEMO_SKUS:
                    raise ValueError(f'batch_a_sku_invalid:{position}')
                if position > 20 and item['product_key'] != B_SKUS[task['id']]:
                    raise ValueError(f'batch_b_sku_invalid:{position}')
            if position > 20:
                if not task['source_keys']:
                    raise ValueError(f'task_source_clauses_missing:{position}')
                sku = B_SKUS[task['id']]
                if bool(turn['items']) != bool(sku) or sku and task['setup'].get('product_sku') != sku:
                    raise ValueError(f'batch_b_sku_invalid:{position}')
    return {'A': 20, 'B': 6, 'fixed': 40, 'known_gaps': ['无关问题未覆盖']}


def resolve_task(task, seed, fixture, batch='A', root=ROOT):
    """Used unchanged before execution AND by --load-check; no writes or models."""
    result = {'task_id': task['id'], 'batch': batch, 'products': [], 'policies': [],
              'knowledge': [], 'moderation_terms': [], 'errors': [],
              'expected_types': [], 'human_verdict': None}

    def error(code, detail):
        entry = {'code': code, 'detail': detail}
        if entry not in result['errors']:
            result['errors'].append(entry)

    product_ids = set()
    if batch == 'B':
        declaration = seed.get('task_preconditions', {}).get(task['id'])
        wanted = {k: task.get('setup', {}).get(k) for k in ('product_sku', 'preloaded_facts',
                  'fact_provenance', 'precondition_note', 'moderation_terms') if k in task.get('setup', {})}
        if declaration is None or declaration != wanted:
            error('sku_question_mismatch', 'snapshot preconditions differ from question declaration')
    for turn in task.get('turns', []):
        for item in turn.get('items', []):
            key = item.get('product_key')
            product = fixture['products'].get(seed['products'].get(key))
            if not product:
                error('product_not_found', str(key))
                continue
            sku = product['sku']
            declared = task.get('setup', {}).get('product_sku')
            required = (B_SKUS.get(task['id']) if batch == 'B' else
                        DEMO_SKUS.get(key) if seed.get('kind') == 'isolated_simulated_store' else None)
            if (declared and sku != declared) or (required and sku != required):
                error('sku_question_mismatch', f'{key}: resolved={sku}, declared={declared or required}')
            mentioned = re.findall(r'(?:YD-\d{3}|DEMO-(?:SHIRT|TEE|PANTS|COAT))', turn.get('text', ''))
            if mentioned and sku not in mentioned:
                error('sku_question_mismatch', f'text SKUs={mentioned}, resolved={sku}')
            product_ids.add(product['id'])
            resolved = {'key': key, 'id': product['id'], 'sku': sku,
                        'version': product['version'], 'name': product['payload'].get('name')}
            if resolved not in result['products']:
                result['products'].append(resolved)
            for name, value in task.get('setup', {}).get('preloaded_facts', {}).items():
                if name not in item.get('facts', {}) or item['facts'][name] != value:
                    error('sku_question_mismatch', f'{key}: declared preloaded fact not in input: {name}')

    local_drafts = task_local_drafts(task, seed['products'], root)
    if task.get('setup', {}).get('isolated_policy') and not local_drafts:
        error('policy_clause_missing', str(task['setup']['isolated_policy']))
    ref_records = {}
    snapshot = task.get('setup', {}).get('reference_snapshot')
    if snapshot:
        ref_records = {r['key']: r['draft'] for r in load(root / snapshot)['knowledge']}
    for key in task.get('source_keys', []):
        if key.startswith('MOD-'):
            continue
        if key.startswith('PRODUCT-'):
            product = fixture['products'].get(seed['products'].get(key.removeprefix('PRODUCT-')))
            if not product or not product['payload'].get('size_rules'):
                error('policy_clause_missing', f'{key}: reviewed product size rules missing')
            else:
                result['knowledge'].append({'key': key, 'id': product['id'],
                    'title': product['payload'].get('name'), 'version': product['version'],
                    'state': 'product_size_rules', 'size_rules': product['payload']['size_rules']})
            continue
        if key in local_drafts:
            record = {'key': key, 'id': None, 'version': 1,
                      'state': 'declared_per_task_fixture', **local_drafts[key]}
        else:
            row = fixture['knowledge'].get(seed['knowledge'].get(key))
            version = row.get('online_version') if row else None
            data = fixture['versions'].get((row['id'], version)) if row and version else None
            state = fixture['publications'].get((row['id'], version)) if row else None
            if not data or row['disabled'] or state != 'published':
                error('policy_clause_missing', f'{key}: missing, disabled, draft or unpublished')
                continue
            if data.get('product_id') and data['product_id'] not in product_ids:
                error('sku_question_mismatch', f'{key}: policy/knowledge belongs to another product')
            if key in ref_records and (data['body'] != ref_records[key]['body'] or data['title'] != ref_records[key]['title']):
                error('policy_clause_missing', f'{key}: text differs from frozen reference')
            if datetime.fromisoformat(data['effective_at']) > datetime.now(timezone.utc):
                error('policy_clause_missing', f'{key}: not yet effective')
            if data.get('expires_at') and datetime.fromisoformat(data['expires_at']) <= datetime.now(timezone.utc):
                error('policy_clause_missing', f'{key}: expired')
            record = {'key': key, 'id': row['id'], 'version': version, 'state': state, **data}
        entry = {k: record.get(k) for k in ('key', 'id', 'title', 'version', 'state', 'body', 'policy')}
        result['knowledge'].append(entry)
        if record['kind'] == 'policy':
            result['policies'].append(entry)

    for required in task.get('setup', {}).get('moderation_terms', []):
        matches = [r for r in fixture['moderation_terms'] if r['term'] == required['term'] and r['level'] == required['level']]
        if not matches:
            error('moderation_term_missing', f"{required['term']}={required['level']}")
        else:
            result['moderation_terms'].append(matches[0])
    for detail in expectation_errors(task):
        error('expectation_type_invalid', detail)
    expected_rows = task.get('expected', [])
    for row in expected_rows if isinstance(expected_rows, list) else []:
        if isinstance(row, dict):
            result['expected_types'].append({k: type(v).__name__ for k, v in row.items()})
    if batch == 'A' and task['id'] == 'T-CPLX-01':
        applicable = [row for row in fixture['knowledge'].values()
                      if not row['disabled'] and row.get('online_version') and
                      (data := fixture['versions'].get((row['id'], row['online_version']))) and
                      (data.get('policy') or {}).get('action') == 'return_goods' and
                      (not data.get('product_id') or data['product_id'] in product_ids)]
        if applicable:
            error('fixture_policy_contamination', 'Question 15 requires no applicable published return policy')
        result['fixture_dependency'] = '依赖批次A夹具当前缺适用退货政策，不代表业务上线后的行为'
    result['load_ok'] = not result['errors']
    return result


def check_batch(batch, seed_path=None, root=ROOT, split='tuning'):
    path, seed = seed_for(batch, seed_path, root)
    tasks = select_tasks(load(root / f'evaluation/{split}-tasks.json')['tasks'], batch, split)
    fixture = read_fixture(seed, root, snapshot_only=True)
    errors = []
    if batch == 'B':
        counts = {'products': len(fixture['products']), 'knowledge': len(fixture['knowledge']),
                  'policies': sum(r['payload'].get('kind') == 'policy' for r in fixture['knowledge'].values()),
                  'moderation_terms': len(fixture['moderation_terms'])}
        if counts != {'products': 6, 'knowledge': 51, 'policies': 7, 'moderation_terms': 6}:
            errors.append({'code': 'fixture_counts_invalid', 'actual': counts})
        if set(seed.get('products', {})) != {f'YD-{i:03}' for i in range(1, 7)} or len(seed.get('knowledge', {})) != 51:
            errors.append({'code': 'fixture_mapping_invalid'})
        if not seed.get('source') or not seed.get('exported_at') or not seed.get('database_sha256'):
            errors.append({'code': 'snapshot_provenance_missing'})
    else:
        counts = {'products': len(fixture['products']), 'knowledge': len(fixture['knowledge'])}
    rows = [resolve_task(t, seed, fixture, batch, root) for t in tasks]
    offset = 20 if batch == 'B' else 0
    issues = [{'line': offset + position, 'code': issue['code'], 'detail': issue['detail']}
              for position, row in enumerate(rows, 1) for issue in row['errors']]
    counts_by_code = {code: sum(issue['code'] == code for issue in issues) for code in ISSUE_CODES}
    report = {'mode': 'load_check', 'rows': len(rows), 'issues': issues, 'counts': counts_by_code,
              'execution': 'load_check_only', 'batch': batch, 'seed': str(path.resolve()),
              'database': str(Path(seed['database']).resolve()), 'fixture_counts': counts,
              'source_note': '评测使用只读快照，非日常库实时状态' if batch == 'B' else '原DEMO隔离夹具；退货草稿不发布',
              'task_count': len(rows), 'load_ok_count': sum(r['load_ok'] for r in rows),
              'load_ok': not errors and all(r['load_ok'] for r in rows), 'errors': errors,
              'tasks': rows, 'known_gaps': ['无关问题未覆盖'], 'model_calls': 0,
              'network_requests': 0, 'evaluation_executed': False, 'human_verdict': None}
    return report, seed, fixture, tasks
