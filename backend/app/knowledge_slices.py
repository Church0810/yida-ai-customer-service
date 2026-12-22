"""Immutable slice edits, local single-vector retries and complete parent snapshots."""
from copy import deepcopy
from datetime import datetime, timezone
import hashlib

from fastapi import APIRouter, Request, Header
from pydantic import Field
from sqlalchemy import select

from app import storage as s
from app.adapters import Deadline
from app.contracts import DTO, KnowledgeDraft
from app.indexing import IndexService, install_fts, tokenize
from app.knowledge import save_knowledge, validate_knowledge
from app.security import fail


class SliceEdit(DTO):
    text: str=Field(min_length=1,max_length=2000)


def latest(c,id,version):
    return c.execute(select(s.publications).where(s.publications.c.knowledge_id==id,
        s.publications.c.version==version).order_by(s.publications.c.created_at.desc(),s.publications.c.id.desc())).mappings().first()


def artifacts_for_version(artifact,id,version):
    result=deepcopy(artifact)
    for ch in result.get('chunks',[]):
        ch['parent_id']=id;ch['version']=version
    return result


def edit(db,id,chunk_index,text,expected_version,index,actor):
    with db.transaction() as c:
        k=s.get(c,s.knowledge,id)
        if not k:fail('knowledge_not_found',404)
        if k['draft_version']!=expected_version:fail('knowledge_version_conflict',409)
        row=latest(c,id,k['draft_version'])
    if not row or row['payload'].get('index_mode')!='bge_fts5' or not row['payload'].get('ready'):
        fail('knowledge_index_not_ready',409)
    old=row['payload'];chunks=old['chunks']
    if not 0<=chunk_index<len(chunks):fail('knowledge_slice_not_found',404)
    chosen=chunks[chunk_index];start=chosen['body_char_start'];end=chosen['body_char_end']
    if start==end:fail('knowledge_slice_metadata_readonly',422)
    data=deepcopy(k['payload']);data['body']=data['body'][:start]+text+data['body'][end:]
    # Plain slice editing preserves the textual content; block styling is reconstructed
    # as a plain paragraph so body and rich_body can never contradict each other.
    if data.get('rich_body') is not None:data['rich_body']=[{'kind':'paragraph','text':data['body']}]
    draft=validate_knowledge(KnowledgeDraft.model_validate(data))
    data=draft.model_dump(mode='json');version=k['draft_version']+1
    artifact=artifacts_for_version(old,id,version)
    prefix='\n'.join([data['title'],data.get('question') or '',' '.join(data.get('synonyms',[]))])+'\n'
    source_start=len(prefix)+start;source_end=len(prefix)+end
    old_source=old['source']
    if old_source[source_start:source_end]!=k['payload']['body'][start:end]:fail('knowledge_slice_source_mismatch',409)
    artifact['source']=old_source[:source_start]+text+old_source[source_end:]
    delta=len(text)-(end-start)
    for n,ch in enumerate(artifact['chunks']):
        if n==chunk_index:
            ch['text']=old_source[ch['char_start']:source_start]+text+old_source[source_end:ch['char_end']]
            ch['char_end']+=delta
            ch['vector_state']='failed';ch['error_code']='index_prepare_pending';ch.pop('vector',None)
            ch['tokens']=tokenize(ch['text']);ch['fingerprint']=hashlib.sha256(ch['text'].encode()).hexdigest()
        elif n>chunk_index:
            ch['char_start']+=delta;ch['char_end']+=delta
        ch['body_char_start']=max(0,min(len(data['body']),ch['char_start']-len(prefix)))
        ch['body_char_end']=max(0,min(len(data['body']),ch['char_end']-len(prefix)))
        ch['body_excerpt']=data['body'][ch['body_char_start']:ch['body_char_end']]
        ch['context_before']=artifact['source'][max(0,ch['char_start']-40):ch['char_start']] if ch.get('context_before') else ''
    artifact.update(ready=False,slice_edit=True,source_length=len(artifact['source']),
        content_hash=hashlib.sha256(artifact['source'].encode()).hexdigest())
    with db.transaction() as c:
        c.exec_driver_sql('BEGIN IMMEDIATE')
        save_knowledge(db,draft,id,expected_version,connection=c)
        publication=s.insert(c,s.publications,knowledge_id=id,version=version,state='failed',
            fingerprint=artifact['fingerprint'],payload=artifact)
        s.insert(c,s.audit_events,actor=actor,action='knowledge_slice_edit',object_id=id,
            payload={'chunk_index':chunk_index,'version':version,'previous_version':expected_version})
    return retry(db,id,chunk_index,index,actor,version=version,publication_id=publication['id'])


