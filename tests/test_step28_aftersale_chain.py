"""Batch-four regressions: isolated fixtures, no live DB or real BGE weights."""
import copy
from datetime import datetime, timezone
from types import SimpleNamespace

import pytest

from app.adapters import Deadline
from app.contracts import Fact, InquiryItem, ProductDraft, Question
from app.context import extract_explicit
from app.after_sales import decide_action
from app.explicit_facts import explicit_updates
from app.products import save_product
from app.replies import compose, after_sales_question, followup_question, _prior_question_count
from app.retrieval import RetrievalResult
from app import storage as s
from test_step13_context_sizing import product
from test_step14_after_sales import policy, fact


def store_policies():
    """Explicit isolated equivalent of D1's approved clauses (no DB dependency)."""
    base=[{'field':'days_since_delivery','op':'between','value':[0,7]},
          {'field':'tag_intact','op':'eq','value':True},
          {'field':'wash_label_removed','op':'eq','value':False},
          {'field':'washed','op':'eq','value':False},
          {'field':'original_condition','op':'eq','value':True}]
    selector={'field':'reason','op':'in','value':['size_mismatch','other']}
    entries=[('7225e520','退货：七天无理由','return_goods',[selector,*base]),
             ('975be3bf','换货：尺码不合','exchange',[selector,*base]),
             ('14797d36','换货：可见破损','exchange',[{'field':'damage','op':'is_true','value':True},*base]),
             ('231eef7d','换货：可见污渍','exchange',[{'field':'stain','op':'is_true','value':True},*base])]
    rows=[]
    for id,title,action,conditions in entries:
        row=policy(id,action,conditions=copy.deepcopy(conditions));row['title']=title
        rows.append(row)
    for id,field,title in [('56c49b19','wash_label_removed','不适用:已拆洗标'),('bbc78801','washed','不适用:已下水洗涤')]:
        row=policy(id,'return_goods',conditions=[{'field':field,'op':'eq','value':True}])
        row['title']=title;row['policy'].update(priority=10,effect='deny');rows.append(row)
    return rows


@pytest.fixture
def chain_env(app_env):
    _,db,settings,_=app_env
    saved=save_product(db,ProductDraft.model_validate(product()))
    with db.transaction() as c:conversation=s.insert(c,s.conversations,visitor_id='isolated-batch4')
    records=store_policies()
    services=SimpleNamespace(retriever=SimpleNamespace(policies=lambda _:records,
        retrieve=lambda *a,**k:RetrievalResult(mode='no_match')))
    def run(text,**values):
        from uuid import uuid4
        item=InquiryItem(item_id='a',product_id=saved['id'],subject_id='self',facts={k:v if isinstance(v,Fact) else fact(v) for k,v in values.items()})
        q=Question(request_id=uuid4(),context_version=1,text=text,items=[item])
        return compose(db,settings,services,conversation['id'],q,Deadline(20))
    return run,records


@pytest.mark.parametrize('text,expected',[
    ('衣服有污渍能换吗','stain'),('有污点能换吗','stain'),('脏了一块能换吗','stain'),
    ('破损了能赔多少','damage'),('破洞能换吗','damage'),('开线能换吗','damage'),
    ('裂了能换吗','damage'),('勾丝能换吗','damage'),('尺码不合能退吗','size_mismatch'),
    ('买大了能换吗','size_mismatch'),('买小了能换吗','size_mismatch'),
    ('穿着紧能换吗','size_mismatch'),('穿着松能换吗','size_mismatch'),
])
def test_D2_infer_explicit_reason_only(text,expected):
    updates,notices=explicit_updates(text,{})
    assert updates['reason'].value==expected and not updates['reason'].conflict
    assert not set(updates)&{'damage','stain','has_clear_photo'} and not notices
    items,_=extract_explicit(text,[InquiryItem(item_id='a',product_id='p',subject_id='self')],'message',1)
    assert items[0].facts['reason'].source=='user'


@pytest.mark.parametrize('text',['想退','不合适','有污渍吗','如果破损能换吗','可能有污渍能换吗','朋友破损了能换吗','客服说破损能换吗','“破损了”能换吗','没有破损能换吗'])
def test_D2_unknown_or_unconfirmed_reason_not_guessed(text):
    updates,_=explicit_updates(text,{})
    assert 'reason' not in updates or updates['reason'].value is None


