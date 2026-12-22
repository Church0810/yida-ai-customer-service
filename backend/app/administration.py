"""Store and staff administration, with explicit synthetic catalogue bootstrap."""
import json
from pathlib import Path
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from app import storage as s
from app.contracts import ProductDraft
from app.products import save_product, list_products
from app.security import password_hash, fail


def accounts(db):
    with db.transaction() as c:
        rows=c.execute(select(s.staff_accounts).order_by(s.staff_accounts.c.username)).mappings().all()
    return [{'id':r['id'],'username':r['username'],'role':r['role'],'active':bool(r['active'])} for r in rows]


def create_account(db,body):
    if body.username=='administrator':fail('username_reserved',422)
    try:
        with db.transaction() as c:
            r=s.insert(c,s.staff_accounts,username=body.username,role=body.role,password_hash=password_hash(body.password))
    except IntegrityError:fail('username_exists',409)
    return {'id':r['id'],'username':body.username,'role':body.role,'active':True}


def disable_account(db,id):
    with db.transaction() as c:
        if not s.get(c,s.staff_accounts,id):fail('account_not_found',404)
        s.update(c,s.staff_accounts,id,active=0)
    return {'disabled':True}


def read_shop(db):
    with db.transaction() as c:r=s.get(c,s.shops,'yida')
    return r['payload'] if r else {'name':'衣答示例服饰','logo':'','service_hours':'','timezone':'Asia/Shanghai','default_greeting':'你好，请选择商品并描述问题。'}


def save_shop(db,body):
    data=body.model_dump(mode='json')
    with db.transaction() as c:
        if s.get(c,s.shops,'yida'):s.update(c,s.shops,'yida',payload=data)
        else:s.insert(c,s.shops,id='yida',payload=data)
    return data


def demo_catalogue(db):
    baseline=Path(__file__).resolve().parents[2]/'docs/sdd/s0-baseline/business-baseline.json'
    existing={p['sku']:p for p in list_products(db,True)}
    result=[]
    for spec in json.loads(baseline.read_text(encoding='utf-8'))['products']:
        if spec['sku'] in existing:
            result.append({'sku':spec['sku'],'id':existing[spec['sku']]['id'],'created':False});continue
        # Deliberately generated demonstration rows. No invented human size rules.
        field='腰围' if spec['category']=='bottom' else '胸围'
        rows=[{'size':size,'measurements':{field:72+4*i if field=='腰围' else 100+4*i,'裤长' if field=='腰围' else '衣长':90+i if field=='腰围' else 65+i}} for i,size in enumerate(spec['sizes'])]
        attrs={**spec['attributes'],'颜色':'/'.join(spec['colors']),'资料来源':spec['source'],
               '尺码来源':'开发者生成演示草稿，非商家实测，未配置人体推荐规则'}
        row=save_product(db,ProductDraft(sku=spec['sku'],name=spec['name'],category=spec['category'],attributes=attrs,
                         measurement_type='garment',circumference='full',unit='cm',size_rows=rows,size_rules=[]))
        result.append({'sku':row['sku'],'id':row['id'],'created':True})
    return {'demo':True,'products':result}


def runtime_summary(settings):
    return dict(staff_max_concurrent=settings.staff_max_concurrent,cloud_calls_enabled=settings.cloud_calls_enabled,text_timeout_seconds=settings.text_timeout_seconds,
                image_timeout_seconds=settings.image_timeout_seconds,max_images_per_message=settings.max_images_per_message,
                max_image_bytes=settings.max_image_bytes,video_retention_days=settings.video_retention_days,configuration_source='服务端环境配置；更改需显式重启，不自动启用收费',
                real_model_acceptance='not_verified',billing='历史费用仍待核对，禁止新增收费')


def actor_identity(c, actor):
    row=s.get(c,s.staff_accounts,actor)
    return {'account_id':actor,'role':row['role'] if row else 'admin'}


def scoped(c, cv, actor):
    return actor_identity(c,actor)['role']!='agent' or cv['payload'].get('assigned_actor')==actor


def staff_presence(db, identity, online, limit=5):
    from app.human import dispatch_waiting
    with db.transaction() as c:
        c.exec_driver_sql('BEGIN IMMEDIATE')
        row=s.get(c,s.staff_accounts,identity['account_id'])
        if row:
            s.update(c,s.staff_accounts,row['id'],payload={**row['payload'],'online':online,'last_seen':s.now()})
            if bool(row['payload'].get('online'))!=online:
                s.insert(c,s.audit_events,actor=row['id'],action='staff_presence',object_id=row['id'],payload={'online':online})
    dispatch_waiting(db,limit)
    return {'online':bool(row and online),'staff_max_concurrent':limit,
            'note':'内置管理员可手动接管；账号坐席通过在线心跳参与分配。' if not row else ''}


def staff_load(db, limit=5):
    from app.human import online_staff
    with db.transaction() as c:return online_staff(c,limit)
