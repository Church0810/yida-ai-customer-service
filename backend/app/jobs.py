"""Single-process persistent queue. Inference never runs inside a DB transaction."""
import hashlib
import json
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime,timezone
from sqlalchemy import select,func,and_,or_
from app import storage as s
from app.adapters import Deadline,ModelError,BoundedExecutor,CALL_REQUEST_ID,new_request_allowance,budget_error_message
from app.contracts import Question,ItemsUpdate,Answer,ItemResult,InquiryItem,GeneralResult
from app.context import update_context,extract_explicit,expire_context,item_products,pending_after_sales_fields
from app.publication import activate_due
from app.replies import compose,ReplyBatch
from app.security import fail
from app.diagnostics import safe_trace
from app import moderation
from app.intent import classify

ACTIVE=('queued','running')


def source_versions(c,product_id):
    """Include the complete relevant rule/script catalogue, even uncited additions."""
    product=s.get(c,s.products,product_id)
    at=datetime.now(timezone.utc)
    rows=c.execute(select(s.knowledge.c.id,s.knowledge.c.online_version,s.knowledge_versions.c.payload).join(s.knowledge_versions,(s.knowledge_versions.c.knowledge_id==s.knowledge.c.id)&(s.knowledge_versions.c.version==s.knowledge.c.online_version)).where(s.knowledge.c.disabled==0)).mappings().all()
    versions=[]
    for row in rows:
        data=row['payload']
        if data.get('kind') not in ('policy','script'):continue
        if data.get('product_id') not in (None,product_id):continue
        if datetime.fromisoformat(data['effective_at'])>at:continue
        if data.get('expires_at') and datetime.fromisoformat(data['expires_at'])<=at:continue
        versions.append((row['id'],row['online_version']))
    return (product['version'] if product else None,sorted(versions))

def message_page(db,id,before=None,limit=30):
    if not 1<=limit<=100:fail('message_page_limit_invalid',422)
    with db.transaction() as c:
        condition=s.messages.c.conversation_id==id
        if before:
            old=s.get(c,s.messages,before)
            if not old or old['conversation_id']!=id:fail('message_cursor_invalid',404)
            condition=and_(condition,or_(s.messages.c.created_at<old['created_at'],and_(s.messages.c.created_at==old['created_at'],s.messages.c.id<old['id'])))
        rows=c.execute(select(s.messages).where(condition).order_by(s.messages.c.created_at.desc(),s.messages.c.id.desc()).limit(limit+1)).mappings().all()
    selected=list(reversed(rows[:limit]))
    return {'messages':[{'id':m['id'],'role':m['role'],'created_at':m['created_at'],**{k:v for k,v in m['payload'].items() if k!='trace'}} for m in selected],
            'message_page':{'has_more':len(rows)>limit,'before':selected[0]['id'] if selected else None}}

def conversation_view(db,id,admin=False,message_limit=None):
    expire_context(db,id)
    with db.transaction() as c:
        row=s.get(c,s.conversations,id)
        if not row:fail('conversation_not_found',404)
        messages=[] if message_limit else c.execute(select(s.messages).where(s.messages.c.conversation_id==id).order_by(s.messages.c.created_at,s.messages.c.id)).mappings().all()
        records=c.execute(select(s.attachments).where(s.attachments.c.conversation_id==id)).mappings().all()
    result={'id':id,'state':row['state'],'context_version':row['context_version'],'items':row['payload'].get('items',[]),
            'general_only':row['payload'].get('general_only',False),
            'review':row['payload'].get('review',{}),
            'messages':[{'id':m['id'],'role':m['role'],'created_at':m['created_at'],**{k:v for k,v in m['payload'].items() if k!='trace'}} for m in messages],
            'attachments':[{'id':a['id'],'source_kind':a['payload'].get('source_kind','photo'),'bindings':a['payload'].get('bindings',[])} for a in records]}
    if message_limit:result.update(message_page(db,id,limit=message_limit))
    return result

