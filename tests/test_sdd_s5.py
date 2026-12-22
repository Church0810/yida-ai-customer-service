"""Offline policy truth table. Images/merchant review below are engineering fixtures."""
from datetime import datetime,timezone
from uuid import uuid4
from types import SimpleNamespace
import pytest
from pydantic import ValidationError
from sqlalchemy import select
from app import storage as s
from app.adapters import Deadline
from app.contracts import Fact,InquiryItem,KnowledgeDraft,ItemsUpdate,Observation,Decision,PolicyRule,Question
from app.after_sales import decide_item,check
from app.policy_templates import templates
from app.explicit_facts import explicit_updates
from app.context import update_context
from app.human import transition,admin_view
from app.products import save_product
from app.contracts import ProductDraft,ReviewRequest
from app.replies import compose
from test_step13_context_sizing import product

def fact(value,source='user',conflict=False):return Fact(value=value,source=source,source_id='explicit-engineering-source',context_version=1,conflict=conflict)
def catalogue():
    rows=[]
    for row in templates():
        data=row['data'];data['policy'].update(reviewed=True,review_note='工程开发者核对，非真实商家人审',auto_decision=not data['policy'].get('requires_manual'))
        data=KnowledgeDraft.model_validate(data).model_dump(mode='json')
        rows.append(dict(id=row['key'],version=1,**data))
    return rows
def item(inner=False,**values):
    facts={k:v if isinstance(v,Fact) else fact(v) for k,v in values.items()}
    facts['is_inner_wear']=fact(inner,'admin')
    return InquiryItem(item_id='a',product_id='product',subject_id='wearer',facts=facts)
BASE=dict(reason='size_mismatch',tag_intact=True,wash_label_removed=False,washed=False,original_condition=True,days_since_delivery=3,purchase_policy_known=True)

def test_templates_are_unpublished_unreviewed_drafts_with_exact_source(admin_env):
    client,db,*_=admin_env;r=client.get('/api/admin/policy-templates').json()
    assert len(r['rows'])==12 and r['status']=='draft_requires_review'
    assert all(not x['data']['policy']['auto_decision'] and not x['data']['policy']['reviewed'] for x in r['rows'])
    with db.transaction() as c:assert not c.execute(select(s.knowledge)).all()

@pytest.mark.parametrize('action',['exchange','return_goods'])
def test_standard_size_separate_and_self_reported_time(action):
    d=decide_item(catalogue(),item(**BASE))[action]
    assert d.status=='eligible' and d.citations and '你提供' in d.reason and '签收时间' in d.reason
    assert not any(c.field=='has_clear_photo' for c in d.checks)

@pytest.mark.parametrize('field,value',[('washed',True),('wash_label_removed',True),('tag_intact',False)])
@pytest.mark.parametrize('action',['exchange','return_goods'])
def test_explicit_exclusion_preserves_other_unknowns(field,value,action):
    d=decide_item(catalogue(),item(reason='size_mismatch',tag_intact=True,**({field:value} if field!='tag_intact' else {})) if field!='tag_intact' else item(reason='size_mismatch',tag_intact=False))[action]
    assert d.status=='ineligible' and field in d.decisive_fields
    assert any(c.result=='unknown' for c in d.checks) and d.review_available
    if field=='washed':assert any(c.field=='tag_intact' and c.result=='met' for c in d.checks)

def test_washed_even_unknown_reason_exclusion_and_conflict():
    ds=decide_item(catalogue(),item(washed=True,tag_intact=True))
    assert all(d.status=='ineligible' for d in ds.values())
    ds=decide_item(catalogue(),item(**{**BASE,'washed':fact(True,conflict=True)}))
    assert all(d.status=='human_review' for d in ds.values())
    assert all(d.status=='need_info' for d in decide_item(catalogue(),item()).values())

def test_unknown_is_not_false_and_decisive_fields_cannot_be_forged():
    d=decide_item(catalogue(),item(reason='size_mismatch'))['exchange']
    assert d.status=='need_info' and not any(c.result=='not_met' for c in d.checks)
    raw=d.model_dump(mode='json');raw.update(status='ineligible',decisive_fields=['washed'])
    with pytest.raises(ValidationError):Decision.model_validate(raw)
    assert all(x.status=='human_review' for x in decide_item([],item(**BASE)).values())

def test_overdue_and_original_state_review():
    assert decide_item(catalogue(),item(**{**BASE,'days_since_delivery':9}))['return_goods'].status=='ineligible'
    assert decide_item(catalogue(),item(**{**BASE,'days_since_delivery':9,'purchase_policy_known':None}))['return_goods'].status=='human_review'
    assert decide_item(catalogue(),item(**{**BASE,'original_condition':False}))['return_goods'].status=='human_review'

def test_inner_precedence_separate_return_and_exchange_and_no_fallback():
    i=item(inner=True,**BASE,tried_on=False,packaging_intact=True)
    d=decide_item(catalogue(),i)
    assert d['exchange'].status=='eligible' and d['return_goods'].status=='ineligible'
    assert all(c.knowledge_id.startswith('inner-') for x in d.values() for c in x.citations)
    i.facts['tried_on']=fact(True)
    assert decide_item(catalogue(),i)['exchange'].status=='ineligible'
    general=[r for r in catalogue() if r['policy']['scope']=='general']
    assert decide_item(general,i)['return_goods'].status=='human_review'
    i.facts['is_inner_wear']=fact(True,'user')
    assert decide_item(general,i)['return_goods'].status=='eligible' # Function only trusts server category.

