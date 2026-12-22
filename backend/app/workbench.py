"""Staff-only workbench metadata, labels and once-per-conversation reminders."""
from datetime import datetime,timezone
import hashlib
from sqlalchemy import select
from app import storage as s
from app.metrics import dt,timeout_for
from app.security import fail
from app.contracts import NoticePreferences,KnowledgeDraft
from app.administration import scoped,actor_identity

def load(db):
    with db.transaction() as c:
        return {key:[dict(r) for r in c.execute(select(table)).mappings().all()] for key,table in [('conversations',s.conversations),('messages',s.messages),('events',s.human_events),('feedback',s.feedback),('qc',s.qc_records),('requests',s.requests)]}

def preferences(db,actor,body=None):
    with db.transaction() as c:
        old=s.get(c,s.staff_preferences,actor)
        if body:
            if old:s.update(c,s.staff_preferences,actor,payload=body.model_dump(mode='json'))
            else:s.insert(c,s.staff_preferences,id=actor,payload=body.model_dump(mode='json'))
            s.insert(c,s.audit_events,actor=actor,action='notice_preferences',object_id=actor,payload={})
            return body.model_dump(mode='json')
    return NoticePreferences.model_validate(old['payload'] if old else {}).model_dump(mode='json')

def list_work(db,actor,*,state=None,query=None,tag=None,product_id=None,from_at=None,to_at=None,assigned_actor=None,verdict=None,at=None):
    at=at or datetime.now(timezone.utc);data=load(db)
    try:
        from_at=dt(from_at) if from_at else None;to_at=dt(to_at) if to_at else None
    except (ValueError,TypeError):fail('workbench_date_invalid',422)
    with db.transaction() as c:reads=c.execute(select(s.staff_reads).where(s.staff_reads.c.actor==actor)).mappings().all()
    seen={r['conversation_id']:r['payload'].get('last_message_id') for r in reads};out=[]
    for cv in data['conversations']:
        p=cv['payload']
        if p.get('admin_test'):continue
        with db.transaction() as c:
            if not scoped(c,cv,actor):continue
        ms=sorted([m for m in data['messages'] if m['conversation_id']==cv['id']],key=lambda m:(dt(m['created_at']),m['id']))
        last=ms[-1] if ms else None;stamp=last['created_at'] if last else cv['created_at']
        buyer=next((m for m in reversed(ms) if m['role']=='user'),None)
        seen_index=next((i for i,m in enumerate(ms) if m['id']==seen.get(cv['id'])),-1)
        unread=bool(buyer and next(i for i,m in enumerate(ms) if m['id']==buyer['id'])>seen_index)
        wait_start=None
        if cv['state'] in ('waiting_human','human') and p.get('waiting_since'):
            try:
                candidate=dt(p['waiting_since'])
                if candidate<=at:wait_start=candidate
            except (ValueError,TypeError,AttributeError):pass
        unread_supplement=bool(unread and wait_start and buyer and dt(buyer['created_at'])>wait_start)
        wait_seconds=int((at-wait_start).total_seconds()) if cv['state']=='waiting_human' and wait_start else None
        timeout=timeout_for(cv,data['messages'],data['events'],at)
        if state=='timeout' and not timeout:continue
        if state=='active' and cv['state'] not in ('ai','human'):continue
        if state and state not in ('timeout','active') and cv['state']!=state:continue
        tags=p.get('tags',[])
        if tag and tag not in tags:continue
        if product_id and product_id not in {i['product_id'] for i in p.get('items',[])}:continue
        if assigned_actor and p.get('assigned_actor')!=assigned_actor:continue
        if from_at and dt(stamp)<dt(from_at):continue
        if to_at and dt(stamp)>=dt(to_at):continue
        if verdict and not any(d.get('status')==verdict for m in ms for i in m['payload'].get('answer',{}).get('items',[]) for d in (i.get('exchange') or {},i.get('return_goods') or {})):continue
        if query and query.lower() not in (' '.join([cv['id'],p.get('note',''),*tags,*[m['payload'].get('text','') for m in ms]])).lower():continue
        out.append(dict(id=cv['id'],state=cv['state'],created_at=cv['created_at'],last_message_at=stamp,unread=unread,unread_supplement=unread_supplement,waiting_seconds=wait_seconds,timeout=timeout,
                        tags=tags,note=p.get('note',''),assigned_actor=p.get('assigned_actor'),items=p.get('items',[]),review=p.get('review',{}),end_reason=p.get('end_reason')))
    return sorted(out,key=lambda r:(r['last_message_at'],r['id']),reverse=True)

