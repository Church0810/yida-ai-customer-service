"""Offline, explicit-path maintenance. No model generation or configuration export."""
from contextlib import contextmanager, closing
from datetime import datetime, timezone
import hashlib
import json
import math
from pathlib import Path
import re
import shutil
import sqlite3
import tempfile
from uuid import uuid4

from app.local_runtime import RuntimeLease
from app.probes.local_model import read_manifest, sha256
from app.storage import CURRENT_VERSION


class MaintenanceError(ValueError):
    pass


def digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, ensure_ascii=False, separators=(',', ':')).encode()).hexdigest()


def model_identity(path):
    manifest = read_manifest(Path(path))
    config = {key: manifest[key] for key in ('revision', 'dimensions', 'max_tokens', 'query_prefix', 'normalized')}
    return {'manifest_sha256': sha256(Path(path) / 'manifest.json'), 'fingerprint': hashlib.sha256(json.dumps(config, sort_keys=True).encode()).hexdigest(), 'revision': manifest['revision']}


@contextmanager
def connection(path):
    path = Path(path)
    if not path.is_file() or path.is_symlink():
        raise MaintenanceError('database_missing_or_unsafe')
    db = sqlite3.connect(path.resolve().as_uri() + '?mode=rw', uri=True, timeout=2)
    db.row_factory = sqlite3.Row
    db.execute('PRAGMA foreign_keys=ON')
    try:
        yield db
    finally:
        db.close()


def validate_database(db, model):
    if db.execute('PRAGMA integrity_check').fetchone()[0] != 'ok' or db.execute('PRAGMA foreign_key_check').fetchone():
        raise MaintenanceError('database_integrity_failed')
    if db.execute('SELECT max(version) FROM schema_migrations').fetchone()[0] != CURRENT_VERSION:
        raise MaintenanceError('database_schema_mismatch')
    total = 0
    for row in db.execute("SELECT id,payload FROM publications WHERE state IN ('published','scheduled')"):
        data = json.loads(row['payload'])
        if data.get('index_mode') != 'bge_fts5' or data.get('fingerprint') != model['fingerprint'] or data.get('dimensions') != 512:
            raise MaintenanceError('knowledge_index_model_mismatch')
        chunks = data.get('chunks', [])
        if not chunks:
            raise MaintenanceError('knowledge_index_empty')
        expected = []
        for i, chunk in enumerate(chunks):
            vector = chunk['vector']
            if len(vector) != 512 or any(not math.isfinite(v) for v in vector) or abs(sum(v*v for v in vector) - 1) > 0.001:
                raise MaintenanceError('knowledge_vector_invalid')
            expected.append((str(chunk['parent_id']), str(chunk['version']), str(i), chunk['tokens']))
        actual = [tuple(map(str, r)) for r in db.execute('SELECT knowledge_id,version,chunk_index,tokens FROM knowledge_fts WHERE publication_id=? ORDER BY CAST(chunk_index AS INTEGER)', (row['id'],))]
        if actual != expected:
            raise MaintenanceError('knowledge_fts_inconsistent')
        total += 1
    return {'schema': CURRENT_VERSION, 'indexed_publications': total,
            'knowledge': db.execute('SELECT count(*) FROM knowledge').fetchone()[0],
            'conversations': db.execute('SELECT count(*) FROM conversations').fetchone()[0]}


def attachment_filename(row):
    extension=json.loads(row['payload']).get('storage_extension','.png')
    if not re.fullmatch('[a-f0-9]{32}',row['id']) or extension not in ('.png','.jpg','.mp4','.mov'):
        raise MaintenanceError('attachment_id_invalid')
    return row['id']+extension


def attachment_files(db, root):
    root = Path(root).resolve()
    paths = []
    for row in db.execute('SELECT id,payload FROM attachments ORDER BY id'):
        if not re.fullmatch('[a-f0-9]{32}', row['id']):
            raise MaintenanceError('attachment_id_invalid')
        path = root / attachment_filename(row)
        if not path.is_file() or path.is_symlink() or path.resolve().parent != root:
            raise MaintenanceError('attachment_missing_or_unsafe')
        expected = json.loads(row['payload']).get('sha256')
        if not expected or sha256(path) != expected:
            raise MaintenanceError('attachment_hash_mismatch')
        paths.append(path)
    return paths


def inspect(settings):
    with RuntimeLease(settings.database_path), connection(settings.database_path) as db:
        model = model_identity(settings.embedding_model_path)
        return {'passed': True, 'database': validate_database(db, model), 'model': model,
                'attachments': len(attachment_files(db, settings.attachments_dir)), 'cloud_calls': 0}


