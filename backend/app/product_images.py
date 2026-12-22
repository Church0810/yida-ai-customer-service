"""Private catalogue media. Never stored in conversation attachments or model input."""
from io import BytesIO
import hashlib
from datetime import datetime, timezone
import json
from pathlib import Path
import re
import shutil
from uuid import uuid4

from PIL import Image, ImageDraw

from app.attachments import clean_photo
from app.security import fail

MAX_BYTES = 2 * 1024 * 1024
PHOTO_MAX_BYTES = 10_000_000
SOURCE_ALTS = {'real': '商品实拍图', 'ai_generated': '商品示意图（AI 生成，非实拍）',
               'test_fixture': '工程占位图（非实拍）'}


def directory(db, image_id):
    if not re.fullmatch(r'[a-f0-9]{32}', image_id):
        fail('product_image_not_found', 404)
    parent = Path(db.path).resolve().parent
    root = parent / 'private-product-images'
    target = root / image_id
    if root.is_symlink() or target.is_symlink() or not target.resolve().is_relative_to(parent):
        fail('product_image_not_found', 404)
    return target


def read_metadata(db, image_id):
    folder = directory(db, image_id)
    path = folder / 'metadata.json'
    if path.is_symlink() or not path.is_file():
        fail('product_image_not_found', 404)
    return json.loads(path.read_text('utf-8'))


def validate_references(db, images):
    for image in images:
        meta = read_metadata(db, image.id)
        if meta['kind'] != image.kind:
            fail('product_image_source_mismatch', 422)
        for field in ('source', 'sha256', 'uploaded_by'):
            if getattr(image, field) != meta.get(field):
                fail('product_image_source_mismatch', 422)
        if image.source and image.alt != SOURCE_ALTS[image.source]:
            fail('product_image_source_mismatch', 422)
        if image.source is None and image.alt == SOURCE_ALTS['real']:
            fail('product_image_source_mismatch', 422)
        if image.uploaded_at is None and meta.get('uploaded_at') is not None:
            fail('product_image_source_mismatch', 422)
        if image.uploaded_at is not None and image.uploaded_at.isoformat() != meta.get('uploaded_at'):
            fail('product_image_source_mismatch', 422)
        media_path(db, image.id)


def media_path(db, image_id, original=False):
    folder = directory(db, image_id)
    meta = read_metadata(db, image_id)
    name = meta['original'] if original else 'preview.png'
    path = folder / name
    if path.is_symlink() or path.parent != folder or not path.is_file():
        fail('product_image_not_found', 404)
    return path, meta['mime'] if original else 'image/png'


def store_image(db, filename, content_type, content, *, kind='uploaded', alt='商品图片',
                source=None, uploaded_by=None, max_bytes=MAX_BYTES, min_longest_side=0):
    if len(content) > max_bytes:
        fail('product_image_too_large', 413)
    raw, width, height = clean_photo(filename, content_type, content)
    if max(width, height) < min_longest_side:
        fail('product_photo_resolution_too_small', 422)
    provenance = {}
    if source is not None:
        if source not in SOURCE_ALTS or not uploaded_by:
            fail('product_photo_source_invalid', 422)
        alt = SOURCE_ALTS[source]
        provenance = dict(source=source, sha256=hashlib.sha256(content).hexdigest(),
                          uploaded_at=datetime.now(timezone.utc).isoformat(), uploaded_by=uploaded_by)
    with Image.open(BytesIO(raw)) as image:
        image.thumbnail((1280, 1280))
        preview = BytesIO()
        image.save(preview, format='PNG', optimize=True)
    image_id = uuid4().hex
    folder = directory(db, image_id)
    folder.mkdir(parents=True, exist_ok=False)
    suffix = Path(filename).suffix.lower()
    original = 'original' + suffix
    mime = {'.png':'image/png', '.jpg':'image/jpeg', '.jpeg':'image/jpeg', '.webp':'image/webp'}[suffix]
    try:
        (folder / original).write_bytes(content)
        (folder / 'preview.png').write_bytes(preview.getvalue())
        (folder / 'metadata.json').write_text(json.dumps(dict(
            original=original, mime=mime, kind=kind, width=width, height=height,
            recommended_square=width==height, recommended_minimum=min(width,height)>=800,
            **provenance,
        )), encoding='utf-8')
    except Exception:
        shutil.rmtree(folder)
        raise
    return dict(id=image_id, primary=True, alt=alt, kind=kind, **provenance)


def placeholder(db, sku, category):
    """Local, watermarked engineering illustration; never a product photograph."""
    image = Image.new('RGB', (800,800), '#f1f3f5')
    draw = ImageDraw.Draw(image)
    if category == '裤装':
        draw.polygon([(250,160),(550,160),(575,610),(440,610),(400,340),(360,610),(225,610)], fill='#8795a5')
    else:
        draw.polygon([(280,180),(340,150),(400,210),(460,150),(520,180),(650,330),(565,390),(520,330),(520,610),(280,610),(280,330),(235,390),(150,330)], fill='#8795a5')
    draw.text((40,35), 'YIDA / '+sku, fill='#24384b', font_size=38)
    draw.rectangle((0,665,800,800), fill='#ffffff')
    draw.text((30,685), 'PLACEHOLDER / NOT A PRODUCT PHOTO', fill='#7c3e13', font_size=25)
    draw.text((30,735), 'Local illustration - replace with authorized photo', fill='#374151', font_size=22)
    stream=BytesIO();image.save(stream,format='PNG')
    return store_image(db, sku+'.png', 'image/png', stream.getvalue(),
                       kind='placeholder', alt=sku+' 商品占位示意图（非实拍）')


_DEMO_MEDIA = {f'YD-{i:03d}': f'YD-{i:03d}.webp' for i in range(1, 7)}

def demo_media_path(sku):
    """Built-in demonstration artwork, served only by the catalogue image route."""
    name = _DEMO_MEDIA.get(sku)
    if not name:
        fail('product_image_not_found', 404)
    path = Path(__file__).with_name('catalogue-demo') / name
    if not path.is_file():
        fail('product_image_not_found', 404)
    return path
