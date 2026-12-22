"""Rule-gap explanations, readonly coverage and item-scoped facts. No cloud."""
import copy
import importlib.util
import json
from pathlib import Path
from uuid import uuid4

import pytest
from sqlalchemy import select
from app import storage as s
from app.context import extract_explicit
from app.contracts import Fact,InquiryItem,ProductDraft,Question
from app.products import save_product,read_product
from app.size_coverage import analyze_product,covered
from app.sizing import recommend
from test_step17_jobs import completed

ROOT=Path(__file__).resolve().parents[1]
SNAPSHOT=json.loads((ROOT/'evaluation/seeds/yd-20261205.json').read_text(encoding='utf-8'))


def product(sku='YD-001'):
    return copy.deepcopy(next(r['payload'] for r in SNAPSHOT['records']['products'] if r['sku']==sku))


def item(product_id='shirt',item_id='a',subject='me',**values):
    return InquiryItem(item_id=item_id,product_id=product_id,subject_id=subject,facts={
        field:Fact(value=value,source='user',source_id='old',context_version=1) for field,value in values.items()})


def test_186_65_gives_one_weight_reference_without_promising_fit():
    p=product();before=copy.deepcopy(p)
    result=recommend(item(height_cm=186,weight_kg=65),p)
    assert result.status=='answered' and result.size_recommendations==['L']
    assert all(text in result.body for text in ('58–72公斤','L 码可作参考','168–178厘米','衣长和袖长','不保证合身'))
    assert 'XL' not in result.body and not result.questions and p==before


def test_weight_overlap_prefers_center_and_breaks_tie_by_size_table_order():
    p=product();p['size_rules'].reverse()
    result=recommend(item(height_cm=190,weight_kg=60),p)
    assert result.size_recommendations==['L']
    p['size_rules'][-1]['ranges']['weight_kg']=[58,72]
    result=recommend(item(height_cm=190,weight_kg=60),p)
    assert result.size_recommendations==['M']


def test_reference_does_not_bypass_required_waist_and_mentions_pants_measurements():
    p=product('YD-004')
    for rule in p['size_rules']:
        rule['ranges']['waist_cm']=[70,85]
    assert recommend(item(height_cm=200,weight_kg=65),p).status=='need_info'
    assert recommend(item(height_cm=200,weight_kg=65,waist_cm=95),p).status=='human_review'
    result=recommend(item(height_cm=200,weight_kg=65,waist_cm=80),p)
    assert result.status=='answered' and len(result.size_recommendations)==1
    assert '裤长、腰围和臀围' in result.body


def test_170_60_selects_only_l_from_reviewed_overlap():
    result=recommend(item(height_cm=170,weight_kg=60),product())
    assert result.status=='answered' and result.size_recommendations==['L']
    assert result.body=='按本款审核规则，建议 L 码（身高 168–178厘米、体重 58–72公斤）。'


def test_200_120_never_extrapolates_a_size():
    result=recommend(item(height_cm=200,weight_kg=120),product())
    assert result.status=='human_review' and not result.size_recommendations
    assert '未覆盖' in result.body and '差' in result.body and '建议 XL 码' not in result.body


@pytest.mark.parametrize('reference',['YD-001','云感棉衬衫'])
def test_named_multi_item_fact_goes_only_to_unique_item(reference):
    items=[item(),item('coat','b','friend')]
    products={'shirt':{'sku':'YD-001','name':'云感棉衬衫'},'coat':{'sku':'YD-006','name':'羊毛大衣'}}
    parsed,questions=extract_explicit(reference+'身高186cm',items,'new',1,products)
    assert parsed[0].facts['height_cm'].value==186 and not parsed[1].facts and not questions
    assert all(not i.facts for i in items)


@pytest.mark.parametrize('text',['身高186cm','YD-0010 身高186cm','YD-001和YD-006 身高186cm'])
def test_ambiguous_or_partial_sku_never_assigns_across_wearers(text):
    items=[item(),item('coat','b','friend')]
    parsed,questions=extract_explicit(text,items,'new',1,{'shirt':{'sku':'YD-001'},'coat':{'sku':'YD-006'}})
    assert parsed==items and questions==['您指的是哪一件？']


