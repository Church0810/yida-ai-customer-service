"""Whole-conversation human handoff; independent item evidence is preserved."""
from sqlalchemy import select
from app import storage as s
from app.security import fail
from app.jobs import conversation_view
from app.diagnostics import request_diagnostic,category_counts,safe_trace
from datetime import datetime,timezone
from app.administration import scoped


def online_staff(c,limit=5,at=None):
    at=at or datetime.now(timezone.utc)
    accounts=c.execute(select(s.staff_accounts).where(s.staff_accounts.c.active==1)).mappings().all()
    conversations=c.execute(select(s.conversations).where(s.conversations.c.state.in_(['human','waiting_human']))).mappings().all()
    rows=[]
    for row in accounts:
        p=row['payload'];last=p.get('last_seen')
        online=bool(p.get('online') and last and 0<=(at-datetime.fromisoformat(last)).total_seconds()<=90)
        load=sum(cv['payload'].get('assigned_actor')==row['id'] for cv in conversations)
        rows.append({'id':row['id'],'username':row['username'],'role':row['role'],'online':online,'load':load,'capacity':limit})
    return sorted(rows,key=lambda r:(r['load'],r['id']))


def assign_waiting(c,cv,limit=5,at=None):
    if cv['state']!='waiting_human' or cv['payload'].get('assigned_actor'):return
    at=at or datetime.now(timezone.utc)
    candidates=[r for r in online_staff(c,limit,at) if r['online'] and r['load']<limit]
    if not candidates:return
    actor=candidates[0]['id'];stamp=at.isoformat()
    payload={**cv['payload'],'assigned_actor':actor,'assigned_at':stamp}
    s.update(c,s.conversations,cv['id'],payload=payload)
    s.insert(c,s.audit_events,actor='system',action='conversation_assign',object_id=cv['id'],payload={'to':actor})
    s.insert(c,s.notifications,conversation_id=cv['id'],kind='assignment',payload={'recipient':actor,'text':'有新会话分配给您，请接管处理。'})


def dispatch_waiting(db,limit=5,at=None):
    at=at or datetime.now(timezone.utc)
    with db.transaction() as c:
        c.exec_driver_sql('BEGIN IMMEDIATE')
        rows=c.execute(select(s.conversations).where(s.conversations.c.state=='waiting_human')
            .order_by(s.conversations.c.created_at,s.conversations.c.id)).mappings().all()
        for cv in rows:
            if cv['payload'].get('admin_test'):continue
            assign_waiting(c,cv,limit,at)
            current=s.get(c,s.conversations,cv['id'])
            waiting=current['payload'].get('waiting_since',cv['created_at'])
            if not current['payload'].get('assigned_actor') and (at-datetime.fromisoformat(waiting)).total_seconds()>300:
                notice_id='unassigned_'+cv['id']+'_'+waiting
                if not s.get(c,s.notifications,notice_id):
                    s.insert(c,s.notifications,id=notice_id,conversation_id=cv['id'],kind='unassigned',
                        payload={'text':'未分配会话已等待超过5分钟，请主管处理。','manager_only':True})


def reassign(db,id,target,identity,limit=5):
    if identity['role'] not in ('admin','supervisor'):fail('manager_required',403)
    with db.transaction() as c:
        c.exec_driver_sql('BEGIN IMMEDIATE')
        cv=s.get(c,s.conversations,id)
        if not cv or cv['payload'].get('admin_test'):fail('conversation_not_found',404)
        if cv['state'] not in ('human','waiting_human'):fail('human_assignment_required',409)
        account=s.get(c,s.staff_accounts,target)
        if not account or not account['active']:fail('staff_not_found',404)
        capacity=next((r for r in online_staff(c,limit) if r['id']==target),None)
        previous=cv['payload'].get('assigned_actor')
        if not capacity or not capacity['online']:fail('staff_offline',409)
        if previous!=target and capacity['load']>=limit:fail('staff_at_capacity',409)
        if previous==target:return {'assigned_actor':target,'state':cv['state']}
        s.update(c,s.conversations,id,payload={**cv['payload'],'assigned_actor':target,'assigned_at':s.now()})
        s.insert(c,s.audit_events,actor=identity['account_id'],action='conversation_reassign',object_id=id,
            payload={'from':previous,'to':target})
        for recipient in {previous,target}-{None}:
            s.insert(c,s.notifications,conversation_id=id,kind='reassignment',payload={
                'recipient':recipient,'from':previous,'to':target,'text':'会话已改派，请查看当前分配。'})
    return {'assigned_actor':target,'state':cv['state']}