def _new_destination(destination, source_roots=()):
    destination = Path(destination).absolute()
    if destination.exists() or destination.is_symlink():
        raise MaintenanceError('destination_must_not_exist')
    parent = destination.parent.resolve()
    if not parent.is_dir():
        raise MaintenanceError('destination_parent_missing')
    resolved = parent / destination.name
    for source in source_roots:
        if resolved.is_relative_to(Path(source).resolve()):
            raise MaintenanceError('destination_inside_source')
    return resolved


def backup(settings, destination):
    destination = _new_destination(destination, [settings.attachments_dir, settings.embedding_model_path])
    with RuntimeLease(settings.database_path), connection(settings.database_path) as source:
        model = model_identity(settings.embedding_model_path)
        stats = validate_database(source, model)
        photos = attachment_files(source, settings.attachments_dir)
        with tempfile.TemporaryDirectory(prefix='.yida-backup-', dir=destination.parent) as temporary:
            stage = Path(temporary) / 'bundle'; stage.mkdir()
            with closing(sqlite3.connect(stage / 'database.sqlite3')) as target:
                source.backup(target)
                # Cookies/tokens must never regain authority after restoration.
                target.execute('PRAGMA secure_delete=ON')
                target.execute('DELETE FROM sessions'); target.commit()
                target.execute('VACUUM')
                target.execute('PRAGMA journal_mode=DELETE')
            (stage / 'attachments').mkdir()
            for photo in photos:
                shutil.copyfile(photo, stage / 'attachments' / photo.name)
            registry = registry_path(settings)
            if registry.is_file():
                marked = json.loads(registry.read_text(encoding='utf-8'))
                known = {r[0] for r in source.execute('SELECT id FROM conversations')}
                (stage / 'demo-registry.json').write_text(json.dumps(sorted(set(marked) & known)), encoding='utf-8')
            files = {p.relative_to(stage).as_posix(): sha256(p) for p in stage.rglob('*') if p.is_file()}
            manifest = {'schema': 1, 'created_at': datetime.now(timezone.utc).isoformat(), 'model': model, 'database': stats,
                        'sessions_excluded': True, 'secrets_included': False, 'files': files}
            (stage / 'backup-manifest.json').write_text(json.dumps(manifest, indent=2), encoding='utf-8')
            stage.rename(destination)
    return {'passed': True, 'files': len(files), 'database': stats, 'cloud_calls': 0}


def restore(bundle, destination, model_path):
    bundle = Path(bundle).resolve()
    destination = _new_destination(destination, [bundle, model_path])
    manifest = json.loads((bundle / 'backup-manifest.json').read_text(encoding='utf-8'))
    if manifest.get('schema') != 1 or manifest.get('sessions_excluded') is not True:
        raise MaintenanceError('backup_schema_invalid')
    files = manifest['files']
    if not isinstance(files, dict) or 'database.sqlite3' not in files:
        raise MaintenanceError('backup_inventory_invalid')
    for name, expected in files.items():
        if name not in ('database.sqlite3', 'demo-registry.json') and not re.fullmatch(r'attachments/[a-f0-9]{32}\.(png|jpg|mp4|mov)', name):
            raise MaintenanceError('backup_path_invalid')
        path = bundle / name
        if not path.is_file() or path.is_symlink() or not path.resolve().is_relative_to(bundle) or sha256(path) != expected:
            raise MaintenanceError('backup_hash_or_path_invalid')
    actual = {p.relative_to(bundle).as_posix() for p in bundle.rglob('*') if p.is_file()}
    if actual != set(files) | {'backup-manifest.json'}:
        raise MaintenanceError('backup_unexpected_files')
    model = model_identity(model_path)
    if model != manifest['model']:
        raise MaintenanceError('restore_model_mismatch')
    # Validate and copy privately; nothing is published to destination until complete.
    with tempfile.TemporaryDirectory(prefix='.yida-restore-', dir=destination.parent) as temporary:
        stage = Path(temporary) / 'data'; stage.mkdir()
        (stage / 'attachments').mkdir()
        for name in files:
            shutil.copyfile(bundle / name, stage / name)
            if sha256(stage / name) != files[name]:
                raise MaintenanceError('backup_changed_during_restore')
        with connection(stage / 'database.sqlite3') as db:
            if db.execute('SELECT count(*) FROM sessions').fetchone()[0]:
                raise MaintenanceError('backup_contains_sessions')
            stats = validate_database(db, model)
            attachment_files(db, stage / 'attachments')
        if (stage / 'demo-registry.json').exists():
            (stage / 'demo-registry.json').rename(stage / 'database.sqlite3.demo-conversations.json')
        stage.rename(destination)
    return {'passed': True, 'database': stats, 'sessions_restored': 0, 'cloud_calls': 0,
            'next': 'Set DATABASE_PATH and ATTACHMENTS_DIR explicitly; restart marks old queued/running requests interrupted.'}