def test_D2_two_causes_request_clarification(chain_env):
    updates,questions=explicit_updates('又破又有污渍能换吗',{})
    assert updates['reason'].value is None and updates['reason'].conflict
    assert questions==['是破损、污渍还是尺码问题？']
    result=chain_env[0]('又破又有污渍能换吗').items[0]
    assert result.status=='need_info' and result.questions==questions and not result.citations


@pytest.mark.parametrize('text', ['衣服有污渍能换吗','破损了能赔多少','尺码不合能退吗'])
def test_D2_reported_reason_reaches_aftersales(chain_env,text):
    batch=chain_env[0](text);result=batch.items[0]
    assert batch.traces['a']['route']=='after_sales'
    assert '请明确售后原因' not in result.body
    assert '暂缺适用的换货政策' not in result.body
    assert result.exchange or result.return_goods


@pytest.mark.parametrize('text,expected',[
    ('衣服有污渍能换吗','231eef7d'),('破损了能赔多少','14797d36'),('尺码不合能退吗','7225e520'),
])
def test_D3_citations_match_the_reported_problem(chain_env,text,expected):
    result=chain_env[0](text).items[0]
    assert result.citations and result.citations[0].knowledge_id==expected
    assert len(result.citations)<=2
    assert expected in [c.knowledge_id for c in (result.return_goods if '退' in text else result.exchange).citations]


def test_D1_size_policy_keeps_reason_and_quality_policies_do_not(chain_env):
    records=chain_env[1]
    for row in records[:4]:
        fields=[condition['field'] for condition in row['policy']['conditions']]
        assert ('reason' in fields)==(row['id'] in ('7225e520','975be3bf'))
    run=chain_env[0]
    for text,field,id in [('破损能换吗','damage','14797d36'),('污渍能换吗','stain','231eef7d')]:
        result=run(text).items[0]
        assert result.exchange.status=='need_info'
        assert result.exchange.citations[0].knowledge_id==id
        assert next(c for c in result.exchange.checks if c.field==field).result=='unknown'


@pytest.mark.parametrize('text,expected,id',[
    ('尺码不合能退吗','need_info','7225e520'),
    ('我把洗标剪了还能退吗','ineligible','56c49b19'),
    ('已经下水了，能退吗','ineligible','bbc78801'),
])
def test_D8_main_policy_and_confirmed_exclusions(chain_env,text,expected,id):
    result=chain_env[0](text).items[0]
    assert result.return_goods.status==expected
    assert result.return_goods.citations[0].knowledge_id==id


def test_D8_unknown_exclusion_blocks_approval_using_allow_citation():
    allow=policy('main','return_goods',conditions=[{'field':'reason','op':'eq','value':'size_mismatch'}])
    deny=policy('label','return_goods',conditions=[{'field':'wash_label_removed','op':'eq','value':True}])
    deny['policy'].update(effect='deny',priority=10)
    result=decide_action([deny,allow],{'reason':fact('size_mismatch')},'return_goods')
    assert result.status=='need_info' and result.citations[0].knowledge_id=='main'
    assert any(c.field=='wash_label_removed' and c.result=='unknown' for c in result.checks)


def test_D13_pending_exclusions_name_missing_fields():
    allow=policy('main','return_goods',conditions=[{'field':'reason','op':'eq','value':'damage'}])
    denials=[]
    for field in ('wash_label_removed','washed'):
        row=policy(field,'return_goods',conditions=[{'field':field,'op':'eq','value':True}])
        row['policy'].update(effect='deny',priority=10)
        denials.append(row)
    result=decide_action([allow,*denials],{'reason':fact('damage')},'return_goods')
    assert result.status=='need_info'
    assert '请确认洗标是否还在（未拆）' in result.reason
    assert '请确认是否已经下水洗涤' in result.reason
    assert '排除条件所需信息' not in result.reason