def test_same_value_is_noop_changed_value_requires_confirmation():
    old=item(height_cm=186,weight_kg=65)
    parsed,questions=extract_explicit('身高186cm 体重65kg',[old],'new',2)
    assert parsed==[old] and not questions
    changed,questions=extract_explicit('身高178cm',[old],'new',2)
    assert changed[0].facts['height_cm'].conflict and changed[0].facts['height_cm'].value==186
    assert len(questions)==1 and '确认' in questions[0]
    again,questions2=extract_explicit('身高178cm',changed,'new',2)
    assert again==changed and questions2==questions
    confirmed,questions=extract_explicit('确认身高178cm',changed,'confirmation',3)
    assert confirmed[0].facts['height_cm'].value==178 and not confirmed[0].facts['height_cm'].conflict and not questions


def test_same_product_two_wearers_still_needs_item_clarification():
    items=[item(),item('shirt','b','friend')]
    parsed,questions=extract_explicit('YD-001身高186cm',items,'new',1,{'shirt':{'sku':'YD-001'}})
    assert parsed==items and questions==['您指的是哪一件？']


def test_coverage_rectangles_exactly_represent_uncovered_samples():
    p=product();before=copy.deepcopy(p);report=analyze_product(p)
    assert report['total_points']==130 and p==before
    reconstructed=[]
    for region in report['uncovered_regions']:
        reconstructed.extend((h,w) for h in range(region['height_cm'][0],region['height_cm'][1]+1,5)
                             for w in range(region['weight_kg'][0],region['weight_kg'][1]+1,5))
    assert len(reconstructed)==len(set(reconstructed))==report['uncovered_points']
    assert set(reconstructed)=={(p['height_cm'],p['weight_kg']) for p in report['uncovered_grid']}
    assert report['covered_points']==sum(covered(p['size_rules'],h,w) for h in range(150,196,5) for w in range(40,101,5))
    assert covered(p['size_rules'],170,60) and not covered(p['size_rules'],185,65) and not covered(p['size_rules'],195,100)


def test_missing_third_dimension_does_not_assume_coverage():
    p=product();p['size_rules'][0]['ranges']['chest_cm']=[80,100]
    p['size_rules']=p['size_rules'][:1]
    report=analyze_product(p)
    assert report['covered_points']==0 and report['requires_other_measurements']==['chest_cm']


def test_readonly_script_keeps_product_table_unchanged(admin_env,tmp_path):
    _,db,settings,_=admin_env
    save_product(db,ProductDraft.model_validate({**product(),'images':[]}))
    spec=importlib.util.spec_from_file_location('size_gap_script',ROOT/'scripts/size_rule_gap.py')
    module=importlib.util.module_from_spec(spec);spec.loader.exec_module(module)
    products,before=module.product_snapshot(settings.database_path)
    analyze_product(products[0])
    _,after=module.product_snapshot(settings.database_path)
    assert before==after


def test_coverage_endpoint_is_admin_only_and_readonly(admin_env):
    client,db,_,_=admin_env
    p=save_product(db,ProductDraft.model_validate({**product(),'images':[]}));before=read_product(db,p['id'])
    response=client.get('/api/admin/products/'+p['id']+'/size-rule-coverage')
    assert response.status_code==200 and response.json()==analyze_product(before)
    client.post('/api/admin/logout')
    assert client.get('/api/admin/products/'+p['id']+'/size-rule-coverage').status_code==401
    assert read_product(db,p['id'])==before