def cancel(c,id):
    c.execute(s.requests.update().where(s.requests.c.conversation_id==id,s.requests.c.state.in_(['queued','running'])).values(state='cancelled'))

def transition(db,id,action,actor,review=None,end_reason=None,max_concurrent=5):
    with db.transaction() as c:
        c.exec_driver_sql('BEGIN IMMEDIATE')
        cv=s.get(c,s.conversations,id)
        if not cv:fail('conversation_not_found',404)
        if actor!='visitor' and not scoped(c,cv,actor):fail('conversation_not_found',404)
        state=cv['state'];payload=dict(cv['payload']);target=state
        if action=='review':
            if state=='ended':fail('conversation_ended',409)
            active={i['item_id'] for i in payload.get('items',[])}
            if not set(review.item_ids)<=active:fail('item_not_found',422)
            # The first accepted request fixes the scope of this waiting cycle.
            # Retries, including from another tab, do not create a second queue entry.
            if state in ('waiting_human','human'):return {'state':state}
            reasons={i:review.reason for i in (review.item_ids or active)}
            if not active:reasons['conversation']=review.reason
            payload['review']=reasons
            target='waiting_human';payload['waiting_since']=s.now();payload.pop('assigned_actor',None)
        elif action=='takeover':
            if state=='human':return {'state':state}
            if state=='ended':fail('conversation_ended',409)
            target='human'
            load=sum(r['payload'].get('assigned_actor')==actor and r['id']!=id for r in c.execute(
                select(s.conversations).where(s.conversations.c.state.in_(['human','waiting_human']))).mappings().all())
            if load>=max_concurrent:fail('staff_at_capacity',409)
            payload['assigned_actor']=actor
        elif action=='resume':
            if state not in ('human','waiting_human'):fail('invalid_transition',409)
            target='ai';payload['review']={};payload.pop('assigned_actor',None);payload.pop('waiting_since',None)
        elif action=='end':
            if state=='ended':return {'state':state}
            target='ended'
            payload['end_reason']=end_reason or 'unresolved'
        else:fail('unknown_action',404)
        cancel(c,id)
        s.update(c,s.conversations,id,state=target,payload=payload)
        s.insert(c,s.human_events,conversation_id=id,action=action,payload={'actor':actor,'from':state,'to':target,'review':payload.get('review',{}),**({'reason':payload['end_reason']} if action=='end' else {})})
        s.insert(c,s.audit_events,actor=actor,action='conversation_'+action,object_id=id,payload={'from':state,'to':target})
        if action=='review':s.insert(c,s.review_requests,conversation_id=id,payload={'status':'open','items':payload.get('review',{}),'context_version':cv['context_version'],'source':'buyer','actor':actor})
        if target=='waiting_human':assign_waiting(c,s.get(c,s.conversations,id),max_concurrent)
        if action=='end':
            for record in c.execute(select(s.review_requests).where(s.review_requests.c.conversation_id==id)).mappings().all():
                if record['payload'].get('status')=='open':s.update(c,s.review_requests,record['id'],payload={**record['payload'],'status':'closed','closed_at':s.now(),'closed_by':actor})
        labels={'review':'已申请人工复核，正在等待接入。','takeover':'人工客服已接入。','resume':'已恢复AI接待，旧问题不会自动重跑。','end':'本次会话已结束。'}
        s.insert(c,s.messages,conversation_id=id,role='system',payload={'text':labels[action]})
    return {'state':target}