def test_D12_confirmed_exclusion_without_allow_has_display_evidence():
    from app.replies import policy_display_citations
    row=policy('deny','return_goods',conditions=[{'field':'wash_label_removed','op':'eq','value':True}])
    row['title']='不适用:已拆洗标'
    row['policy'].update(effect='deny',priority=10)
    facts={'reason':fact('other'),'wash_label_removed':fact(True)}
    decision=decide_action([row],facts,'return_goods')
    result=SimpleNamespace(return_goods=decision,exchange=None,citations=decision.citations)
    assert decision.status=='ineligible'
    assert [c.knowledge_id for c in policy_display_citations(result,[row],facts,'洗标剪了还能退吗')]==['deny']


def test_D8_missing_label_is_asked_in_composition(chain_env):
    result=chain_env[0]('尺码不合能退吗',reason='size_mismatch',days_since_delivery=3,
                        tag_intact=True,washed=False,original_condition=True).items[0]
    assert result.return_goods.status=='need_info'
    assert result.return_goods.citations[0].knowledge_id=='7225e520'
    assert any('洗标' in q for q in result.questions)


@pytest.mark.parametrize('missing,expected,forbidden',[
    ('wash_label_removed','请确认洗标是否还在（未拆）','请补充洗标已拆'),
    ('washed','请确认是否已经下水洗涤','请补充已经下水洗涤'),
    ('days_since_delivery','请确认签收至今多少天','请补充收货后天数'),
])
def test_D10_positive_policy_questions(chain_env,missing,expected,forbidden):
    facts={'reason':'size_mismatch','days_since_delivery':3,'tag_intact':True,
           'wash_label_removed':False,'washed':False,'original_condition':True}
    facts.pop(missing)
    result=chain_env[0]('尺码不合能退吗',**facts).items[0]
    assert any(expected in question for question in result.questions)
    assert all(forbidden not in question for question in result.questions)


def test_D11_unknown_reason_keeps_decision_evidence_without_display_quote(chain_env):
    result=chain_env[0]('洗标剪了还能换吗').items[0]
    assert result.exchange is not None
    assert result.citations and result.citations[0].knowledge_id=='975be3bf'
    assert '相关政策原文' in result.body
    assert '依据：换货：尺码不合（版本 1）' in result.body


def test_D9_common_known_failure_precedes_unknown_reason(chain_env):
    run=chain_env[0]
    exchange=run('我把洗标剪了还能换吗').items[0]
    returned=run('我把洗标剪了还能退吗').items[0]
    unknown=run('能换吗').items[0]
    assert exchange.exchange.status=='ineligible'
    assert '请明确售后原因' not in exchange.body
    assert returned.return_goods.status=='ineligible'
    assert unknown.exchange.status=='need_info'
    assert '请明确售后原因' in unknown.body


def test_D9_shared_overdue_limit_precedes_unknown_reason(chain_env):
    result=chain_env[0]('签收第10天能换吗').items[0]
    assert result.exchange.status=='ineligible'
    assert '请明确售后原因' not in result.body
    assert '收货后天数：10 天（已超过政策允许的 7 个自然日）' in result.body


@pytest.mark.parametrize('days,status',[(10,'ineligible'),(3,'eligible')])
def test_D4_complete_size_facts_obey_current_time_limit(chain_env,days,status):
    result=chain_env[0]('尺码不合能退吗',reason='size_mismatch',days_since_delivery=days,
        tag_intact=True,wash_label_removed=False,washed=False,original_condition=True).items[0]
    assert result.exchange is None and result.return_goods.status==status
    assert '需要核实适用版本' not in result.body
    if days==10:
        assert '收货后天数：10 天（已超过政策允许的 7 个自然日）' in result.body
        assert result.body.count('超过')==1


def test_D5_exclusion_explanation_has_no_rule_operators(chain_env):
    result=chain_env[0]('我把洗标剪了还能退吗').items[0]
    assert '已命中排除条件：洗标已拆' in result.body
    assert not any(token in result.body for token in ('eq','is_true','between','True','False','None'))


@pytest.mark.parametrize('text,days',[
    ('签收第10天能退吗',10),('收货第10天还能退吗',10),
    ('签收了十天了',10),('收到3天',3),
    ('签收日期是10号',None),('10天无理由怎么算',None),
    ('下单10天后才发货',None),('物流10天没更新',None),
])
def test_D6_delivery_day_scoping(text,days):
    updates,_=explicit_updates(text,{})
    assert (updates.get('days_since_delivery').value if 'days_since_delivery' in updates else None)==days


