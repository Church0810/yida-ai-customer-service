"""Versioned private catalogue photos and rollback; never model inputs."""
from pathlib import Path
import shutil

from sqlalchemy import select

from app import storage as s, product_images
from app.contracts import ProductDraft
from app.products import read_product
from app.security import fail


def commit(db, product_id, expected_version, images, actor, action, details):
    # Keep the product, immutable snapshot, and audit in one transaction.
    with db.transaction() as connection:
        connection.exec_driver_sql('BEGIN IMMEDIATE')
        current = s.get(connection, s.products, product_id)
        if not current:
            fail('product_not_found', 404)
        if current['version'] != expected_version:
            fail('product_version_conflict', 409)
        draft = ProductDraft.model_validate({**current['payload'], 'images': images})
        product_images.validate_references(db, draft.images)
        payload = draft.model_dump(mode='json')
        version = current['version'] + 1
        connection.execute(s.products.update().where(s.products.c.id == product_id).values(version=version, payload=payload))
        connection.execute(s.product_versions.insert().values(product_id=product_id, version=version, payload=payload))
        s.insert(connection, s.audit_events, actor=actor, action=action, object_id=product_id,
                 payload={'from_version': expected_version, 'to_version': version, **details})
    return {'id': product_id, 'version': version, **payload}


def replace(db, product_id, expected_version, filename, content_type, content, source, actor):
    current = read_product(db, product_id)
    if current['version'] != expected_version:
        fail('product_version_conflict', 409)
    if source not in product_images.SOURCE_ALTS:
        fail('product_photo_source_invalid', 422)
    if len(content) > product_images.PHOTO_MAX_BYTES:
        fail('product_photo_too_large', 413)
    if Path(filename or '').suffix.lower() not in ('.jpg', '.jpeg', '.png'):
        fail('product_photo_format_invalid', 422)
    if content_type not in ('image/jpeg', 'image/png'):
        fail('product_photo_format_invalid', 422)
    image = product_images.store_image(db, filename, content_type, content, kind='photo',
        source=source, uploaded_by=actor, max_bytes=product_images.PHOTO_MAX_BYTES, min_longest_side=800)
    try:
        return commit(db, product_id, expected_version, [image], actor, 'product_photo_replace',
                      {'image_id': image['id'], 'source': source, 'sha256': image['sha256']})
    except Exception:
        # Only remove this uncommitted allocation; never touch historical media.
        shutil.rmtree(product_images.directory(db, image['id']))
        raise


def history(db, product_id):
    read_product(db, product_id)
    with db.transaction() as connection:
        rows = connection.execute(select(s.product_versions).where(
            s.product_versions.c.product_id == product_id).order_by(s.product_versions.c.version.desc())).mappings().all()
    return [{'version': row['version'], 'created_at': row['created_at'],
             'images': row['payload'].get('images', [])} for row in rows]


def rollback(db, product_id, target_version, expected_version, actor):
    with db.transaction() as connection:
        target = connection.execute(select(s.product_versions.c.payload).where(
            s.product_versions.c.product_id == product_id,
            s.product_versions.c.version == target_version)).scalar_one_or_none()
    if target is None:
        fail('product_photo_version_not_found', 404)
    return commit(db, product_id, expected_version, target.get('images', []), actor,
                  'product_photo_rollback', {'restored_from_version': target_version})
