"""P9-A copy approval, limited citations and unchanged merchant sizing rules."""
import copy
import json
from pathlib import Path

import pytest
from sqlalchemy import select

import seed_general_faq as seed_script
from app import storage as s
from app.adapters import Deadline
from app.administration import save_shop
from app.contracts import KnowledgeDraft, ProductDraft, ShopUpdate
from app.knowledge import save_knowledge
from app.products import save_product
from app.publication import publish
from app.retrieval import Retriever
from test_s11_general import ask
from test_size_gap import product
from test_step12_retrieval import FakeIndex, candidate
from test_step13_context_sizing import item

ROOT=Path(__file__).resolve().parents[1]
RULE={'size':'L','preference':'fitted','ranges':{'height_cm':[180,190],'weight_kg':[55,70]},'source':'P8 店主确认（隔离测试副本）'}


@pytest.fixture
def faq_env(app_env,monkeypatch):
    client,db,settings,app=app_env
    def forbidden(*args,**kwargs):pytest.fail('P9-A must not call a cloud model')
    monkeypatch.setattr(app.state.services.models,'text',forbidden)
    monkeypatch.setattr(app.state.services.models,'vision',forbidden)
    report=seed_script.seed(db,builder_factory=lambda _:lambda *args:{'ready':True,'fingerprint':'explicit-unit-test-only'})
    assert report['created']==report['published']==12 and report['failed']==0
    yield app_env
    with db.transaction() as c:assert not c.execute(select(s.model_calls)).all()


def add_knowledge(db,**data):
    saved=save_knowledge(db,KnowledgeDraft(source='P9隔离测试',effective_at='2020-01-01T00:00:00Z',**data))
    publish(db,saved['id'],lambda *args:{'ready':True,'fingerprint':'explicit-unit-test-only'})
    return {**saved,'version':1}


def test_approved_copy_removes_only_two_disputed_claims():
    assert '不能单凭身高体重确定尺码' not in seed_script.FAQS[0]['body']
    assert '取决于数据是否落在该款区间内' in seed_script.FAQS[0]['body']
    assert '±' not in seed_script.FAQS[4]['body'] and '具体公差以该款标注为准' in seed_script.FAQS[4]['body']


@pytest.mark.parametrize('query,kind',[('七天无理由能退吗','policy'),('退换申请步骤怎么走','faq')])
def test_retrieval_limits_two_citations_and_separates_process_from_conditions(faq_env,query,kind):
    _,db,*_=faq_env
    policies=[add_knowledge(db,kind='policy',title='七天退货条件'+str(i),body='七天内吊牌完整可申请退货。') for i in range(3)]
    flow=add_knowledge(db,kind='faq',title='退换流程说明补充',body='先说明诉求，由人工核实适用政策。',question='退换申请步骤是什么')
    records=[*policies,flow]
    result=Retriever(db,FakeIndex([candidate(r,0) for r in records])).retrieve(query,None,Deadline(2))
    assert result.mode=='rag' and 0<len(result.citations)<=2
    assert {g['record']['kind'] for g in result.groups}=={kind}
    if kind=='policy':assert len(result.groups)==3
    assert len(Retriever(db,FakeIndex()).policies(None))==3


@pytest.mark.parametrize('with_product',[False,True])
@pytest.mark.parametrize('hours',['工作日 09:00–18:00',''])
def test_service_hours_uses_configuration_even_with_product(faq_env,monkeypatch,with_product,hours):
    client,db,_,app=faq_env
    save_shop(db,ShopUpdate(name='P9隔离店铺',service_hours=hours))
    saved=save_product(db,ProductDraft.model_validate({**product(),'images':[]}))
    def forbidden(*args,**kwargs):pytest.fail('service hours must bypass RAG')
    monkeypatch.setattr(app.state.services.retriever,'retrieve',forbidden)
    result=ask(client,app,'这款客服几点在线',items=[item(product_id=saved['id']).model_dump(mode='json')] if with_product else [])[3]
    answer=result['items'][0] if with_product else result['general']
    assert answer['status']=='answered' and not answer['citations']
    assert (hours or '尚未确认客服时段') in answer['body'] and not answer['questions']


