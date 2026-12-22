"""Eight-step, restartable staging; all rows commit together and publish together."""
import hashlib
import json
import threading
import unicodedata
from datetime import datetime,timezone
from fastapi import HTTPException
from pydantic import ValidationError
from sqlalchemy import select
from app import storage as s
from app.contracts import KnowledgeDraft
from app.knowledge import validate_knowledge
from app.indexing import install_fts
from app.security import fail

LOCK=threading.RLock()
ERROR_MAP={'script_variable_forbidden':'E_SCRIPT_BAD_VAR','script_variable_invalid':'E_SCRIPT_BAD_VAR',
           'script_variable_mismatch':'E_SCRIPT_BAD_VAR','script_unverified_promise':'E_SCRIPT_BANNED',
           'knowledge_instruction_forbidden':'E_SCRIPT_BANNED'}


def fingerprint(data):
    return hashlib.sha256(json.dumps(data,ensure_ascii=False,sort_keys=True,separators=(',',':')).encode()).hexdigest()


def normalize(raw):
    data=dict(raw)
    for key in ('title','source','question'):
        if isinstance(data.get(key),str):data[key]=unicodedata.normalize('NFKC',data[key]).strip()
    if isinstance(data.get('body'),str):data['body']=unicodedata.normalize('NFKC',data['body']).strip()
    if data.get('kind')=='product':data['kind']='material'
    return data


def validate(raw,db):
    normalized=normalize(raw)
    if normalized.get('kind')=='policy' and (not normalized.get('policy') or not normalized['policy'].get('conditions')):
        fail('E_POLICY_NO_CONDITION',422)
    draft=validate_knowledge(KnowledgeDraft.model_validate(normalized))
    if draft.kind=='material' and not draft.product_id:fail('E_FIELD_REQUIRED',422)
    if draft.product_id:
        with db.transaction() as c:
            if not s.get(c,s.products,draft.product_id):fail('E_FIELD_REQUIRED',422)
    return draft


def read(db,id):
    with db.transaction() as c:
        row=s.get(c,s.ingest_batches,id)
        if not row:fail('ingest_batch_not_found',404)
        items=c.execute(select(s.ingest_items).where(s.ingest_items.c.batch_id==id).order_by(s.ingest_items.c.row_no)).mappings().all()
    return {'id':id,'state':row['state'],**row['payload'],'items':[{'row_no':r['row_no'],**r['payload']} for r in items]}