def mark_read(db,id,actor,last_message_id=None):
    with db.transaction() as c:
        if not s.get(c,s.conversations,id):fail('conversation_not_found',404)
        if not scoped(c,s.get(c,s.conversations,id),actor):fail('conversation_not_found',404)
        rows=c.execute(select(s.messages).where(s.messages.c.conversation_id==id).order_by(s.messages.c.created_at.desc(),s.messages.c.id.desc())).mappings().all()
        if last_message_id and last_message_id not in {r['id'] for r in rows}:fail('message_not_found',404)
        last_message_id=last_message_id or (rows[0]['id'] if rows else None)
        old=c.execute(select(s.staff_reads).where(s.staff_reads.c.conversation_id==id,s.staff_reads.c.actor==actor)).mappings().first()
        payload={'last_message_id':last_message_id,'read_at':s.now()}
        if old:s.update(c,s.staff_reads,old['id'],payload=payload)
        else:s.insert(c,s.staff_reads,conversation_id=id,actor=actor,payload=payload)
        s.insert(c,s.audit_events,actor=actor,action='conversation_read',object_id=id,payload=payload)
    return {'saved':True}

def metadata(db,id,body,actor):
    with db.transaction() as c:
        cv=s.get(c,s.conversations,id)
        if not cv:fail('conversation_not_found',404)
        if not scoped(c,cv,actor):fail('conversation_not_found',404)
        s.update(c,s.conversations,id,payload={**cv['payload'],**body.model_dump(mode='json')})
        s.insert(c,s.audit_events,actor=actor,action='conversation_metadata',object_id=id,payload=body.model_dump(mode='json'))
    return {'saved':True}

def notices(db,actor,at=None,max_concurrent=5):
    at=at or datetime.now(timezone.utc);prefs=preferences(db,actor)
    if not prefs['enabled']:return {'enabled':False,'sound':False,'items':[]}
    from app.human import dispatch_waiting
    dispatch_waiting(db,max_concurrent,at=at)
    data=load(db);plans=[]
    with db.transaction() as c:
        allowed={cv['id'] for cv in data['conversations'] if scoped(c,cv,actor)}
        is_agent=actor_identity(c,actor)['role']=='agent'
    data={key:[row for row in rows if (row['id'] if key=='conversations' else row['conversation_id']) in allowed] for key,rows in data.items()}
    for cv in data['conversations']:
        if cv['payload'].get('admin_test'):continue
        timeout=timeout_for(cv,data['messages'],data['events'],at)
        if timeout:plans.append((cv['id']+'_timeout',cv['id'],'timeout',{'text':('人工' if timeout['kind']=='human' else 'AI')+'未响应，请查看会话。','threshold_seconds':timeout['threshold']}))
    waiting=[cv for cv in data['conversations'] if cv['state']=='waiting_human' and not cv['payload'].get('admin_test')]
    hour=at.strftime('%Y%m%d%H')
    if len(waiting)>=prefs['backlog_threshold']:plans.append(('backlog_'+hour,None,'backlog',{'text':f'等待人工会话积压 {len(waiting)} 条。'}))
    excluded={cv['id'] for cv in data['conversations'] if cv['payload'].get('admin_test')}
    recent=[r for r in data['requests'] if r['conversation_id'] not in excluded and 0<=(at-dt(r['created_at'])).total_seconds()<=300]
    failures=[r for r in recent if r['state']=='failed' or r['payload'].get('error') not in (None,'human_only') or any(t.get('wording_error') for t in r['payload'].get('trace',{}).values() if isinstance(t,dict))]
    if len(recent)>=3 and len(failures)/len(recent)>=.5:plans.append(('service_'+hour,None,'service',{'text':'最近5分钟模型或处理失败比例较高，请检查服务状态。','failures':len(failures),'requests':len(recent)}))
    with db.transaction() as c:
        c.exec_driver_sql('BEGIN IMMEDIATE')
        for batch in c.execute(select(s.ingest_batches).where(s.ingest_batches.c.state=='failed')).mappings().all():
            plans.append(('ingest_'+batch['id'],None,'knowledge',{'text':'知识入库或发布失败，旧版继续有效。','batch_id':batch['id'],'error':batch['payload'].get('error')}))
        for key,cv_id,kind,payload in plans:
            id=hashlib.sha256(key.encode()).hexdigest()
            if not s.get(c,s.notifications,id):s.insert(c,s.notifications,id=id,conversation_id=cv_id,kind=kind,payload=payload)
        rows=c.execute(select(s.notifications).order_by(s.notifications.c.created_at.desc()).limit(100)).mappings().all()
    rows=[r for r in rows if (not r['payload'].get('recipient') or r['payload']['recipient']==actor) and
        (not is_agent or (not r['payload'].get('manager_only') and (r['conversation_id'] in allowed or r['payload'].get('recipient')==actor)))]
    return {'enabled':True,'sound':prefs['sound'],'items':[{'id':r['id'],'conversation_id':r['conversation_id'],'kind':r['kind'],'created_at':r['created_at'],**r['payload']} for r in rows]}