def human_reply(db,id,body,actor):
    if not body.text.strip():fail('message_blank',422)
    from app.publication import active_knowledge,citation_of
    with db.transaction() as c:cv=s.get(c,s.conversations,id)
    if not cv:fail('conversation_not_found',404)
    with db.transaction() as c:
        if not scoped(c,cv,actor):fail('conversation_not_found',404)
    products={i['product_id'] for i in cv['payload'].get('items',[])}
    published={r['id']:r for product in products|{None} for r in active_knowledge(db,product_id=product) if r['kind']!='script'}
    if not set(body.citation_ids)<=published.keys():fail('knowledge_not_published',409)
    citations=[citation_of(published[k]).model_dump(mode='json') for k in body.citation_ids]
    rendered=body.text+('\n【知识引用】\n'+'\n'.join('「'+c['excerpt']+'」' for c in citations) if citations else '')
    from app.moderation import evaluate
    from app.script_scenes import BANNED
    from app.knowledge import FORBIDDEN_PROMISES
    with db.transaction() as c:
        screening=evaluate(c,rendered)
        blocked=screening['outcome']=='BLOCK' or any(term in rendered for term in (*BANNED,*FORBIDDEN_PROMISES))
        if blocked:s.insert(c,s.audit_events,actor=actor,action='staff_output_blocked',object_id=id,payload={'rule_ids':screening['rule_ids']})
    if blocked:fail('staff_output_forbidden',422)
    with db.transaction() as c:
        c.exec_driver_sql('BEGIN IMMEDIATE')
        cv=s.get(c,s.conversations,id)
        if not cv:fail('conversation_not_found',404)
        if not scoped(c,cv,actor):fail('conversation_not_found',404)
        if cv['state']!='human':fail('human_takeover_required',409)
        # Recheck versions inside the same transaction used for sending.
        for citation in citations:
            k=s.get(c,s.knowledge,citation['knowledge_id'])
            if not k or k['disabled'] or k['online_version']!=citation['version']:fail('knowledge_not_published',409)
            record=published[citation['knowledge_id']];now=datetime.now(timezone.utc)
            if record.get('product_id') and record['product_id'] not in {i['product_id'] for i in cv['payload'].get('items',[])}:fail('knowledge_scope_mismatch',409)
            if datetime.fromisoformat(record['effective_at'])>now or (record.get('expires_at') and datetime.fromisoformat(record['expires_at'])<=now):fail('knowledge_not_published',409)
        row=s.insert(c,s.messages,conversation_id=id,role='staff',payload={'text':rendered,'actor':actor,'citations':citations})
        s.insert(c,s.human_events,conversation_id=id,action='reply',payload={'actor':actor,'message_id':row['id']})
        s.insert(c,s.audit_events,actor=actor,action='human_reply',object_id=id,payload={'message_id':row['id'],'citations':citations})
    return {'id':row['id'],'role':'staff','text':body.text}

def feedback(db,id,body):
    with db.transaction() as c:
        message=s.get(c,s.messages,body.message_id)
        if not message or message['conversation_id']!=id or message['role']!='assistant':fail('feedback_message_not_found',404)
        old=c.execute(select(s.feedback).where(s.feedback.c.conversation_id==id,s.feedback.c.message_id==body.message_id)).mappings().first()
        fields=body.model_dump(mode='json')
        if old:s.update(c,s.feedback,old['id'],payload=fields)
        else:s.insert(c,s.feedback,conversation_id=id,message_id=body.message_id,payload=fields)
    return {'saved':True}

def list_conversations(db,state=None,actor=None):
    with db.transaction() as c:
        rows=c.execute(select(s.conversations).order_by(s.conversations.c.created_at.desc(),s.conversations.c.id)).mappings().all()
        if actor:rows=[r for r in rows if scoped(c,r,actor)]
    # Isolated admin tests never enter the buyer review worklist.
    return [{'id':r['id'],'state':r['state'],'created_at':r['created_at'],'items':r['payload'].get('items',[]),'review':r['payload'].get('review',{})} for r in rows if not r['payload'].get('admin_test') and (not state or r['state']==state)]

def admin_view(db,id):
    result=conversation_view(db,id,admin=True)
    with db.transaction() as c:
        cv=s.get(c,s.conversations,id)
        requests=c.execute(select(s.requests).where(s.requests.c.conversation_id==id).order_by(s.requests.c.sequence)).mappings().all()
        events=c.execute(select(s.human_events).where(s.human_events.c.conversation_id==id).order_by(s.human_events.c.created_at)).mappings().all()
        reviews=c.execute(select(s.review_requests).where(s.review_requests.c.conversation_id==id).order_by(s.review_requests.c.created_at)).mappings().all()
    result['requests']=[{'id':r['id'],'state':r['state'],'trace':safe_trace(r['payload'].get('trace',{})),'diagnostics':request_diagnostic(r)} for r in requests]
    result['diagnostic_counts']=category_counts(requests)
    result['events']=[{'action':e['action'],'created_at':e['created_at'],**e['payload']} for e in events]
    result['review_requests']=[{'id':r['id'],'created_at':r['created_at'],**r['payload']} for r in reviews]
    result.update({k:cv['payload'].get(k,[] if k=='tags' else '') for k in ('tags','note','problem_key','assigned_actor','end_reason')})
    return result