def ingest(db,request,builder,*,retry=False):
    content=request.model_dump(mode='json');digest=fingerprint(content)
    with LOCK:
        with db.transaction() as c:
            old=s.get(c,s.ingest_batches,request.batch_id)
            if old:
                if old['fingerprint']!=digest:fail('ingest_batch_content_conflict',409)
                if old['state'] in ('prepared','published') or not retry:return read(db,request.batch_id)
                payload={**old['payload'],'attempts':old['payload'].get('attempts',[])+[{'state':old['state'],'error':old['payload'].get('error')}], 'error':None}
                s.update(c,s.ingest_batches,request.batch_id,state='validating',payload=payload)
                c.execute(s.ingest_items.delete().where(s.ingest_items.c.batch_id==request.batch_id))
            else:
                s.insert(c,s.ingest_batches,id=request.batch_id,state='validating',fingerprint=digest,payload={'request':content,'attempts':[]})
        validated=[];errors=[]
        for row in request.rows:
            try:
                draft=validate(row.data,db)
                validated.append((row,draft.model_dump(mode='json')))
            except (HTTPException,ValidationError) as exc:
                code=exc.detail if isinstance(exc,HTTPException) else 'E_FIELD_REQUIRED'
                errors.append({'row_no':row.row_no,'step':'K3','result':'fail','error_code':ERROR_MAP.get(code,code if str(code).startswith('E_') else 'E_FIELD_REQUIRED')})
        if errors:
            with db.transaction() as c:
                for row in request.rows:
                    error=next((e for e in errors if e['row_no']==row.row_no),None)
                    s.insert(c,s.ingest_items,batch_id=request.batch_id,row_no=row.row_no,payload=error or {'step':'K3','result':'ok','error_code':None})
                current=s.get(c,s.ingest_batches,request.batch_id)
                s.update(c,s.ingest_batches,request.batch_id,state='failed',payload={**current['payload'],'error':'batch_validation_failed','ok_count':len(validated),'fail_count':len(errors),'published_count':0})
            return read(db,request.batch_id)
        plans=[]
        try:
            for row,data in validated:
                with db.transaction() as c:existing=s.get(c,s.knowledge,row.knowledge_id) if row.knowledge_id else None
                if row.knowledge_id and existing is None:fail('knowledge_not_found',404)
                if existing and row.expected_version!=existing['draft_version']:fail('knowledge_version_conflict',409)
                same=bool(existing and fingerprint(existing['payload'])==fingerprint(data))
                version=existing['draft_version'] if same else existing['draft_version']+1 if existing else 1
                id=existing['id'] if existing else s.new_id()
                with db.transaction() as c:
                    reuse=c.execute(select(s.publications).where(s.publications.c.knowledge_id==id,s.publications.c.version==version,s.publications.c.state.in_(['ready','published','scheduled'])).order_by(s.publications.c.created_at.desc())).mappings().first() if same else None
                if reuse and reuse['payload'].get('index_mode')=='bge_fts5':
                    # Encoder preparation warms/validates its pinned model fingerprint.
                    owner=getattr(builder,'__self__',None)
                    if owner and getattr(owner,'embedding',None):
                        from app.adapters import Deadline
                        owner.embedding.chunks('指纹校验',Deadline(30))
                        if reuse['fingerprint']!=owner.embedding.fingerprint:reuse=None
                skipped=bool(reuse and reuse['payload'].get('ready'))
                artifact=reuse['payload'] if skipped else builder(id,version,data)
                if artifact is not None and (not artifact.get('ready') or not artifact.get('fingerprint')):fail('E_PUBLISH_INCOMPLETE',422)
                plans.append(dict(row_no=row.row_no,id=id,version=version,data=data,artifact=artifact,skipped=skipped,same=same,publication_id=reuse['id'] if skipped else None,old_version=existing['draft_version'] if existing else None))
            # K4–K6: a single short transaction persists complete candidates.
            with db.transaction() as c:
                c.exec_driver_sql('BEGIN IMMEDIATE')
                for plan in plans:
                    old=s.get(c,s.knowledge,plan['id'])
                    if plan['old_version'] is not None and (not old or old['draft_version']!=plan['old_version']):fail('knowledge_version_conflict',409)
                    if not plan['skipped']:
                        if old:s.update(c,s.knowledge,plan['id'],draft_version=plan['version'],payload=plan['data'])
                        else:s.insert(c,s.knowledge,id=plan['id'],draft_version=plan['version'],payload=plan['data'])
                        if not plan['same']:c.execute(s.knowledge_versions.insert().values(knowledge_id=plan['id'],version=plan['version'],payload=plan['data']))
                        publication=s.insert(c,s.publications,knowledge_id=plan['id'],version=plan['version'],state='ready',fingerprint=plan['artifact']['fingerprint'],payload=plan['artifact'])
                        install_fts(c,publication['id'],plan['id'],plan['version'],plan['artifact'])
                        plan['publication_id']=publication['id']
                    s.insert(c,s.ingest_items,batch_id=request.batch_id,row_no=plan['row_no'],payload={'step':'K6','result':'ok','knowledge_id':plan['id'],'version':plan['version'],'skipped':plan['skipped'],'publication_id':plan.get('publication_id'),'chunks':len((plan['artifact'] or {}).get('chunks',[])),'warnings':(plan['artifact'] or {}).get('warnings',[])})
                current=s.get(c,s.ingest_batches,request.batch_id)
                s.update(c,s.ingest_batches,request.batch_id,state='prepared',payload={**current['payload'],'error':None,'ok_count':len(plans),'fail_count':0,'skipped':all(p['skipped'] for p in plans),'published_count':0,'reconciliation':{'knowledge':len(plans),'chunks':sum(len((p['artifact'] or {}).get('chunks',[])) for p in plans),'vectors':sum(len((p['artifact'] or {}).get('chunks',[])) for p in plans)}})
        except Exception as exc:
            code=exc.detail if isinstance(exc,HTTPException) else 'E_MODEL_NOT_READY' if len(plans)<len(validated) else 'E_INDEX_PARTIAL'
            with db.transaction() as c:
                current=s.get(c,s.ingest_batches,request.batch_id)
                s.update(c,s.ingest_batches,request.batch_id,state='failed',payload={**current['payload'],'error':str(code),'model_state':'not_ready' if code=='E_MODEL_NOT_READY' else 'unknown','ok_count':0,'fail_count':len(validated),'published_count':0})
                for row,_ in validated:
                    s.insert(c,s.ingest_items,batch_id=request.batch_id,row_no=row.row_no,payload={'step':'K5' if code=='E_MODEL_NOT_READY' else 'K6','result':'fail','error_code':str(code)})
        return read(db,request.batch_id)