def registry_path(settings):
    return Path(str(settings.database_path) + '.demo-conversations.json')


def _ids(ids):
    if not ids or any(not re.fullmatch(r'[a-f0-9]{32}', id) for id in ids) or len(set(ids)) != len(ids):
        raise MaintenanceError('explicit_unique_conversation_ids_required')
    return sorted(ids)


def register_demo(settings, ids):
    ids = _ids(ids)
    with RuntimeLease(settings.database_path), connection(settings.database_path) as db:
        for id in ids:
            if not db.execute("SELECT id FROM conversations WHERE id=? AND state='ended'", (id,)).fetchone():
                raise MaintenanceError('demo_must_exist_and_be_ended')
        path = registry_path(settings)
        existing = json.loads(path.read_text(encoding='utf-8')) if path.exists() else []
        temp = path.with_name(path.name + '.tmp')
        temp.write_text(json.dumps(sorted(set(existing) | set(ids))), encoding='utf-8')
        temp.replace(path)
    return {'registered': ids, 'deleted': 0, 'cloud_calls': 0}


def _cleanup_plan(db, settings, ids):
    registered = json.loads(registry_path(settings).read_text(encoding='utf-8')) if registry_path(settings).is_file() else []
    if not set(ids) <= set(registered):
        raise MaintenanceError('conversation_not_explicitly_registered_demo')
    marks = ','.join('?' for _ in ids)
    rows = list(db.execute(f'SELECT * FROM conversations WHERE id IN ({marks}) ORDER BY id', ids))
    if len(rows) != len(ids) or any(row['state'] != 'ended' for row in rows):
        raise MaintenanceError('cleanup_requires_ended_demo_conversations')
    if db.execute(f"SELECT id FROM requests WHERE conversation_id IN ({marks}) AND state IN ('queued','running')", ids).fetchone():
        raise MaintenanceError('cleanup_has_active_requests')
    clauses = {
        'decisions': f'result_id IN (SELECT id FROM item_results WHERE request_id IN (SELECT id FROM requests WHERE conversation_id IN ({marks})))',
        'observations': f'attachment_id IN (SELECT id FROM attachments WHERE conversation_id IN ({marks}))',
        'item_results': f'request_id IN (SELECT id FROM requests WHERE conversation_id IN ({marks}))',
        **{name: f'conversation_id IN ({marks})' for name in ('staff_reads', 'notifications', 'qc_records', 'review_requests', 'feedback', 'human_events', 'attachments', 'messages', 'requests', 'items', 'subjects')},
        'conversations': f'id IN ({marks})'}
    snapshots = {table: [dict(row) for row in db.execute(f'SELECT * FROM {table} WHERE {where} ORDER BY id', ids)] for table, where in clauses.items()}
    photos = []
    for row in snapshots['attachments']:
        path = Path(settings.attachments_dir) / attachment_filename(row)
        if not re.fullmatch('[a-f0-9]{32}', row['id']) or path.is_symlink() or path.resolve().parent != Path(settings.attachments_dir).resolve():
            raise MaintenanceError('cleanup_attachment_unsafe')
        photos.append({'id': row['id'], 'filename':path.name,'present': path.is_file(), 'sha256': sha256(path) if path.is_file() else None})
    plan = {'conversation_ids': ids, 'rows': {key: len(value) for key, value in snapshots.items()}, 'attachments': photos}
    plan['plan_sha256'] = digest({'plan': plan, 'snapshots': snapshots})
    return plan, clauses


def cleanup(settings, ids, apply_plan=None):
    ids = _ids(ids)
    with RuntimeLease(settings.database_path), connection(settings.database_path) as db:
        db.execute('BEGIN IMMEDIATE')
        plan, clauses = _cleanup_plan(db, settings, ids)
        if apply_plan is None:
            db.rollback()
            return {'dry_run': True, **plan, 'cloud_calls': 0}
        if apply_plan != plan['plan_sha256']:
            raise MaintenanceError('cleanup_plan_changed_run_dry_run_again')
        quarantine = Path(settings.database_path).parent / 'cleanup-quarantine' / uuid4().hex
        moved = []
        try:
            quarantine.mkdir(parents=True)
            for photo in plan['attachments']:
                if photo['present']:
                    source = Path(settings.attachments_dir) / photo['filename']
                    target = quarantine / source.name
                    source.rename(target); moved.append((source, target))
            (quarantine / 'plan.json').write_text(json.dumps(plan), encoding='utf-8')
            for table, where in clauses.items():
                db.execute(f'DELETE FROM {table} WHERE {where}', ids)
            db.commit()
        except BaseException:
            db.rollback()
            for source, target in reversed(moved):
                target.rename(source)
            raise
    return {'dry_run': False, **plan, 'quarantine_id': quarantine.name, 'cloud_calls': 0}
