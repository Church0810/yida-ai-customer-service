import time
import threading
from uuid import uuid4
from sqlalchemy import select
from fastapi.testclient import TestClient
from app.contracts import Question,InquiryItem,ItemResult
from app.replies import ReplyBatch
from app import storage as s
from test_step16_replies import setup

def completed(jobs,cv,rid):
    until=time.monotonic()+3
    while time.monotonic()<until:
        row=jobs.read(cv,rid)
        if row['state'] not in ('queued','running'):return row
        time.sleep(.01)
    raise AssertionError('job did not terminate')

def reply(question,status='answered'):
    return ReplyBatch(items=[ItemResult(item_id=i.item_id,product_id=i.product_id,subject_id=i.subject_id,status=status,body='隔离工程结果') for i in question.items])

def test_idempotency_and_http_history(app_env):
    client,db,_,app=app_env;p,_,q=setup(db);cv=client.post('/api/conversations').json()['id']
    calls=[]
    def compose(*args,**kw):calls.append(1);return reply(args[4])
    app.state.services.jobs.composer=compose
    url=f'/api/conversations/{cv}/questions'
    for _ in range(2):assert client.post(url,json=q.model_dump(mode='json')).status_code==202
    row=completed(app.state.services.jobs,cv,str(q.request_id))
    assert row['state']=='completed' and len(calls)==1
    assert len(client.get(f'/api/conversations/{cv}').json()['messages'])==2
    q.text='不同内容';assert client.post(url,json=q.model_dump(mode='json')).status_code==409
    with TestClient(app,headers={'Origin':'http://testserver'}) as other:
        assert other.get(f'/api/conversations/{cv}/requests/{q.request_id}').status_code==404

def test_order_and_no_db_write_lock(app_env):
    _,db,_,app=app_env;p,cv,q=setup(db);jobs=app.state.services.jobs;order=[];ready=threading.Event();release=threading.Event()
    def compose(*args,**kw):
        current=args[4];order.append(current.text)
        if current.text=='first':ready.set();release.wait(2)
        return reply(current)
    jobs.composer=compose;q.text='first';jobs.submit(cv['id'],q);assert ready.wait(2)
    # Write during inference must succeed.
    with db.transaction() as c:s.insert(c,s.conversations,visitor_id='another')
    q2=q.model_copy(deep=True);q2.request_id=uuid4();q2.text='second';q2.context_version=jobs.read(cv['id'],str(q.request_id))['context_version']
    jobs.submit(cv['id'],q2);release.set()
    assert completed(jobs,cv['id'],str(q2.request_id))['state']=='completed'
    assert order==['first','second']

def test_takeover_discards_late_results(app_env):
    _,db,_,app=app_env;p,cv,q=setup(db);jobs=app.state.services.jobs;ready=threading.Event();release=threading.Event()
    def compose(*args,**kw):ready.set();release.wait(2);return reply(args[4])
    jobs.composer=compose;jobs.submit(cv['id'],q);assert ready.wait(2)
    with db.transaction() as c:s.update(c,s.conversations,cv['id'],state='human')
    release.set();assert completed(jobs,cv['id'],str(q.request_id))['state']=='cancelled'
    with db.transaction() as c:assert not c.execute(select(s.messages).where(s.messages.c.role=='assistant')).first()

def test_review_and_completed_results_atomic(app_env):
    _,db,_,app=app_env;p,cv,q=setup(db);jobs=app.state.services.jobs
    q.items.append(InquiryItem(item_id='b',product_id=p['id'],subject_id='another'))
    def compose(*args,**kw):
        result=reply(args[4]);result.items[1].status='human_review';return result
    jobs.composer=compose;jobs.submit(cv['id'],q)
    row=completed(jobs,cv['id'],str(q.request_id))
    assert row['answer']['conversation_state']=='waiting_human'
    assert [i['status'] for i in row['answer']['items']]==['answered','human_review']
    with db.transaction() as c:
        assert s.get(c,s.conversations,cv['id'])['state']=='waiting_human'
        assert len(c.execute(select(s.item_results)).all())==2

def test_restart_interrupts_without_inference(app_env):
    _,db,_,app=app_env;p,cv,q=setup(db)
    with db.transaction() as c:s.insert(c,s.requests,id=str(q.request_id),conversation_id=cv['id'],state='running',context_version=1,sequence=1)
    app.state.services.jobs.recover()
    assert app.state.services.jobs.read(cv['id'],str(q.request_id))['state']=='interrupted'

def test_expired_deadline_preserves_partial_and_blocks_late(app_env,monkeypatch):
    _,db,_,app=app_env;p,cv,q=setup(db);jobs=app.state.services.jobs
    import app.jobs as module
    original=module.Deadline
    monkeypatch.setattr(module,'Deadline',lambda _:original(.03))
    q.items.append(InquiryItem(item_id='b',product_id=p['id'],subject_id='another'))
    def compose(*args,**kw):
        item=reply(args[4]).items[0];kw['on_item'](item);time.sleep(.09);return reply(args[4])
    jobs.composer=compose;jobs.submit(cv['id'],q)
    row=completed(jobs,cv['id'],str(q.request_id));assert [i['status'] for i in row['answer']['items']]==['answered','need_info']
    time.sleep(.1)
    with db.transaction() as c:assert len(c.execute(select(s.messages).where(s.messages.c.role=='assistant')).all())==1

def test_different_conversations_can_process_concurrently(app_env):
    _,db,_,app=app_env;p,cv,q=setup(db);jobs=app.state.services.jobs;both=threading.Barrier(2)
    with db.transaction() as c:other=s.insert(c,s.conversations,visitor_id='second')
    def compose(*args,**kw):both.wait(timeout=2);return reply(args[4])
    jobs.composer=compose;jobs.submit(cv['id'],q)
    q2=q.model_copy(deep=True);q2.request_id=uuid4();jobs.submit(other['id'],q2)
    assert completed(jobs,cv['id'],str(q.request_id))['state']=='completed'
    assert completed(jobs,other['id'],str(q2.request_id))['state']=='completed'

def test_disabled_citation_is_not_sent(app_env):
    from app.contracts import Citation
    from datetime import datetime,timezone
    _,db,_,app=app_env;p,cv,q=setup(db);jobs=app.state.services.jobs
    def compose(*args,**kw):
        result=reply(args[4]);result.items[0].citations=[Citation(knowledge_id='missing',version=1,title='失效资料',excerpt='不能发送',effective_at=datetime.now(timezone.utc),source='工程夹具')];return result
    jobs.composer=compose;jobs.submit(cv['id'],q)
    row=completed(jobs,cv['id'],str(q.request_id))
    assert row['answer']['items'][0]['error_code']=='knowledge_changed'
    assert not row['answer']['items'][0]['citations']