def publish_batch(db,id,actor):
    with LOCK,db.transaction() as c:
        c.exec_driver_sql('BEGIN IMMEDIATE')
        batch=s.get(c,s.ingest_batches,id)
        if not batch:fail('ingest_batch_not_found',404)
        if batch['state']=='published':return {'state':'published','id':id}
        if batch['state']!='prepared':fail('E_PUBLISH_INCOMPLETE',409)
        items=c.execute(select(s.ingest_items).where(s.ingest_items.c.batch_id==id)).mappings().all()
        for item in items:
            plan=item['payload']
            knowledge=s.get(c,s.knowledge,plan['knowledge_id'])
            publication=s.get(c,s.publications,plan['publication_id'])
            if not knowledge or knowledge['draft_version']!=plan['version'] or not publication or publication['state'] not in ('ready','published','scheduled') or not publication['payload'].get('ready'):fail('E_PUBLISH_INCOMPLETE',409)
            artifact=publication['payload']
            if artifact.get('index_mode')=='bge_fts5':
                try:
                    from app.indexing import IndexService
                    IndexService(db,None)._valid_vectors([ch['vector'] for ch in artifact['chunks']])
                    if any(ch.get('vector_state','ready')!='ready' for ch in artifact['chunks']):raise ValueError('vector_not_ready')
                except Exception:fail('E_PUBLISH_INCOMPLETE',409)
            data=knowledge['payload'];now=datetime.now(timezone.utc)
            if data['body'].startswith('待商家补齐有来源的标准答案'):fail('knowledge_draft_incomplete',422)
            if data.get('expires_at') and datetime.fromisoformat(data['expires_at'])<=now:fail('E_PUBLISH_INCOMPLETE',409)
            scheduled=datetime.fromisoformat(data['effective_at'])>now
            c.execute(s.publications.update().where(s.publications.c.knowledge_id==knowledge['id'],
                s.publications.c.id!=publication['id'],s.publications.c.state=='scheduled').values(state='cancelled'))
            s.update(c,s.publications,publication['id'],state='scheduled' if scheduled else 'published')
            s.update(c,s.knowledge,knowledge['id'],disabled=0,**({} if scheduled else {'online_version':plan['version']}))
            s.insert(c,s.audit_events,actor=actor,action='knowledge_publish',object_id=knowledge['id'],payload={'batch_id':id,'version':plan['version']})
        s.update(c,s.ingest_batches,id,state='published',payload={**batch['payload'],'published_count':len(items),'finished_at':s.now()})
    return {'state':'published','id':id}


def rollback(db,id,actor):
    from copy import deepcopy
    from app.knowledge_slices import artifacts_for_version
    with db.transaction() as c:
        c.exec_driver_sql('BEGIN IMMEDIATE')
        k=s.get(c,s.knowledge,id)
        if not k:fail('knowledge_not_found',404)
        row=c.execute(select(s.publications).where(s.publications.c.knowledge_id==id,s.publications.c.state=='published',s.publications.c.version< (k['online_version'] or 0)).order_by(s.publications.c.version.desc())).mappings().first()
        if not row or not row['payload'].get('ready'):fail('rollback_version_unavailable',409)
        content=c.execute(select(s.knowledge_versions.c.payload).where(s.knowledge_versions.c.knowledge_id==id,
            s.knowledge_versions.c.version==row['version'])).scalar_one()
        data=deepcopy(content);data['effective_at']=s.now()
        if data.get('expires_at') and datetime.fromisoformat(data['expires_at'])<=datetime.now(timezone.utc):fail('rollback_version_expired',409)
        data=validate_knowledge(KnowledgeDraft.model_validate(data)).model_dump(mode='json')
        version=max(k['draft_version'],k['online_version'] or 0)+1
        artifact=artifacts_for_version(row['payload'],id,version)
        if artifact.get('index_mode')=='bge_fts5':
            from app.indexing import IndexService
            IndexService(db,None)._valid_vectors([ch['vector'] for ch in artifact['chunks']])
        c.execute(s.knowledge_versions.insert().values(knowledge_id=id,version=version,payload=data))
        pub=s.insert(c,s.publications,knowledge_id=id,version=version,state='published',fingerprint=row['fingerprint'],payload=artifact)
        install_fts(c,pub['id'],id,version,artifact)
        c.execute(s.publications.update().where(s.publications.c.knowledge_id==id,s.publications.c.state=='scheduled').values(state='cancelled'))
        s.update(c,s.knowledge,id,draft_version=version,online_version=version,payload=data,disabled=0)
        s.insert(c,s.audit_events,actor=actor,action='knowledge_rollback',object_id=id,payload={'from':k['online_version'],'source_version':row['version'],'to':version})
    return {'id':id,'version':version,'source_version':row['version'],'status':'published'}


def chunks(db,id):
    with db.transaction() as c:
        k=s.get(c,s.knowledge,id)
        if not k:fail('knowledge_not_found',404)
        row=c.execute(select(s.publications).where(s.publications.c.knowledge_id==id).order_by(s.publications.c.version.desc(),s.publications.c.created_at.desc())).mappings().first()
    if not row:return {'knowledge_id':id,'version':k['draft_version'],'chunks':[]}
    return {'knowledge_id':id,'version':row['version'],'source':row['payload'].get('source'),
            'chunks':[{key:value for key,value in ch.items() if key not in ('vector','tokens')} for ch in row['payload'].get('chunks',[])]}
