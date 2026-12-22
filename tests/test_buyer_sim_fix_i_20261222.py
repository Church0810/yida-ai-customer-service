"""FIX-I: inner exchange scope and ordinary no-reason return decisions."""
import pytest

from app.after_sales import decide_item
from test_p9_policy_display import policy_environment
from test_s11_general import ask
from test_sdd_s5 import catalogue
from test_step13_context_sizing import item as buyer_item
from test_step14_after_sales import fact, item
from test_step28_aftersale_chain import store_policies


MAIN = '退货：七天无理由'
EXCHANGE = '换货：尺码不合'
COMPLETE = dict(days_since_delivery=2, tag_intact=True, wash_label_removed=False,
                washed=False, original_condition=True)


def ask_turn(client, app, cv, product_id, text):
    current = client.get(f"/api/conversations/{cv['id']}").json()
    items = current['items'] or [buyer_item(product_id=product_id).model_dump(mode='json')]
    answer = ask(client, app, text, items=items,
                 cv={**cv, 'context_version': current['context_version']})[3]
    assert answer['conversation_state'] == 'ai', answer
    return answer['items'][0]


def test_l2_14_inner_size_exchange_uses_store_policy_when_no_inner_exchange(app_env):
    client, _, app, saved, records = policy_environment(app_env, inner=True)
    cv = client.post('/api/conversations').json()
    first = ask_turn(client, app, cv, saved['id'], '我想换码，刚收到，尺码不合')
    assert first['status'] == first['exchange']['status'] == 'need_info'
    assert first['return_goods'] is None
    assert [c['title'] for c in first['exchange']['citations']] == [EXCHANGE]
    assert '目录中没有该类政策' not in first['body'] and '需人工核实' not in first['body']
    assert {c['field'] for c in first['exchange']['checks'] if c['result'] == 'unknown'} == {
        'tag_intact', 'wash_label_removed', 'washed', 'original_condition',
    }
    assert first['questions'] and not any('原因' in q for q in first['questions'])

    second = ask_turn(client, app, cv, saved['id'], '吊牌完整，洗标没拆，没下水，保持原样')
    assert second['status'] == 'answered' and second['exchange']['status'] == 'eligible'
    assert [c['title'] for c in second['exchange']['citations']] == [EXCHANGE]
    assert second['return_goods'] is None and not second['questions']
    inner_facts = {**COMPLETE, 'is_inner_wear': fact(True, 'admin')}
    for reason in (None, 'size_mismatch'):
        result = decide_item(records, item(**inner_facts, reason=reason))['return_goods']
        assert result.status == ('need_info' if reason is None else 'ineligible')
        assert len(result.citations) == 1 and result.citations[0].title.startswith('内搭例外')


def test_inner_exchange_scope_does_not_mix_with_general_even_if_not_applicable():
    inner = next(r for r in catalogue() if r['id'] == 'inner-size')
    records = [*store_policies(), inner]
    facts = {**COMPLETE, 'is_inner_wear': fact(True, 'admin'), 'tried_on': False,
             'packaging_intact': True}
    size = decide_item(records, item(**facts, reason='size_mismatch'))['exchange']
    assert size.status == 'eligible' and [c.knowledge_id for c in size.citations] == ['inner-size']
    stain = decide_item(records, item(**facts, reason='stain'))['exchange']
    assert stain.status == 'human_review'
    assert [c.knowledge_id for c in stain.citations] == ['inner-size']


@pytest.mark.parametrize('case', ['L2-24', 'L2-25', 'L2-26'])
def test_wash_correction_with_complete_no_reason_return(app_env, case):
    client, _, app, saved, _ = policy_environment(app_env)
    cv = client.post('/api/conversations').json()
    first = ask_turn(client, app, cv, saved['id'],
                     '签收2天，吊牌完整、洗标没拆、保持原样，已经下水洗过，我要退货。')
    assert first['return_goods']['status'] == 'ineligible', case
    second = ask_turn(client, app, cv, saved['id'], '我说错了，没下水洗过。')
    decision = second['return_goods']
    assert second['status'] == 'answered' and decision['status'] == 'eligible', case
    assert [c['title'] for c in decision['citations']] == [MAIN]
    assert {c['field']: c['result'] for c in decision['checks']} == dict.fromkeys(COMPLETE, 'met')
    assert second['exchange'] is None and not second['questions']
    assert '请补充政策核对所需信息' not in second['body']
    facts = client.get(f"/api/conversations/{cv['id']}").json()['items'][0]['facts']
    assert 'reason' not in facts and facts['washed']['value'] is False and not facts['washed']['conflict']


@pytest.mark.parametrize('field,value', [('tag_intact', False), ('days_since_delivery', 8),
                                         ('wash_label_removed', True), ('washed', True),
                                         ('original_condition', False)])
def test_no_reason_does_not_bypass_disqualifying_facts(field, value):
    decision = decide_item(store_policies(), item(**{**COMPLETE, field: value}))['return_goods']
    assert decision.status == 'ineligible' and field in decision.decisive_fields


@pytest.mark.parametrize('field', list(COMPLETE))
def test_no_reason_still_requires_remaining_policy_facts(field):
    decision = decide_item(store_policies(), item(**{**COMPLETE, field: None}))['return_goods']
    assert decision.status == 'need_info'
    assert {c.field for c in decision.checks if c.result == 'unknown'} == {field}


@pytest.mark.parametrize('defect', ['damage', 'stain'])
def test_explicit_quality_reason_still_routes_to_photo_policy(defect):
    records = [r for r in catalogue() if r['policy']['scope'] == 'general']
    decision = decide_item(records, item(**COMPLETE, reason=defect))['return_goods']
    assert decision.status == 'need_info'
    assert [c.knowledge_id for c in decision.citations] == ['shop-return_goods-' + defect]
    assert '请补拍' in decision.reason


def test_null_reason_is_optional_for_template_but_conflict_requires_review():
    records = [r for r in catalogue() if r['id'] == 'shop-return']
    assert decide_item(records, item(**COMPLETE, reason=None))['return_goods'].status == 'eligible'
    result = decide_item(records, item(**COMPLETE, reason=fact(None, conflict=True)))['return_goods']
    assert result.status == 'human_review'
    assert any(c.field == 'reason' and c.result == 'conflict' for c in result.checks)


def test_other_allow_policy_still_requires_reason():
    records = [r for r in store_policies() if r['title'] == MAIN]
    records[0]['title'] = '退货：特定原因'
    result = decide_item(records, item(**COMPLETE))['return_goods']
    assert result.status == 'need_info'
    assert any(c.field == 'reason' and c.result == 'unknown' for c in result.checks)