def qc(db,id,body,actor):
    with db.transaction() as c:
        message=s.get(c,s.messages,body.message_id)
        if not message or message['conversation_id']!=id:fail('feedback_message_not_found',404)
        if not scoped(c,s.get(c,s.conversations,id),actor):fail('conversation_not_found',404)
        result=next((i for i in message['payload'].get('answer',{}).get('items',[]) if i['item_id']==body.item_id),None)
        if not result:fail('item_result_not_found',404)
        payload={**body.model_dump(mode='json'),'actor':actor,'citations':result.get('citations',[]),'request_id':message['payload']['answer'].get('request_id')}
        if body.kind=='policy':
            decision=result.get(body.action or '')
            if not decision or not body.expected:fail('policy_annotation_required',422)
            payload['actual']=decision['status']
        if body.kind=='image':
            o=next((o for o in result.get('observations',[]) if o['image_id']==body.image_id),None)
            if not o or not body.expected_findings:fail('image_annotation_required',422)
            if len(body.expected_findings)>1 and any(x in body.expected_findings for x in ('unknown','no_clear_defect')):fail('image_annotation_conflict',422)
            payload['actual_findings']=o['findings']
        if body.kind=='size' and (not result.get('size_recommendations') or body.accepted is None):fail('size_annotation_required',422)
        record=s.insert(c,s.qc_records,conversation_id=id,payload=payload)
        s.insert(c,s.audit_events,actor=actor,action='qc_record',object_id=id,payload={'record_id':record['id'],'message_id':body.message_id,'item_id':body.item_id})
    return {'id':record['id'],'saved':True}

def gaps(db,actor=None):
    data=load(db);groups={};sources=[]
    if actor:
        with db.transaction() as c:allowed={cv['id'] for cv in data['conversations'] if scoped(c,cv,actor)}
        data={key:[row for row in rows if (row['id'] if key=='conversations' else row['conversation_id']) in allowed] for key,rows in data.items()}
    for q in data['qc']:
        p=q['payload']
        if p.get('issue')=='none':continue
        sources.append((q['id'],q['conversation_id'],p.get('request_id'),p['issue'],p.get('note','')))
    for r in data['requests']:
        if any(isinstance(t,dict) and t.get('route')=='no_match' for t in r['payload'].get('trace',{}).values()):sources.append(('request_'+r['id'],r['conversation_id'],r['id'],'knowledge_gap',''))
    for f in data['feedback']:
        if f['payload'].get('helpful') is False:
            message=next((m for m in data['messages'] if m['id']==f['message_id']),None)
            sources.append(('feedback_'+f['id'],f['conversation_id'],message['payload'].get('answer',{}).get('request_id') if message else None,'inaccurate_answer',f['payload'].get('reason','')))
    excluded={cv['id'] for cv in data['conversations'] if cv['payload'].get('admin_test')}
    for source_id,cv_id,request_id,issue,note in sources:
        if cv_id in excluded:continue
        source=next((m for m in data['messages'] if m['conversation_id']==cv_id and m['role']=='user' and m['payload'].get('request_id')==request_id),None)
        text=source['payload'].get('text','') if source else note
        if not text.strip():continue
        key=''.join(c for c in text.lower() if c.isalnum())
        row=groups.setdefault(key,{'question':text,'issue':issue,'count':0,'source_records':[],'conversation_id':cv_id})
        row['count']+=1;row['source_records'].append(source_id)
    return sorted(groups.values(),key=lambda g:(-g['count'],g['question']))[:100]

def gap_to_draft(db,id,actor):
    gap=next((g for g in gaps(db) if id in g['source_records']),None)
    if not gap:fail('knowledge_gap_not_found',404)
    from app.knowledge import save_knowledge
    with db.transaction() as c:
        c.exec_driver_sql('BEGIN IMMEDIATE')
        old=next((a for a in c.execute(select(s.audit_events).where(s.audit_events.c.action=='gap_to_draft')).mappings().all() if a['payload'].get('source_id')==id),None)
        if old:return {'id':old['object_id'],'status':'draft','reused':True}
        draft=KnowledgeDraft(title='待完善：'+gap['question'][:120],kind='faq',question=gap['question'][:1000],body='待商家补齐有来源的标准答案，当前不可作为已审核答案。',source='知识缺口 '+id,effective_at=datetime.now(timezone.utc))
        record=save_knowledge(db,draft,connection=c)
        s.insert(c,s.audit_events,actor=actor,action='gap_to_draft',object_id=record['id'],payload={'source_id':id,'conversation_id':gap['conversation_id']})
    return record
