"""P1 regressions: explicit no-reason intent and faithful main-policy display."""
import copy
import json
from pathlib import Path
from types import SimpleNamespace

import pytest
from app.intent import classify
from app.replies import after_sales_intent
from app.after_sales import decide_item
from app.contracts import Fact
from app.contracts import ProductDraft
from app.products import save_product
from test_p9_faq_release import add_knowledge
from test_s11_general import ask
from test_size_gap import product
from test_step13_context_sizing import item

ROOT=Path(__file__).resolve().parents[1]


@pytest.mark.parametrize('text',['七天无理由','无理由退货','七天内能退吗','7天内能退吗'])
def test_no_reason_phrase_routes_to_return(text):
    assert classify(text)=='after_sales'
    assert 'return_goods' in after_sales_intent(text).actions


@pytest.mark.parametrize('text',['不要七天无理由','不想无理由退货','请解释资料里七天无理由的含义'])
def test_no_reason_negation_and_quoted_explanation_remain_excluded(text):
    assert not after_sales_intent(text).actions
    assert after_sales_intent(text).excluded


def test_order_number_still_wins_no_reason_phrase():
    assert classify('我的订单 YD20261205001 七天无理由')=='order_status'


def policy_environment(app_env,*,exclude_main=False,inner=False):
    client,db,settings,app=app_env
    saved=save_product(db,ProductDraft.model_validate({**product(),'images':[],**({'category':'内搭'} if inner else {})}))
    snapshot=json.loads((ROOT/'evaluation/seeds/yd-20261205.json').read_text('utf-8'))
    records=[]
    for row in snapshot['records']['knowledge']:
        if row['payload']['kind']!='policy':continue
        payload=copy.deepcopy(row['payload']);payload['product_id']=None
        if exclude_main and payload['policy']['effect']=='allow':continue
        records.append(add_knowledge(db,**{k:v for k,v in payload.items() if k not in ('source','effective_at')}))
    def forbidden(*args,**kwargs):pytest.fail('P1 must not call cloud models')
    app.state.services.models.text=forbidden;app.state.services.models.vision=forbidden
    return client,db,app,saved,records


@pytest.mark.parametrize('bound',[False,True])
@pytest.mark.parametrize('text',['七天无理由','无理由退货','七天内能退吗','7天内能退吗'])
def test_no_reason_bound_and_unbound_enter_policy_path(app_env,bound,text):
    client,db,app,saved,records=policy_environment(app_env)
    answer=ask(client,app,text,items=[item(product_id=saved['id']).model_dump(mode='json')] if bound else [])[3]
    result=answer['items'][0] if bound else answer['general']
    assert result['citations'] and '暂缺能支持本问题' not in result['body']
    if bound:assert result['return_goods'] is not None


@pytest.mark.parametrize('text',['七天无理由','七天内能退吗','七天无理由能退吗'])
def test_main_return_policy_first_and_body_quotes_same_original(app_env,text):
    client,db,app,saved,records=policy_environment(app_env)
    result=ask(client,app,text,items=[item(product_id=saved['id']).model_dump(mode='json')])[3]['items'][0]
    main=next(r for r in records if r['title']=='退货：七天无理由')
    assert [c['title'] for c in result['citations']]==[main['title']]
    assert result['citations'][0]['version']==main['version']
    assert result['citations'][0]['excerpt']==main['body']
    quoted=result['body'].split('相关政策原文：\n')[1]
    assert quoted.startswith(main['body']) and len(result['citations'])<=2
    assert not any('不适用' in c['title'] for c in result['citations'])
    inquiry=item(product_id=saved['id'])
    inquiry.facts={'is_inner_wear':Fact(value=False,source='admin',source_id=saved['id'],context_version=1),
        'category':Fact(value=saved['category'],source='admin',source_id=saved['id'],context_version=1)}
    expected=decide_item(records,inquiry)
    for action in ('return_goods','exchange'):
        if result.get(action):assert result[action]==expected[action].model_dump(mode='json')


def test_exclusion_only_catalogue_has_no_display_quote_but_keeps_decision(app_env):
    client,db,app,saved,records=policy_environment(app_env,exclude_main=True)
    result=ask(client,app,'七天无理由',items=[item(product_id=saved['id']).model_dump(mode='json')])[3]['items'][0]
    assert result['citations']==[] and '相关政策原文' not in result['body']
    assert result['return_goods']['status']=='need_info' and result['return_goods']['citations']


def test_missing_return_main_cannot_borrow_exchange_main_to_show_exclusion(app_env):
    from app.adapters import Deadline
    from app.contracts import InquiryItem
    from app.replies import policy_display_citations
    client,db,app,saved,records=policy_environment(app_env)
    records=[r for r in records if r['title']!='退货：七天无理由']
    inquiry=InquiryItem(item_id='a',product_id=saved['id'],subject_id='me',facts={
        'washed':Fact(value=True,source='user',source_id='test',context_version=1)})
    decisions=decide_item(records,inquiry)
    result=SimpleNamespace(return_goods=decisions['return_goods'],exchange=decisions['exchange'],
        citations=[*decisions['return_goods'].citations,*decisions['exchange'].citations])
    assert result.return_goods.status=='ineligible'
    assert policy_display_citations(result,records,inquiry.facts,'七天内能退吗')==[]


def test_confirmed_exclusion_follows_main_and_never_cites_unrelated_exchange(app_env):
    client,db,app,saved,records=policy_environment(app_env)
    inquiry=item(product_id=saved['id'])
    inquiry.facts={'washed':Fact(value=True,source='user',source_id='test',context_version=1)}
    result=ask(client,app,'只问退货，已经下水洗过',items=[inquiry.model_dump(mode='json')])[3]['items'][0]
    assert result['return_goods']['status']=='ineligible'
    assert [c['title'] for c in result['citations']]==['退货：七天无理由','不适用：已下水洗涤']
    assert '换货：尺码不合' not in result['body']
    assert [c['title'] for c in result['return_goods']['citations']]==['不适用：已下水洗涤']
