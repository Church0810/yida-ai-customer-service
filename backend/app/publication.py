"""Prepare outside transactions, then atomically bind immutable content and index."""
from datetime import datetime,timezone
from sqlalchemy import select
from fastapi import HTTPException
from app import storage as s
from app.contracts import KnowledgeDraft, Citation
from app.knowledge import validate_knowledge
from app.security import fail

def publish(db,id,builder):
    if builder is None: fail('index_not_ready',503)
    with db.transaction() as c:
        row=s.get(c,s.knowledge,id)
        if not row: fail('knowledge_not_found',404)
        version=row['draft_version'];data=row['payload']
        existing=c.execute(select(s.publications).where(s.publications.c.knowledge_id==id,s.publications.c.version==version,s.publications.c.state.in_(['published','scheduled']))).mappings().first()
        if existing and not row['disabled']: return {'id':id,'version':version,'status':existing['state']}
        validate_knowledge(KnowledgeDraft.model_validate(data))
        if data['body'].startswith('待商家补齐有来源的标准答案'):fail('knowledge_draft_incomplete',422)
        publication=s.insert(c,s.publications,knowledge_id=id,version=version,state='preparing',payload={})
    try:
        artifact=builder(id,version,data)
        if not artifact.get('ready') or not artifact.get('fingerprint'):
            raise ValueError('incomplete_index')
    except Exception:
        with db.transaction() as c: s.update(c,s.publications,publication['id'],state='failed',payload={'error':'index_prepare_failed'})
        fail('index_prepare_failed',503)
    with db.transaction() as c:
        current=s.get(c,s.knowledge,id)
        pending=s.get(c,s.publications,publication['id'])
        if current['draft_version']!=version or pending['state']!='preparing':
            s.update(c,s.publications,publication['id'],state='cancelled')
            conflict=True
        else:
            effective=datetime.fromisoformat(data['effective_at'])
            expired=data.get('expires_at') and datetime.fromisoformat(data['expires_at'])<=datetime.now(timezone.utc)
            if expired:
                s.update(c,s.publications,publication['id'],state='failed',payload={'error':'knowledge_expired'})
                conflict=True
            else:
                scheduled=effective>datetime.now(timezone.utc)
                state='scheduled' if scheduled else 'published'
                from app.indexing import install_fts
                install_fts(c,publication['id'],id,version,artifact)
                c.execute(s.publications.update().where(s.publications.c.knowledge_id==id,s.publications.c.state=='scheduled').values(state='cancelled'))
                s.update(c,s.publications,publication['id'],state=state,payload=artifact,fingerprint=artifact['fingerprint'])
                s.update(c,s.knowledge,id,disabled=0,**({} if scheduled else {'online_version':version}))
                conflict=False
    if conflict: fail('publication_context_changed',409)
    return {'id':id,'version':version,'status':state}

def activate_due(db,at=None):
    at=at or datetime.now(timezone.utc)
    with db.transaction() as c:
        rows=c.execute(select(s.publications).where(s.publications.c.state=='scheduled')).mappings().all()
        for row in rows:
            content=c.execute(select(s.knowledge_versions.c.payload).where(s.knowledge_versions.c.knowledge_id==row['knowledge_id'],s.knowledge_versions.c.version==row['version'])).scalar_one()
            k=s.get(c,s.knowledge,row['knowledge_id'])
            if k['disabled']:
                s.update(c,s.publications,row['id'],state='cancelled');continue
            if datetime.fromisoformat(content['effective_at'])<=at:
                expired=content.get('expires_at') and datetime.fromisoformat(content['expires_at'])<=at
                s.update(c,s.publications,row['id'],state='expired' if expired else 'published')
                if not expired: s.update(c,s.knowledge,k['id'],online_version=row['version'])
                s.insert(c,s.audit_events,actor='system',action='knowledge_scheduled_expired' if expired else 'knowledge_scheduled_activated',
                    object_id=k['id'],payload={'version':row['version'],'at':at.isoformat()})

def active_knowledge(db,product_id=None,kind=None,at=None):
    at=at or datetime.now(timezone.utc);activate_due(db,at)
    with db.transaction() as c:
        rows=c.execute(select(s.knowledge.c.id,s.knowledge.c.online_version,s.knowledge_versions.c.payload).join(s.knowledge_versions,(s.knowledge_versions.c.knowledge_id==s.knowledge.c.id)&(s.knowledge_versions.c.version==s.knowledge.c.online_version)).where(s.knowledge.c.disabled==0)).mappings().all()
    result=[]
    for row in rows:
        data=row['payload']
        if kind and data['kind']!=kind: continue
        if data.get('product_id') and data['product_id']!=product_id: continue
        if datetime.fromisoformat(data['effective_at'])>at: continue
        if data.get('expires_at') and datetime.fromisoformat(data['expires_at'])<=at: continue
        result.append({'id':row['id'],'version':row['online_version'],**data})
    return result

def citation_of(record):
    return Citation(knowledge_id=record['id'],version=record['version'],title=record['title'],excerpt=record['body'][:4000],effective_at=record['effective_at'],source=record['source'])