@pytest.mark.parametrize('text,phrase',[
    ('破损了能换吗','请补拍能看清破损位置的清晰照片'),
    ('衣服有污渍能换吗','请补拍能看清污渍的清晰照片'),
])
def test_D7_missing_image_requests_photo_not_denial(chain_env,text,phrase):
    result=chain_env[0](text).items[0]
    assert result.exchange.status=='need_info'
    assert phrase in result.body
    assert '暂缺适用的换货政策' not in result.body


def test_D8_conflicting_exclusion_does_not_become_main_source():
    allow=policy('main','return_goods')
    deny=policy('label','return_goods',conditions=[{'field':'wash_label_removed','op':'eq','value':True}])
    deny['policy'].update(effect='deny',priority=10)
    result=decide_action([deny,allow],{'reason':fact('size_mismatch'),'wash_label_removed':fact(True,conflict=True)},'return_goods')
    assert result.status=='human_review' and result.citations[0].knowledge_id=='main'


def test_D8_confirmed_inner_exclusion_keeps_priority():
    rows=store_policies()
    inner=policy('87479ec4','return_goods',conditions=[{'field':'is_inner_wear','op':'is_true','value':True}])
    inner['policy'].update(effect='deny',priority=20,scope='inner')
    result=decide_action([*rows,inner],{'is_inner_wear':fact(True,'admin')},'return_goods')
    assert result.status=='ineligible' and result.citations[0].knowledge_id=='87479ec4'

@pytest.mark.parametrize('text,expected',[
    ('收货两天了，有完整吊牌',{'days_since_delivery':2.0,'tag_intact':True}),
    ('两天，完整',{}),('收货两天了',{'days_since_delivery':2.0}),
    ('有完整吊牌',{'tag_intact':True}),('收货2天',{'days_since_delivery':2.0}),
    ('吊牌完整',{'tag_intact':True}),('签收第10天能退吗',{'days_since_delivery':10.0}),
    ('收到3天',{'days_since_delivery':3.0}),('到货五天了',{'days_since_delivery':5.0}),
    ('签收日期是10号',{}),('10天无理由',{}),('下单10天后发货',{}),
    ('物流10天没更新',{}),('吊牌什么样',{}),
])
def test_R1_buyer_fact_phrases_are_scoped(text,expected):
    updates,_=explicit_updates(text,{})
    actual={key:value.value for key,value in updates.items() if key in ('days_since_delivery','tag_intact')}
    assert actual==expected

def test_R1_chinese_day_number_forms():
    for text,value in [('签收第十一天',11),('收到二十天',20),('到货九十九天了',99)]:
        updates,_=explicit_updates(text,{})
        assert updates['days_since_delivery'].value==float(value)

def test_R2_confirmed_facts_are_not_asked_again():
    from app.contracts import ConditionCheck
    item=InquiryItem(item_id='a',product_id='p',subject_id='self',facts={'days_since_delivery':fact(2),'tag_intact':fact(True)})
    assert item.facts['days_since_delivery'].value==2 and item.facts['tag_intact'].value is True
    assert after_sales_question('days_since_delivery')=='请确认签收至今多少天。'

def test_R2_prompt_escalation_uses_bounded_history():
    class StubDB:
        def transaction(self):return self
        def __enter__(self):return self
        def __exit__(self,*args):return False
    class Query:
        def __init__(self,rows):self.rows=rows
        def where(self,*args):return self
        def order_by(self,*args):return self
        def mappings(self):return self
        def all(self):return self.rows
    class Connection:
        def __init__(self,rows):self.rows=rows
        def execute(self,*args):return Query(self.rows)
        def __enter__(self):return self
        def __exit__(self,*args):return False
    class FakeDB(StubDB):
        def __init__(self,rows):self.rows=rows
        def transaction(self):return Connection(self.rows)
    import app.replies as replies
    from unittest.mock import patch
    def msg(role,questions=(),text=''):
        return {'role':role,'payload':{'text':text,'answer':{'items':[{'item_id':'a','questions':list(questions)}]}}}
    first=after_sales_question('days_since_delivery')
    second=followup_question('days_since_delivery')
    for rows,expected in [([msg('assistant',[first])],1),
                          ([msg('assistant',[first]),msg('assistant',[second])],2)]:
        db=FakeDB(rows)
        with patch.object(replies,'select',side_effect=lambda *a:Query(rows)):
            assert _prior_question_count(db,'c','a','days_since_delivery')==expected