class JobService:
    def __init__(self,db,settings,services):
        self.db=db;self.settings=settings;self.services=services
        self.composer=compose
        self.lock=threading.RLock();self.active=set();self.closed=False
        self.pool=ThreadPoolExecutor(max_workers=4,thread_name_prefix='yida-jobs')
        self.inference=BoundedExecutor(4);self.deadlines={}
    def recover(self):
        with self.db.transaction() as c:
            c.execute(s.requests.update().where(s.requests.c.state.in_(ACTIVE)).values(state='interrupted'))
    def close(self):
        with self.lock:
            self.closed=True
            for deadline in self.deadlines.values():deadline.cancelled.set()
        self.pool.shutdown(wait=True,cancel_futures=True)
        self.inference.close()
    def read(self,conversation_id,request_id,admin=False):
        with self.db.transaction() as c:row=s.get(c,s.requests,request_id)
        if not row or row['conversation_id']!=conversation_id:fail('request_not_found',404)
        data={'request_id':row['id'],'state':row['state'],'context_version':row['context_version'],'answer':row['payload'].get('answer'),'error':row['payload'].get('error'),'timing':row['payload'].get('timing'),'intent':row['payload'].get('intent')}
        if admin:data['trace']=safe_trace(row['payload'].get('trace',{}))
        return data
    def submit(self,conversation_id,question):
        if len(question.attachment_ids)>self.settings.max_images_per_message:fail('image_count_exceeded',422)
        request_id=str(question.request_id)
        digest=hashlib.sha256(json.dumps(question.model_dump(mode='json'),sort_keys=True,ensure_ascii=False).encode()).hexdigest()
        with self.lock:
            if self.closed:fail('service_stopping',503)
            with self.db.transaction() as c:
                existing=s.get(c,s.requests,request_id)
                cv=s.get(c,s.conversations,conversation_id)
            if existing:
                if existing['conversation_id']!=conversation_id:fail('request_not_found',404)
                if existing['payload'].get('digest')!=digest:fail('request_content_conflict',409)
                return self.read(conversation_id,request_id)
            if not cv:fail('conversation_not_found',404)
            if cv['state']=='ended':fail('conversation_ended',409)
            if question.context_version!=cv['context_version']:fail('context_version_conflict',409)
            # Context validation also rejects spoofed image/admin facts or supplement counts.
            followups={i.item_id:pending_after_sales_fields(self.db,conversation_id,i.item_id) for i in question.items}
            prepared,_=extract_explicit(question.text,question.items,request_id,question.context_version,
                item_products(self.db,question.items),followups)
            state=update_context(self.db,conversation_id,ItemsUpdate(context_version=question.context_version,items=prepared))
            q=question.model_copy(deep=True)
            q.context_version=state['context_version']
            q.items=[InquiryItem.model_validate(i) for i in state['items']]
            from app.vision import validate_question_images
            try:validate_question_images(self.db,conversation_id,q)
            except ModelError as exc:
                if exc.code=='attachment_not_found':fail('attachment_not_found',404)
                raise
            with self.db.transaction() as c:
                c.exec_driver_sql('BEGIN IMMEDIATE')
                cv=s.get(c,s.conversations,conversation_id)
                if cv['context_version']!=q.context_version:fail('context_version_conflict',409)
                if cv['state']=='ended':fail('conversation_ended',409)
                sequence=c.execute(select(func.coalesce(func.max(s.requests.c.sequence),0)).where(s.requests.c.conversation_id==conversation_id)).scalar_one()+1
                state='queued' if cv['state']=='ai' else 'completed'
                screening=moderation.evaluate(c,q.text)
                tags=moderation.record(c,cv,request_id,screening)
                payload={'question':q.model_dump(mode='json'),'digest':digest,'general_only':not q.items,'screening':screening,'intent':classify(q.text),'followup_fields':followups,
                         'submitted_context_version':question.context_version}
                s.update(c,s.conversations,conversation_id,payload={**cv['payload'],'tags':tags,'general_only':not q.items and cv['payload'].get('general_only',True)})
                if state=='completed':payload['error']='human_only'
                payload['trace_nodes']=[{'kind':'intent','timestamp':s.now(),'data':payload['intent']}]
                s.insert(c,s.requests,id=request_id,conversation_id=conversation_id,state=state,context_version=q.context_version,sequence=sequence,payload=payload)
                s.insert(c,s.messages,conversation_id=conversation_id,role='user',payload={'request_id':request_id,'text':q.text,'attachment_ids':q.attachment_ids,'general_only':not q.items,'items':[{'item_id':i.item_id,'product_id':i.product_id,'subject_id':i.subject_id} for i in q.items]})
            if state=='queued' and conversation_id not in self.active:
                self.active.add(conversation_id);self.pool.submit(self._drain,conversation_id)
        return self.read(conversation_id,request_id)
    def _drain(self,conversation_id):
        try:
            while not self.closed:
                with self.db.transaction() as c:
                    row=c.execute(select(s.requests).where(s.requests.c.conversation_id==conversation_id,s.requests.c.state=='queued').order_by(s.requests.c.sequence)).mappings().first()
                    if row:s.update(c,s.requests,row['id'],state='running')
                if not row:break
                try:self._run(dict(row))
                except Exception:
                    # Do not expose provider text or silently abandon a RUNNING job.
                    with self.db.transaction() as c:
                        current=s.get(c,s.requests,row['id'])
                        if current and current['state'] in ACTIVE:s.update(c,s.requests,row['id'],state='failed',payload={**current['payload'],'error':'processing_failed'})
        finally:
            with self.lock:
                self.active.discard(conversation_id)
                if not self.closed:
                    with self.db.transaction() as c:pending=c.execute(select(s.requests.c.id).where(s.requests.c.conversation_id==conversation_id,s.requests.c.state=='queued')).first()
                    if pending:self.active.add(conversation_id);self.pool.submit(self._drain,conversation_id)
    def _run(self,row):
        business_started=time.monotonic()
        embedding=getattr(self.services,'embedding',getattr(getattr(self.services,'index',None),'embedding',None))
        load_ms_before=getattr(embedding,'load_ms',0.)
        loads_before=getattr(embedding,'load_count',0)
        q=Question.model_validate(row['payload']['question']);request_id=row['id'];conversation_id=row['conversation_id']
        screening=row['payload'].get('screening',{'outcome':'PASS','injection_blocked':False})
        stopped=screening['outcome']=='BLOCK' or screening['injection_blocked']
        if not stopped:activate_due(self.db)
        with self.db.transaction() as c:
            sources={product_id:source_versions(c,product_id) for product_id in ({i.product_id for i in q.items} or {None})}
        elapsed=(datetime.now(timezone.utc)-datetime.fromisoformat(row['created_at'])).total_seconds()
        deadline=Deadline(max(0,(self.settings.image_timeout_seconds if q.attachment_ids else self.settings.text_timeout_seconds)-elapsed));self.deadlines[request_id]=deadline
        partial=[]
        allowance=new_request_allowance(self.settings) if not stopped else None
        def compose_current():
            token=CALL_REQUEST_ID.set(request_id)
            try:
                if stopped:return moderation.stopped_reply(q,screening)
                return self.composer(self.db,self.settings,self.services,conversation_id,q,deadline,allowance,on_item=lambda item:partial.append(item.model_copy(deep=True)))
            finally:CALL_REQUEST_ID.reset(token)
        try:
            batch=compose_current() if stopped else self.inference.run(compose_current,deadline)
        except ModelError as exc:
            completed={i.item_id:i for i in partial}
            message='知识检索尚未就绪，请稍后重试。' if exc.code=='local_model_not_ready' else '本次处理超时或已中断，未能确认结果，请补充信息或申请人工复核。'
            message=budget_error_message(exc.code) or message
            batch=ReplyBatch(items=[completed.get(i.item_id) or ItemResult(item_id=i.item_id,product_id=i.product_id,subject_id=i.subject_id,status='need_info',body=message,error_code=exc.code) for i in q.items])
            if not q.items:batch.general=GeneralResult(status='need_info',body=message,error_code=exc.code)
        finally:
            if allowance is not None:allowance.stop()
            self.deadlines.pop(request_id,None)
        for result in ([batch.general] if batch.general is not None else batch.items):
            if result.error_code=='local_model_not_ready':
                result.status='need_info';result.body='知识检索尚未就绪，请稍后重试。'
        if not stopped:activate_due(self.db)
        if screening['outcome']=='WARN':
            for result in ([batch.general] if batch.general is not None else batch.items):
                result.body=moderation.WARN_PREFIX+'\n'+result.body
        if not stopped:
            for result in ([batch.general] if batch.general is not None else batch.items):
                if result.status=='failed' and result.error_code and (result.error_code=='request_timeout' or result.error_code.startswith(('cloud_','response_'))):
                    result.status='need_info'
        if screening['outcome']!='PASS' or screening['injection_blocked']:
            batch.traces['_input']={'route':'input_gate','moderation':screening['outcome'],'injection_blocked':screening['injection_blocked']}
        with self.db.transaction() as c:
            c.exec_driver_sql('BEGIN IMMEDIATE')
            cv=s.get(c,s.conversations,conversation_id);current=s.get(c,s.requests,request_id)
            if current['state']!='running' or cv['state']!='ai' or cv['context_version']!=q.context_version:
                if current['state']=='running':s.update(c,s.requests,request_id,state='cancelled')
                return
            for item in ([batch.general] if batch.general is not None else batch.items):
                product_id=item.product_id if isinstance(item,ItemResult) else None
                valid=stopped or source_versions(c,product_id)==sources.get(product_id)
                for citation in item.citations:
                    if citation.source_type=='product':
                        p=s.get(c,s.products,citation.knowledge_id)
                        if not p or p['version']!=citation.version:valid=False
                        continue
                    k=s.get(c,s.knowledge,citation.knowledge_id)
                    data=k['payload'] if k else {}
                    if not k or k['disabled'] or k['online_version']!=citation.version:valid=False;break
                    snapshot=c.execute(select(s.knowledge_versions.c.payload).where(s.knowledge_versions.c.knowledge_id==k['id'],s.knowledge_versions.c.version==citation.version)).scalar_one()
                    if snapshot.get('expires_at') and datetime.fromisoformat(snapshot['expires_at'])<=datetime.now(timezone.utc):valid=False;break
                if not valid:
                    item.status='failed';item.error_code='knowledge_changed';item.body='处理期间知识版本已变化，请重新提问。'
                    item.citations=[]
                    if isinstance(item,ItemResult):item.exchange=None;item.return_goods=None;item.size_recommendations=[]
            review={i.item_id:i.body for i in batch.items if i.status=='human_review'}
            state='waiting_human' if review else 'ai'
            answer=Answer(request_id=q.request_id,message_id=s.new_id(),context_version=q.context_version,conversation_state=state,items=batch.items,general=batch.general,general_only=not q.items,moderation=screening['outcome'],injection_blocked=screening['injection_blocked'],execution_mode=batch.execution_mode).validate_for(q)
            raw=answer.model_dump(mode='json')
            for result in batch.items:
                item_db=c.execute(select(s.items.c.id).where(s.items.c.conversation_id==conversation_id,s.items.c.item_key==result.item_id)).scalar_one()
                stored=s.insert(c,s.item_results,request_id=request_id,item_id=item_db,payload=result.model_dump(mode='json'))
                for action in ('exchange','return_goods'):
                    decision=getattr(result,action)
                    if decision:s.insert(c,s.decisions,result_id=stored['id'],payload={'action':action,**decision.model_dump(mode='json')})
            s.insert(c,s.messages,id=answer.message_id,conversation_id=conversation_id,role='assistant',payload={'answer':raw})
            tags=set(cv['payload'].get('tags',[]))
            for inquiry in q.items:
                values={k:v.value for k,v in inquiry.facts.items() if not v.conflict}
                for field,value,label in [('reason','size_mismatch','尺码'),('reason','damage','破损'),('reason','stain','污渍'),('tag_intact',False,'拆吊牌')]:
                    if field in values and values[field]==value:tags.add(label)
                if isinstance(values.get('days_since_delivery'),(int,float)) and values['days_since_delivery']>7:tags.add('超期')
            cv['payload']['tags']=sorted(tags)
            s.update(c,s.conversations,conversation_id,payload=cv['payload'])
            timing={'business_ms':round((time.monotonic()-business_started)*1000,2),'queue_ms':round(elapsed*1000,2),
                    'startup_embedding_load_ms':getattr(embedding,'load_ms',0.),
                    'embedding_load_ms_in_request':round(getattr(embedding,'load_ms',0.)-load_ms_before,2),
                    'embedding_loads_in_request':getattr(embedding,'load_count',0)-loads_before}
            from app.trace import completion_nodes
            s.update(c,s.requests,request_id,state='completed',payload={**current['payload'],'answer':raw,'trace':batch.traces,'timing':timing,
                'trace_nodes':current['payload'].get('trace_nodes',[])+completion_nodes(batch)})
            if review:
                s.update(c,s.conversations,conversation_id,state=state,payload={**cv['payload'],'review':review,'waiting_since':s.now(),'assigned_actor':None})
                s.insert(c,s.human_events,conversation_id=conversation_id,action='auto_review',payload={'items':review,'request_id':request_id})
                s.insert(c,s.review_requests,conversation_id=conversation_id,payload={'status':'open','request_id':request_id,'items':review,'attachment_ids':q.attachment_ids,'context_version':q.context_version,'source':'automatic'})
                from app.human import assign_waiting
                assign_waiting(c,s.get(c,s.conversations,conversation_id),self.settings.staff_max_concurrent)
