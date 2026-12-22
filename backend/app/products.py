from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from app import storage as s
from app.security import fail
from app.contracts import Citation


SIZE_FIELDS=(
    ('衣长',('length','length_cm','garment_length','garment_length_cm')),
    ('胸围',('chest','chest_cm')),
    ('肩宽',('shoulder','shoulder_cm','shoulder_width','shoulder_width_cm')),
    ('袖长',('sleeve','sleeve_cm','sleeve_length','sleeve_length_cm')),
    ('腰围',('waist','waist_cm')),
    ('臀围',('hip','hip_cm')),
    ('裤长',('pants_length','pants_length_cm','outseam','outseam_cm')),
    ('内缝长',('inseam','inseam_cm')),
)


def size_fields(category):
    if category.strip().lower() not in ('裤装','pants'):
        return SIZE_FIELDS
    length_keys=SIZE_FIELDS[0][1]
    return tuple((label,keys+length_keys if label=='裤长' else keys)
                 for label,keys in SIZE_FIELDS if label!='衣长')


def size_measurement(row,keys):
    return next((row['measurements'][key] for key in keys if key in row['measurements']),None)


def _size_excerpt(product):
    """Render an immutable product version; never expose its configuration JSON."""
    if not product['size_rows']:
        return product['name']+'：该款暂无成衣尺寸表'
    scope='成衣平铺测量，非人体尺寸' if product['measurement_type']=='garment' else '人体尺寸，非成衣尺寸'
    lines=[product['name']+'尺码表（'+scope+'）','单位：厘米。']
    if product['circumference'] in ('full','half'):
        lines.append('围度口径：'+('全围。' if product['circumference']=='full' else '平铺半围。'))
    fields=size_fields(product['category'])
    for row in product['size_rows']:
        dimensions=[]
        for label,keys in fields:
            value=size_measurement(row,keys)
            if value is not None:dimensions.append(label+f'{value:g}'+'厘米')
        lines.append(row['size']+'码：'+('，'.join(dimensions) or '暂无可展示的尺寸字段'))
    # Keep reviewed body-range provenance available for size recommendations,
    # separately from garment measurements, without dumping internal keys.
    for rule in product['size_rules']:
        ranges=[]
        for label,keys,unit in (
            ('身高',('height_cm','height'),'厘米'),
            ('体重',('weight_kg','weight'),'公斤'),
            ('胸围',('chest_cm','chest'),'厘米'),
            ('腰围',('waist_cm','waist'),'厘米'),
            ('臀围',('hip_cm','hip'),'厘米'),
        ):
            bounds=next((rule['ranges'][key] for key in keys if key in rule['ranges']),None)
            if bounds is not None:ranges.append(label+f'{bounds[0]:g}～{bounds[1]:g}'+unit)
        preference={'any':'不限偏好','fitted':'合身','relaxed':'宽松'}[rule['preference']]
        lines.append('审核选码依据：'+rule['size']+'码；'+('，'.join(ranges)+'；' if ranges else '')+'偏好：'+preference+'；来源：'+rule['source'])
    return '\n'.join(lines)[:4000]

def save_product(db,draft,id=None,expected_version=None):
    from app.product_images import validate_references
    validate_references(db,draft.images)
    try:
        with db.transaction() as c:
            if id:
                old=s.get(c,s.products,id)
                if not old: fail('product_not_found',404)
                if expected_version!=old['version']: fail('product_version_conflict',409)
                if 'price' not in draft.model_fields_set:
                    draft=draft.model_copy(update={'price':old['price']})
                version=old['version']+1
                count=c.execute(s.products.update().where(s.products.c.id==id,s.products.c.version==old['version']).values(sku=draft.sku,version=version,price=draft.price,payload=draft.model_dump(mode='json'))).rowcount
                if not count: fail('product_version_conflict',409)
            else:
                version=1
                row=s.insert(c,s.products,sku=draft.sku,version=version,price=draft.price,payload=draft.model_dump(mode='json'))
                id=row['id']
            c.execute(s.product_versions.insert().values(product_id=id,version=version,payload=draft.model_dump(mode='json')))
        return {'id':id,'version':version,**draft.model_dump(mode='json')}
    except IntegrityError:
        fail('duplicate_product_sku',409)

def read_product(db,id):
    with db.transaction() as c: row=s.get(c,s.products,id)
    if not row: fail('product_not_found',404)
    return {'id':row['id'],'version':row['version'],**row['payload']}

def list_products(db,include_inactive=False):
    with db.transaction() as c: rows=c.execute(select(s.products).order_by(s.products.c.created_at,s.products.c.id)).mappings().all()
    return [{'id':r['id'],'version':r['version'],**r['payload']} for r in rows if include_inactive or r['payload'].get('active',False)]

def size_citation(db,id,version):
    with db.transaction() as c:
        row=c.execute(select(s.product_versions).where(s.product_versions.c.product_id==id,s.product_versions.c.version==version)).mappings().one()
    p=row['payload']
    return Citation(source_type='product',knowledge_id=id,version=version,title=p['name']+'尺码与审核规则',
                    excerpt=_size_excerpt(p),effective_at=row['created_at'],source='商品配置不可变版本；规则审核来源见原文')
