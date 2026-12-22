"""S11 isolated HTTP and rules; published synthetic policy, no model claims."""
import io
from uuid import uuid4
from datetime import datetime,timedelta,timezone
import pytest
from PIL import Image
from sqlalchemy import select
from app import storage as s
from app.contracts import KnowledgeDraft,Question,Answer,GeneralResult
from app.knowledge import save_knowledge
from app.publication import publish
from app.metric_service import report
from test_step17_jobs import completed


def store_policy(db,product_id=None):
    draft=KnowledgeDraft(kind='policy',title='七天无理由退货',product_id=product_id,
        body='签收七天内、吊牌完整、未拆洗标、未下水洗涤且保持原样，可申请七天无理由退货。',
        source='S11隔离工程政策，不代表商家承诺',effective_at='2020-01-01T00:00:00Z',
        policy=dict(action='return_goods',combine='all',conditions=[dict(field='tag_intact',op='eq',value=True)],auto_decision=True,reviewed=True,review_note='工程夹具'))
    record=save_knowledge(db,draft)
    publish(db,record['id'],lambda *_:dict(ready=True,fingerprint='explicit-s11-fixture',chunks=[]))
    return record


def ask(client,app,text='',items=None,attachment_ids=None,cv=None):
    cv=cv or client.post('/api/conversations').json()
    body=dict(request_id=str(uuid4()),context_version=cv['context_version'],text=text,items=items or [],attachment_ids=attachment_ids or [])
    response=client.post(f"/api/conversations/{cv['id']}/questions",json=body)
    assert response.status_code==(202 if items else 200),response.text
    result=completed(app.state.services.jobs,cv['id'],body['request_id'])
    assert result['state']=='completed',result
    return cv,body,response,result['answer']


def test_empty_items_http_200_published_policy_and_metrics(app_env):
    client,db,_,app=app_env;record=store_policy(db)
    cv,body,response,answer=ask(client,app,'七天无理由怎么算')
    assert response.status_code==200 and answer['general_only'] and answer['items']==[]
    result=answer['general'];assert result['status']=='answered'
    for word in ('七天','吊牌','洗标','下水','未针对具体商品'):assert word in result['body']
    assert result['citations'][0]['knowledge_id']==record['id']
    assert client.post(f"/api/conversations/{cv['id']}/questions",json=body).status_code==200
    with db.transaction() as c:
        assert s.get(c,s.conversations,cv['id'])['payload']['general_only']
        assert not c.execute(select(s.item_results)).all() and not c.execute(select(s.decisions)).all()
        assert len(c.execute(select(s.messages)).all())==2
    now=datetime.now(timezone.utc)
    metrics=report(db,start=now-timedelta(hours=1),end=now+timedelta(seconds=1),at=now+timedelta(seconds=1))
    assert metrics['metrics']['M-01']['numerator']==metrics['metrics']['M-01']['denominator']==1
    assert metrics['general_only_sessions']==1
    assert metrics['metrics']['M-13']['return_goods']['denominator']==0


@pytest.mark.parametrize('text',['我这个能退吗','洗过还能退吗','身高170体重60穿什么码','这款还有库存吗','明天能发货吗','给我推荐尺码'])
def test_specific_requests_ask_which_product_without_decision(app_env,text):
    client,db,_,app=app_env;store_policy(db)
    answer=ask(client,app,text)[3]
    assert answer['general']['status']=='need_info'
    assert '哪一款' in answer['general']['body'] and not answer['items']
    assert not answer['general']['citations']


def test_general_image_only_is_owned_and_does_not_call_vision(app_env,monkeypatch):
    client,_,_,app=app_env
    def forbidden(*a,**k):raise AssertionError('general must not call product vision')
    monkeypatch.setattr(app.state.services.models,'vision',forbidden)
    cv=client.post('/api/conversations').json();photo=io.BytesIO();Image.new('RGB',(32,32),'white').save(photo,format='PNG')
    uploaded=client.post('/api/attachments',data={'conversation_id':cv['id']},files={'file':('fixture.png',photo.getvalue(),'image/png')})
    assert uploaded.status_code==200,uploaded.text
    id=uploaded.json()['id'];answer=ask(client,app,attachment_ids=[id],cv=cv)[3]
    assert '哪一款' in answer['general']['body']
    other=client.post('/api/conversations').json()
    response=client.post(f"/api/conversations/{other['id']}/questions",json=dict(request_id=str(uuid4()),context_version=1,text='',items=[],attachment_ids=[id]))
    assert response.status_code!=200


@pytest.mark.parametrize('text,phrase',[('怎么洗护','先查看衣物洗标'),('怎么申请退换','退换流程说明'),('客服几点上班','尚未确认客服时段'),('帮我写一篇小说','店铺政策')])
def test_general_allowed_scope_and_boundary(app_env,text,phrase):
    client,_,_,app=app_env
    assert phrase in ask(client,app,text)[3]['general']['body']


def test_empty_text_and_image_remains_invalid(app_env):
    client,*_=app_env;cv=client.post('/api/conversations').json()
    assert client.post(f"/api/conversations/{cv['id']}/questions",json=dict(request_id=str(uuid4()),context_version=1,items=[])).status_code==422


def test_general_contract_cannot_invent_product_result():
    question=Question(request_id=uuid4(),context_version=1,text='通用咨询')
    answer=Answer(request_id=question.request_id,message_id='m',context_version=1,conversation_state='ai',execution_mode='rules',general=GeneralResult(status='answered',body='通用说明'),general_only=True)
    assert answer.validate_for(question)==answer
    with pytest.raises(ValueError):answer.model_copy(update={'general_only':False}).validate_for(question)
