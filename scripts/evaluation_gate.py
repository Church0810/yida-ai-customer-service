"""Local evidence review and configuration seals. Never creates human judgments."""
import hashlib
import json
import re
import sqlite3
from datetime import datetime, timezone
from decimal import Decimal
from pathlib import Path


def load(path):
    return json.loads(Path(path).read_text(encoding='utf-8'))


def sha(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def value_sha(value):
    return hashlib.sha256(json.dumps(value, ensure_ascii=False, sort_keys=True,
                                     separators=(',', ':')).encode()).hexdigest()


def timestamp():
    return datetime.now(timezone.utc).isoformat()


def local_path(root, name):
    path = (root / name).resolve()
    if not path.is_relative_to(root.resolve()):
        raise ValueError('evidence_path_outside_project')
    return path


def write_new(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open('x', encoding='utf-8') as stream:
        stream.write(json.dumps(value, ensure_ascii=False, indent=2) + '\n')


def capture_configuration(root, settings, seed_path=None, batch='A'):
    """Hash references without revealing fixed questions or sending their labels."""
    from app.probes.cloud import resolve_route
    from app.probes.local_model import read_manifest
    freeze = load(root / 'evaluation/freeze.json')
    for name, expected in freeze['files'].items():
        if sha(local_path(root, name)) != expected:
            raise ValueError('frozen_reference_changed')
    selected_seed = Path(seed_path) if seed_path else root / 'data/demos/step24/seed.json'
    seed = load(selected_seed)
    source = Path(seed['database']).resolve()
    allowed = ((root / 'data/evaluation').resolve() if batch == 'B' else
               (root / 'data/demos').resolve())
    if not source.is_relative_to(allowed):
        raise ValueError('seed_database_outside_isolation')
    # A read-only consistent SQLite snapshot includes any committed WAL contents.
    with sqlite3.connect(source.as_uri() + '?mode=ro', uri=True) as origin:
        with sqlite3.connect(':memory:') as copy:
            origin.backup(copy)
            database_sha = hashlib.sha256(copy.serialize()).hexdigest()
    manifest = read_manifest(settings.embedding_model_path)
    model_config = {k: manifest[k] for k in
                    ('revision', 'dimensions', 'max_tokens', 'query_prefix', 'normalized')}
    files = list((root / 'backend/app').rglob('*.py'))
    files += [root / 'scripts' / name for name in
              ('evaluate-tasks.py', 'evaluation_gate.py', 'evaluation-preflight.py')]
    files += [p for name in ('evaluation_fixtures.py', 'export-evaluation-seed.py')
              if (p := root / 'scripts' / name).exists()]
    files += list((root / 'backend').glob('requirements*.txt'))
    routes = {mode: resolve_route(mode, settings) for mode in ('text', 'vision')}
    return {
        'schema': 1,
        'files_sha256': {p.relative_to(root).as_posix(): sha(p) for p in sorted(files)},
        'reference_freeze_sha256': sha(root / 'evaluation/freeze.json'),
        'seed_descriptor_sha256': sha(selected_seed),
        'seed_database_sha256': database_sha,
        'seed_bundle_sha256': seed['bundle_sha256'],
        'local_model_manifest_sha256': sha(settings.embedding_model_path / 'manifest.json'),
        'local_model_fingerprint': hashlib.sha256(json.dumps(model_config, sort_keys=True).encode()).hexdigest(),
        'routes': {mode: {'endpoint': route.endpoint, 'model': route.model}
                   for mode, route in routes.items()},
        'deadlines_seconds': {'text': 20, 'image': 40},
    }


def report_path(root, run_id):
    if not re.fullmatch(r'[a-z0-9][a-z0-9-]{0,39}', run_id):
        raise ValueError('invalid_run_id')
    return root / f'docs/verification/step25-{run_id}.json'


def task_technical_pass(task):
    if task.get('execution') == 'fault_injected_engineering':
        return True  # Scored only as engineering, never as a real model success.
    if task.get('execution') != 'real_business' or task.get('real_model_required_not_executed'):
        return False
    if task.get('model_errors') or any(u.get('error_code') or u.get('http_status', 200) != 200
                                       for u in task.get('model_usage', [])):
        return False
    for turn in task.get('turns', []):
        if turn.get('state') != 'completed':
            return False
        if any(i.get('error_code') or i.get('status') == 'failed'
               for i in (turn.get('answer') or {}).get('items', [])):
            return False
        if any(t.get('wording_error') or t.get('generated_accepted') is False
               for t in turn.get('trace', {}).values()):
            return False
    traces = [t for turn in task.get('turns', []) for t in turn.get('trace', {}).values()]
    needs_model = any(t.get('route') not in ('faq', 'image_binding') for t in traces)
    if needs_model and not any(u.get('execution') == 'cloud' and u.get('model_requested')
                               for u in task.get('model_usage', [])):
        return False
    return bool(task.get('turns'))


def prepare_review(root, run_id):
    source = report_path(root, run_id)
    report = load(source)
    if not report.get('finished_at') or report.get('real_cloud_enabled_in_process') is not True:
        raise ValueError('finished_real_report_required')
    split = report['split']
    if split not in ('tuning', 'fixed'):
        raise ValueError('invalid_evaluation_split')
    if split == 'fixed':
        gate = root / 'docs/verification/step25-tuning-gate.json'
        if not gate.exists() or report.get('tuning_gate_sha256') != sha(gate):
            raise ValueError('fixed_report_requires_tuning_seal')
    dataset = root / f'evaluation/{split}-tasks.json'
    if sha(dataset) != report['dataset_sha256']:
        raise ValueError('review_dataset_changed')
    references = load(dataset)['tasks']
    actual = report['tasks']
    if [t['id'] for t in actual] != [t['id'] for t in references[:len(actual)]]:
        raise ValueError('review_task_order_changed')
    folder = root / 'docs/evaluation/model25'
    md = folder / f'review-{run_id}.md'
    output = md.with_suffix('.json')
    if md.exists() or output.exists():
        raise ValueError('review_exists_preserve_evidence')
    review = {'schema': 1, 'run_id': run_id, 'split': split, 'created_at': timestamp(),
              'source_report': source.relative_to(root).as_posix(), 'source_sha256': sha(source),
              'dataset_sha256': sha(dataset), 'human_verdict': None,
              'expected_task_count': len(references), 'executed_task_count': len(actual),
              'tasks': []}
    lines = [f'# 第25步实际输出审阅 · {run_id}', '',
             f'{split}：已执行 {len(actual)}/{len(references)}；人工判分均待确认。', '',
             '这是实际业务输出审阅，不是图片参考标注确认。规则兜底、自动检查与人工内容接受不能抹去模型失败。', '',
             f'[原始运行报告](../../verification/{source.name})', '',
             '| 编号 | 自动检查 | 技术状态 | 人工判分 |', '| --- | --- | --- | --- |']
    found = {t['id']: t for t in actual}
    for reference in references:
        task = found.get(reference['id'])
        technical = task_technical_pass(task) if task else False
        lines.append(f'| {reference["id"]} | {"通过" if task and task.get("mechanical_checks_passed") else "未通过" if task else "未执行"} | '
                     f'{"故障注入工程" if task and task["execution"] == "fault_injected_engineering" else "无模型错误" if technical else "失败/未执行"} | 待审 |')
        review['tasks'].append({'id': reference['id'], 'critical': reference['critical'],
                                'executed': task is not None, 'result_sha256': value_sha(task) if task else None,
                                'human_verdict': None})
    for reference in references[:len(actual)]:
        task = found[reference['id']]
        lines += ['', f'## {task["id"]}', '',
                  f'关键任务：{reference["critical"]}；执行类型：{task["execution"]}；耗时：{task["seconds"]}秒。', '',
                  '参考预期（仅供人工评分，未发送模型）：', '',
                  '```json', json.dumps(reference['expected'], ensure_ascii=False, indent=2), '```', '']
        for index, turn in enumerate(reference['turns']):
            lines += [f'### 第{index + 1}轮', '', '用户问题：' + turn['text'], '',
                      '输入商品/穿着者/事实：', '', '```json',
                      json.dumps(turn['items'], ensure_ascii=False, indent=2), '```', '']
            for photo in turn['photos']:
                lines += [f'![{photo["photo_id"]}](../../../evaluation/assets/{photo["photo_id"]}.jpg)', '']
            if index >= len(task['turns']):
                lines += ['本轮未执行。', '']
                continue
            result = task['turns'][index]
            for item in (result.get('answer') or {}).get('items', []):
                lines += [f'实际回复 · 咨询项 {item["item_id"]}：', '',
                          '> ' + item['body'].replace('\n', '\n> '), '',
                          '实际状态、观察与引用：', '', '```json',
                          json.dumps({k: item.get(k) for k in ('status', 'observations', 'citations',
                                     'exchange', 'return_goods', 'size_recommendations', 'error_code')},
                                     ensure_ascii=False, indent=2), '```', '']
        lines += ['自动检查与安全模型记录：', '', '```json',
                  json.dumps({k: task.get(k) for k in ('candidate_checks', 'model_usage', 'model_errors')},
                             ensure_ascii=False, indent=2), '```', '', '人工判分：待确认。', '']
    folder.mkdir(parents=True, exist_ok=True)
    with md.open('x', encoding='utf-8') as stream:
        stream.write('\n'.join(lines) + '\n')
    review['markdown_sha256'] = sha(md)
    write_new(output, review)
    return output


def checked_evidence(root, review_path, event_path):
    review_path = local_path(root, review_path)
    event_path = local_path(root, event_path)
    review, event = load(review_path), load(event_path)
    source = report_path(root, review['run_id'])
    report = load(source)
    if review.get('source_report') != source.relative_to(root).as_posix() or review['source_sha256'] != sha(source):
        raise ValueError('review_source_changed')
    if review.get('markdown_sha256') != sha(review_path.with_suffix('.md')):
        raise ValueError('review_display_changed')
    if (event.get('reviewer') != 'user' or not event.get('verbatim_feedback', '').strip()
            or not event.get('recorded_at') or event.get('run_id') != review['run_id']
            or event.get('review_sha256') != sha(review_path)):
        raise ValueError('actual_user_output_confirmation_required')
    split = report['split']
    dataset = root / f'evaluation/{split}-tasks.json'
    if review['dataset_sha256'] != sha(dataset) or report['dataset_sha256'] != sha(dataset):
        raise ValueError('review_dataset_changed')
    references = load(dataset)['tasks']
    tasks = report.get('tasks', [])
    ids = [t['id'] for t in references]
    if (len(ids) != (20 if split == 'tuning' else 40) or len(set(ids)) != len(ids)
            or [t['id'] for t in tasks] != ids or [t['id'] for t in review['tasks']] != ids
            or report.get('stopped_reason') or not report.get('finished_at')
            or report.get('real_cloud_enabled_in_process') is not True
            or report.get('env_bytes_unchanged') is not True):
        raise ValueError('complete_successful_real_run_required')
    verdicts = event.get('verdicts', {})
    if set(verdicts) != set(ids) or any(type(v) is not bool for v in verdicts.values()):
        raise ValueError('explicit_per_task_human_verdicts_required')
    for reference, task, row in zip(references, tasks, review['tasks']):
        if (row.get('result_sha256') != value_sha(task) or row.get('executed') is not True
                or len(task.get('turns', [])) != len(reference['turns'])
                or task.get('critical') is not reference['critical']
                or (task.get('execution') == 'fault_injected_engineering') != bool(reference['setup'].get('fault'))):
            raise ValueError('review_result_mismatch')
    return report, references, verdicts


def score(report, references, verdicts):
    rows = []
    for reference, task in zip(references, report['tasks']):
        passed = (task.get('mechanical_checks_passed') is True and task_technical_pass(task)
                  and verdicts[task['id']] is True)
        rows.append({'id': task['id'], 'critical': reference['critical'], 'passed': passed,
                     'human_verdict': verdicts[task['id']],
                     'execution': task['execution']})
    count = sum(r['passed'] for r in rows)
    critical = all(r['passed'] for r in rows if r['critical'])
    required = 20 if report['split'] == 'tuning' else 36
    return {'passed': count >= required and critical, 'passed_count': count,
            'task_count': len(rows), 'critical_all_passed': critical, 'tasks': rows,
            'injected_faults_are_engineering_only': True}


def checked_score(root, settings, review_path, event_path):
    report, references, verdicts = checked_evidence(root, review_path, event_path)
    configuration = report.get('evaluation_configuration')
    if not configuration or capture_configuration(root, settings, report.get('seed_descriptor'), report.get('batch', 'A')) != configuration:
        raise ValueError('evaluation_configuration_changed_or_unrecorded')
    if (report.get('reference_freeze_sha256') != configuration['reference_freeze_sha256']
            or report.get('seed_bundle_sha256') != configuration['seed_bundle_sha256']
            or report.get('local_model_fingerprint') != configuration['local_model_fingerprint']
            or report.get('backend_sha256') != {k: v for k, v in configuration['files_sha256'].items()
                                                if k.startswith('backend/app/')}):
        raise ValueError('evaluation_configuration_report_mismatch')
    for task in report['tasks']:
        for usage in task.get('model_usage', []):
            if usage.get('model_requested') and usage['model_requested'] != configuration['routes'][usage['mode']]['model']:
                raise ValueError('evaluation_model_changed')
    result = score(report, references, verdicts)
    result.update(run_id=report['run_id'], split=report['split'], configuration=configuration,
                  source_report=report_path(root, report['run_id']).relative_to(root).as_posix(),
                  source_sha256=sha(report_path(root, report['run_id'])),
                  review_path=local_path(root, review_path).relative_to(root).as_posix(),
                  review_sha256=sha(local_path(root, review_path)),
                  event_path=local_path(root, event_path).relative_to(root).as_posix(),
                  event_sha256=sha(local_path(root, event_path)))
    return result


def check_billing(root):
    ledger = load(root / 'data/evaluation/step25-budget.json')
    spent = Decimal(ledger['spent_cny'])
    if ledger.get('status') != 'ready' or not spent.is_finite() or not 0 <= spent <= 1:
        raise ValueError('evaluation_billing_not_ready')
    return str(spent)


def seal_tuning(root, settings, review_path, event_path):
    result = checked_score(root, settings, review_path, event_path)
    if result['split'] != 'tuning' or not result['passed']:
        raise ValueError('tuning_acceptance_not_passed')
    result.update(created_at=timestamp(), spent_cny_conservative=check_billing(root))
    path = root / 'docs/verification/step25-tuning-gate.json'
    write_new(path, result)
    return path


def validate_tuning_gate(root, settings):
    path = root / 'docs/verification/step25-tuning-gate.json'
    if not path.exists():
        raise ValueError('tuning_prerequisite_not_passed')
    gate = load(path)
    if (gate.get('passed') is not True or not gate.get('review_path') or not gate.get('event_path')):
        raise ValueError('tuning_seal_evidence_missing')
    for key in ('review', 'event'):
        if sha(local_path(root, gate[key + '_path'])) != gate.get(key + '_sha256'):
            raise ValueError('tuning_seal_evidence_changed')
    current = checked_score(root, settings, gate['review_path'], gate['event_path'])
    if current['split'] != 'tuning' or not current['passed']:
        raise ValueError('tuning_acceptance_not_passed')
    for key, value in current.items():
        if gate.get(key) != value:
            raise ValueError('tuning_seal_changed')
    check_billing(root)
    return sha(path)


def finalize_fixed(root, settings, review_path, event_path):
    gate_sha = validate_tuning_gate(root, settings)
    result = checked_score(root, settings, review_path, event_path)
    report = load(report_path(root, result['run_id']))
    if result['split'] != 'fixed' or report.get('tuning_gate_sha256') != gate_sha:
        raise ValueError('fixed_report_requires_tuning_seal')
    result.update(created_at=timestamp(), spent_cny_conservative=check_billing(root),
                  tuning_gate_sha256=gate_sha)
    path = root / f'docs/verification/step25-acceptance-{result["run_id"]}.json'
    write_new(path, result)
    return path