@pytest.mark.parametrize('defect',['damage','stain'])
@pytest.mark.parametrize('inner',[False,True])
def test_quality_requires_actual_clear_image_evidence(inner,defect):
    values={**BASE,'reason':defect,defect:fact(True,'image'),'has_clear_photo':fact(True,'image')}
    i=item(inner=inner,**values)
    ds=decide_item(catalogue(),i)
    assert ds['return_goods'].status=='eligible'
    assert ds['exchange'].status==('human_review' if inner else 'eligible')
    i.facts['has_clear_photo']=fact(True,'user')
    assert decide_item(catalogue(),i)['return_goods'].status=='need_info'
    i.facts['has_clear_photo']=fact(True,'image');i.facts[defect]=fact(True,'user')
    assert decide_item(catalogue(),i)['return_goods'].status=='need_info'

@pytest.mark.parametrize('text,field,value',[
    ('我没洗过','washed',False),('没有下过水','washed',False),('我洗过了','washed',True),
    ('吊牌还在但已经下水了','washed',True),('吊牌还在但已经下水了','tag_intact',True),
    ('洗标已经剪掉','wash_label_removed',True),('洗标还在','wash_label_removed',False),('没拆洗标','wash_label_removed',False),
    ('我未试穿','tried_on',False),('已经试穿了','tried_on',True),('包装完整','packaging_intact',True),
    ('我保持原样','original_condition',True),('不影响二次销售','original_condition',True),
])
def test_explicit_new_facts(text,field,value):
    updates,_=explicit_updates(text,{})
    assert updates[field].value is value and not updates[field].conflict

@pytest.mark.parametrize('text',['如果洗过会怎样','朋友洗过了','可能洗过','客服说洗过了','“已经洗过了”','是否已经洗过','不是没有洗过','这衣服不能下水','打算下水洗涤','建议手洗过后晾晒','请勿下水'])
def test_uncertain_other_or_quoted_facts_remain_unknown(text):
    updates,_=explicit_updates(text,{})
    assert 'washed' not in updates

def test_corrections_and_conflicts_do_not_use_old_verdict():
    updates,_=explicit_updates('我洗过了，我没洗过',{})
    assert updates['washed'].conflict
    updates,_=explicit_updates('我洗过了，更正，我没洗过',{})
    assert updates['washed'].value is False and not updates['washed'].conflict

@pytest.mark.parametrize('name,value',[('washed','false'),('days_since_delivery',True),('has_clear_photo',True),('is_inner_wear',False),('seam_open',True),('reason','refund_success')])
def test_fact_types_and_image_category_fields_not_spoofable(admin_env,name,value):
    client,db,*_=admin_env
    p=save_product(db,ProductDraft.model_validate(product()))
    cv=client.post('/api/conversations').json()
    i=InquiryItem(item_id='a',product_id=p['id'],subject_id='me',facts={name:fact(value)})
    assert client.put('/api/conversations/'+cv['id']+'/items',json=ItemsUpdate(context_version=1,items=[i]).model_dump(mode='json')).status_code==422

@pytest.mark.parametrize('kwargs',[{'location':'','description':'污渍'},{'location':'衣袖','description':''}])
def test_no_visible_defect_without_position_and_evidence(kwargs):
    with pytest.raises(ValidationError):Observation(image_id='p',findings=['stain'],needs_more_images=False,**kwargs)

def test_manual_policy_cannot_be_enabled_by_just_reviewing():
    p=next(x['data']['policy'] for x in templates() if x['key']=='inner-quality-exchange')
    p.update(reviewed=True,auto_decision=True,review_note='工程审核')
    with pytest.raises(ValidationError):PolicyRule.model_validate(p)

def test_buyer_review_record_is_item_scoped_and_closes_with_conversation(admin_env):
    client,db,*_=admin_env;p=save_product(db,ProductDraft.model_validate(product()))
    cv=client.post('/api/conversations').json();i=InquiryItem(item_id='a',product_id=p['id'],subject_id='me')
    update_context(db,cv['id'],ItemsUpdate(context_version=1,items=[i]))
    transition(db,cv['id'],'review','buyer',ReviewRequest(item_ids=['a'],reason='补图仍无法判断'))
    transition(db,cv['id'],'review','buyer',ReviewRequest(item_ids=['a'],reason='补图仍无法判断'))
    records=admin_view(db,cv['id'])['review_requests']
    assert len(records)==1 and records[0]['items']=={'a':'补图仍无法判断'}
    transition(db,cv['id'],'end','buyer')
    assert admin_view(db,cv['id'])['review_requests'][0]['status']=='closed'

@pytest.mark.parametrize('query',['我要投诉','申请维修'])
def test_complaint_repair_routes_to_review_without_fake_rights(admin_env,query):
    client,db,settings,*_=admin_env;p=save_product(db,ProductDraft.model_validate(product()));cv=client.post('/api/conversations').json()
    q=Question(request_id=uuid4(),context_version=1,text=query,items=[InquiryItem(item_id='a',product_id=p['id'],subject_id='me')])
    result=compose(db,settings,SimpleNamespace(),cv['id'],q,Deadline(2)).items[0]
    assert result.status=='human_review' and result.exchange is None and result.return_goods is None