def test_R2_four_round_buyer_chain_and_repeated_unknown(app_env):
    from test_p9_policy_display import policy_environment
    from test_s11_general import ask
    from test_step13_context_sizing import item as inquiry
    client,db,app,saved,_=policy_environment(app_env)

    def send(cv,text):
        current=client.get('/api/conversations/'+cv['id']).json()
        items=current['items'] or [inquiry(product_id=saved['id']).model_dump(mode='json')]
        next_cv={**cv,'context_version':current['context_version']}
        answer=ask(client,app,text,items=items,cv=next_cv)[3]['items'][0]
        return client.get('/api/conversations/'+cv['id']).json(),answer

    cv=client.post('/api/conversations').json()
    cv,first=send(cv,'尺码不合能退吗')
    assert first['status']=='need_info' and len(first['questions'])<=2
    cv,second=send(cv,'收货两天了，有完整吊牌')
    facts=cv['items'][0]['facts']
    assert facts['days_since_delivery']['value']==2 and facts['tag_intact']['value'] is True
    assert not any('签收至今' in q or '吊牌是否完整' in q for q in second['questions'])
    cv,third=send(cv,'洗标没拆，没下水')
    facts=cv['items'][0]['facts']
    assert facts['wash_label_removed']['value'] is False and facts['washed']['value'] is False
    assert not any('洗标是否还在' in q or '已经下水洗涤' in q for q in third['questions'])
    cv,fourth=send(cv,'都保持原样')
    assert cv['items'][0]['facts']['original_condition']['value'] is True
    assert not fourth['questions']

    cv=client.post('/api/conversations').json()
    replies=[]
    for text in ('尺码不合能退吗','不知道','还是不知道','不知道'):
        cv,answer=send(cv,text)
        replies.append(answer)
    assert replies[-1]['status']=='human_review'
    assert '需要人工确认' in replies[-1]['body']
    assert replies[0]['questions']!=replies[1]['questions']
    assert replies[1]['questions']!=replies[2]['questions']
    assert replies[-1]['questions']==[]


def test_R3_short_followup_updates_context(app_env):
    from test_p9_policy_display import policy_environment
    from test_s11_general import ask
    from test_step13_context_sizing import item as inquiry
    client,db,app,saved,_=policy_environment(app_env)
    cv=client.post('/api/conversations').json()
    outputs=[]
    for text in ('退换政策','两天，完整','收货两天了，有完整吊牌','洗标没拆，没下水','都保持原样'):
        current=client.get('/api/conversations/'+cv['id']).json()
        items=current['items'] or [inquiry(product_id=saved['id']).model_dump(mode='json')]
        cv={**cv,'context_version':current['context_version']}
        response=ask(client,app,text,items=items,cv=cv)
        reply=response[3]
        assert reply is not None,(text,response[2].json())
        answer=reply['items'][0]
        current=client.get('/api/conversations/'+cv['id']).json()
        outputs.append((text,answer,current['items'][0]['facts']))
    assert outputs[1][2]['days_since_delivery']['value']==2
    assert outputs[1][2]['tag_intact']['value'] is True
    assert all('暂缺能支持本问题' not in answer['body'] for _,answer,_ in outputs)
    assert outputs[-1][2]['original_condition']['value'] is True
    assert outputs[-1][1]['questions']==['请说明售后原因，例如尺码不合、破损或污渍。']


def test_R3_short_answers_keep_the_asked_field_and_polarity():
    from app.context import followup_updates
    assert {k:v.value for k,v in followup_updates('完整',['wash_label_removed']).items()}=={'wash_label_removed':False}
    assert {k:v.value for k,v in followup_updates('是',['wash_label_removed']).items()}=={'wash_label_removed':False}
    assert {k:v.value for k,v in followup_updates('没有',['wash_label_removed']).items()}=={'wash_label_removed':True}