def retry(db,id,chunk_index,index,actor,*,version=None,publication_id=None):
    with db.transaction() as c:
        k=s.get(c,s.knowledge,id)
        if not k:fail('knowledge_not_found',404)
        version=version or k['draft_version']
        if k['draft_version']!=version:fail('knowledge_version_conflict',409)
        row=s.get(c,s.publications,publication_id) if publication_id else latest(c,id,version)
    if not row or not 0<=chunk_index<len(row['payload'].get('chunks',[])):fail('knowledge_slice_not_found',404)
    artifact=deepcopy(row['payload']);target=artifact['chunks'][chunk_index]
    if target.get('vector_state')=='ready':fail('knowledge_slice_not_failed',409)
    code=None
    try:
        if index.embedding.fingerprint!=artifact['fingerprint']:fail('index_rebuild_required',409)
        deadline=Deadline(120)
        if index.embedding.chunks(target['text'],deadline)!=[target['text']]:fail('knowledge_slice_too_long',422)
        vector=index.embedding.encode([target['text']],deadline)[0].tolist()
        index._valid_vectors([vector]);target['vector']=vector
        target['vector_state']='ready';target.pop('error_code',None)
        artifact['ready']=all(ch.get('vector_state')=='ready' for ch in artifact['chunks'])
    except Exception as exc:
        # No raw local/model errors in API payloads.
        from fastapi import HTTPException
        code=exc.detail if isinstance(exc,HTTPException) and exc.detail in ('knowledge_slice_too_long','index_rebuild_required') else 'index_prepare_failed'
        target['vector_state']='failed';target['error_code']=code;artifact['ready']=False
    with db.transaction() as c:
        c.exec_driver_sql('BEGIN IMMEDIATE')
        current=s.get(c,s.knowledge,id);pending=s.get(c,s.publications,row['id'])
        if current['draft_version']!=version:fail('knowledge_version_conflict',409)
        if pending['payload']!=row['payload']:fail('knowledge_slice_version_conflict',409)
        s.update(c,s.publications,row['id'],state='ready' if artifact['ready'] else 'failed',payload=artifact)
        if artifact['ready']:install_fts(c,row['id'],id,version,artifact)
        s.insert(c,s.audit_events,actor=actor,action='knowledge_slice_retry',object_id=id,
            payload={'version':version,'chunk_index':chunk_index,'error':code})
    return {'knowledge_id':id,'version':version,'chunk_index':chunk_index,
        'state':'ready' if artifact['ready'] else 'failed','error':code,'published':False}


def failed(db):
    with db.transaction() as c:
        rows=c.execute(select(s.publications).join(s.knowledge,s.knowledge.c.id==s.publications.c.knowledge_id)
            .where(s.publications.c.version==s.knowledge.c.draft_version,s.publications.c.state=='failed')).mappings().all()
    return [{'knowledge_id':r['knowledge_id'],'version':r['version'],'chunk_index':n,
        'text':ch.get('body_excerpt',ch.get('text','')),'error':ch.get('error_code','index_prepare_failed')}
        for r in rows for n,ch in enumerate(r['payload'].get('chunks',[])) if ch.get('vector_state')=='failed']


def router(db,security,services):
    api=APIRouter()

    @api.get('/admin/knowledge-slices/failed')
    def failures(request:Request):
        security.admin(request)
        return failed(db)

    @api.put('/admin/knowledge/{id}/chunks/{chunk_index}')
    def update(id:str,chunk_index:int,body:SliceEdit,request:Request,if_match:int=Header(...)):
        actor=security.identity(security.admin(request))['account_id']
        return edit(db,id,chunk_index,body.text,if_match,services.index,actor)

    @api.post('/admin/knowledge/{id}/chunks/{chunk_index}/retry')
    def retry_chunk(id:str,chunk_index:int,request:Request):
        actor=security.identity(security.admin(request))['account_id']
        return retry(db,id,chunk_index,services.index,actor)

    return api