@pytest.mark.parametrize('with_product',[False,True])
def test_process_answer_only_cites_process_faq(faq_env,with_product):
    client,db,_,app=faq_env
    saved=save_product(db,ProductDraft.model_validate({**product(),'images':[]}))
    add_knowledge(db,kind='policy',title='退货七天无理由',body='七天内吊牌完整可申请退货。')
    result=ask(client,app,'退换流程怎么走',items=[item(product_id=saved['id']).model_dump(mode='json')] if with_product else [])[3]
    answer=result['items'][0] if with_product else result['general']
    assert answer['status']=='answered'
    assert [c['title'] for c in answer['citations']]==['退换申请流程']
    assert answer.get('exchange') is None and answer.get('return_goods') is None
    assert '人工核实' in answer['body'] and '不承诺' in answer['body']


@pytest.mark.parametrize('query,title',[('尺码表我看不懂','尺码表怎么看'),('186，67公斤穿多大','选码为何需要身体数据')])
def test_unbound_size_guidance_can_cite_general_faq_without_inventing_size(faq_env,query,title):
    client,_,_,app=faq_env
    result=ask(client,app,query)[3]['general']
    assert [c['title'] for c in result['citations']]==[title]
    assert '建议 L' not in result['body'] and len(result['questions'])<=2


@pytest.mark.parametrize('approved',[False,True],ids=['original-three-rules','p8-approved-four-rules'])
@pytest.mark.parametrize('text,status,sizes',[
    ('身高186cm 体重65kg','answered',['L']),('176/65','answered',['L']),
    ('170/60','answered',['L']),('200/120公斤','human_review',[]),
])
def test_faq_publication_preserves_four_sizing_regressions(faq_env,approved,text,status,sizes):
    client,db,_,app=faq_env
    payload=copy.deepcopy(product());payload['images']=[]
    if approved:payload['size_rules'].append(copy.deepcopy(RULE))
    saved=save_product(db,ProductDraft.model_validate(payload))
    result=ask(client,app,text,items=[item(product_id=saved['id']).model_dump(mode='json')])[3]['items'][0]
    if approved and '186' in text:status,sizes='answered',['L']
    assert result['status']==status and result['size_recommendations']==sizes
    assert len(result['questions'])<=2 and all(c['source_type']=='product' for c in result['citations'])
    assert '不能单凭身高体重确定尺码' not in result['body']
    if status=='human_review':assert '未覆盖' in result['body'] and '差' in result['body']


def test_policy_answer_caps_display_but_preserves_full_decision_evidence(faq_env):
    client,db,_,app=faq_env
    saved=save_product(db,ProductDraft.model_validate({**product(),'images':[]}))
    snapshot=json.loads((ROOT/'evaluation/seeds/yd-20261205.json').read_text('utf-8'))
    for row in snapshot['records']['knowledge']:
        if row['payload']['kind']=='policy':
            payload=copy.deepcopy(row['payload']);payload['product_id']=None
            add_knowledge(db,**{k:v for k,v in payload.items() if k not in ('source','effective_at')})
    result=ask(client,app,'七天无理由能退吗',items=[item(product_id=saved['id']).model_dump(mode='json')])[3]['items'][0]
    assert 0<len(result['citations'])<=2
    assert all(c['title']!='退换申请流程' for c in result['citations'])
    assert result['return_goods'] is not None and result['return_goods']['citations']
    # P1-1 replaces the old exclusion-first display contract. The main clause
    # leads the buyer-facing quote; complete Decision evidence stays unchanged.
    assert result['citations'][0]['title']=='退货：七天无理由'
    assert result['body'].split('相关政策原文：\n')[1].startswith(result['citations'][0]['excerpt'])
    assert result['exchange'] is None
    assert not any('不适用' in c['title'] for c in result['citations'])
    assert '人工' in result['body']