@pytest.mark.parametrize('text,height,weight,size', [('我身高186体重65kg推荐什么码数',186,65,'L'),('170cm 60kg',170,60,'L'),('200cm 120kg',200,120,None)])
def test_real_isolated_jobs_preserve_facts_and_never_call_models(app_env,monkeypatch,text,height,weight,size):
    client,db,settings,app=app_env
    assert not settings.cloud_calls_enabled
    p=save_product(db,ProductDraft.model_validate({**product(),'images':[]}));before=read_product(db,p['id'])
    def forbidden(*args,**kwargs):raise AssertionError('No model/retrieval calls for deterministic sizing')
    monkeypatch.setattr(app.state.services.models,'text',forbidden);monkeypatch.setattr(app.state.services.models,'vision',forbidden)
    monkeypatch.setattr(app.state.services.retriever,'retrieve',forbidden)
    cv=client.post('/api/conversations').json()
    q=Question(request_id=uuid4(),context_version=1,text=text,items=[item(p['id'])])
    response=client.post(f"/api/conversations/{cv['id']}/questions",json=q.model_dump(mode='json'))
    assert response.status_code==202
    assert completed(app.state.services.jobs,cv['id'],str(q.request_id))['state']=='completed'
    answer=client.get(f"/api/conversations/{cv['id']}/requests/{q.request_id}").json()['answer']
    result=answer['items'][0]
    assert result['status']==('answered' if size else 'human_review')
    assert result['size_recommendations']==([size] if size else [])
    assert answer['conversation_state']==('ai' if size else 'waiting_human')
    assert ('可作参考' in result['body'])==(height==186)
    stored=client.get(f"/api/conversations/{cv['id']}").json()['items'][0]['facts']
    assert stored['height_cm']['value']==height and stored['weight_kg']['value']==weight
    with db.transaction() as c:assert c.execute(select(s.model_calls)).all()==[]
    assert read_product(db,p['id'])==before
    print(json.dumps({'text':text,'answer':answer,'facts':stored,'model_calls':0},ensure_ascii=False))


def test_multi_product_http_job_resolves_sku_and_context_version(app_env,monkeypatch):
    client,db,_,app=app_env
    a=save_product(db,ProductDraft.model_validate({**product(),'images':[]}))
    b=save_product(db,ProductDraft.model_validate({**product('YD-006'),'images':[]}))
    cv=client.post('/api/conversations').json()
    items=[item(a['id']),item(b['id'],'b','friend')]
    saved=client.put(f"/api/conversations/{cv['id']}/items",json={'context_version':1,'items':[i.model_dump(mode='json') for i in items]}).json()
    q=Question(request_id=uuid4(),context_version=saved['context_version'],text='YD-001 身高186cm 体重65kg',items=[InquiryItem.model_validate(i) for i in saved['items']])
    assert client.post(f"/api/conversations/{cv['id']}/questions",json=q.model_dump(mode='json')).status_code==202
    assert completed(app.state.services.jobs,cv['id'],str(q.request_id))['state']=='completed'
    stored=client.get(f"/api/conversations/{cv['id']}").json()
    assert stored['items'][0]['facts']['height_cm']['value']==186
    assert stored['items'][0]['facts']['weight_kg']['value']==65 and not stored['items'][1]['facts']
    answer=client.get(f"/api/conversations/{cv['id']}/requests/{q.request_id}").json()['answer']
    assert answer['items'][0]['status']=='answered' and answer['items'][0]['size_recommendations']==['L']
    assert not any('提供身高' in q for q in answer['items'][0]['questions'])
    assert answer['items'][1]['body']=='' and answer['items'][1]['questions']==[]
    with db.transaction() as c:assert c.execute(select(s.model_calls)).all()==[]


def test_ambiguous_multi_item_http_asks_only_one_item_question(app_env):
    client,db,_,app=app_env
    a=save_product(db,ProductDraft.model_validate({**product(),'images':[]}))
    b=save_product(db,ProductDraft.model_validate({**product('YD-006'),'images':[]}))
    cv=client.post('/api/conversations').json()
    q=Question(request_id=uuid4(),context_version=1,text='身高186cm',items=[item(a['id']),item(b['id'],'b','friend')])
    assert client.post(f"/api/conversations/{cv['id']}/questions",json=q.model_dump(mode='json')).status_code==202
    assert completed(app.state.services.jobs,cv['id'],str(q.request_id))['state']=='completed'
    answer=client.get(f"/api/conversations/{cv['id']}/requests/{q.request_id}").json()['answer']
    assert [question for result in answer['items'] for question in result['questions']]==['您指的是哪一件？']
