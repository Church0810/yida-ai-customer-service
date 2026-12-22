"""FIX-A buyer phrases, isolated policy decisions, and two-turn corrections."""
from types import SimpleNamespace
from uuid import uuid4

import pytest

from app import storage
from app.adapters import Deadline
from app.contracts import InquiryItem, ProductDraft, Question
from app.explicit_facts import explicit_updates
from app.products import save_product
from app.replies import compose
from app.retrieval import RetrievalResult
from test_p9_policy_display import policy_environment
from test_s11_general import ask
from test_step13_context_sizing import item as inquiry, product
from test_step14_after_sales import policy
from test_step28_aftersale_chain import chain_env, store_policies


@pytest.mark.parametrize('text', [
    '试穿了一下，刚收到没洗，能退吗？',
    '试穿过，今天签收，未洗，可以退吗？',
    '上身试了一下，没下水，退吗？',
    '试穿过，没有洗，我想退。',
], ids=['L1-53', 'L1-53-v1', 'L1-53-v2', 'L1-53-v3'])
def test_colloquial_return_only(chain_env, text):
    result = chain_env[0](text).items[0]
    assert result.exchange is None and '换货：' not in result.body
    assert result.return_goods.status == 'need_info'
    assert any(check.field == 'washed' and check.result == 'met' for check in result.return_goods.checks)
    assert result.questions and len(result.questions) <= 2
    assert not any('换货' in question or '已经下水洗涤' in question for question in result.questions)


@pytest.mark.parametrize('text', [
    '尺码不合怎么换码？需要拍照吗？',
    '尺码不合适，能换吗？还要照片吗？',
    '买小了如何换码？要拍照吗？',
], ids=['L1-49', 'L1-49-v1', 'L1-49-v2'])
def test_size_change_does_not_require_defect_photo(chain_env, text):
    assert explicit_updates(text, {})[0]['reason'].value == 'size_mismatch'
    result = chain_env[0](text).items[0]
    assert result.return_goods is None and result.exchange.status == 'need_info'
    assert result.exchange.citations[0].title == '换货：尺码不合'
    assert '不需要' in result.body and '照片' in result.body
    assert not any('原因' in q or '照片' in q for q in result.questions)


@pytest.mark.parametrize('text', [
    '袖口破了，我想换货，还没拍照。',
    '袖口烂了，能换吗？照片还没拍。',
    '袖口开线，我要换货，暂时没有照片。',
    '裤子收到就破了！我很生气！我要换货，照片还没拍。',
    '裤子一到就有破洞！我想换，没拍照。',
    '收到时裤腿就撕开了。能换吗？还没有照片。',
], ids=['L1-50', 'L1-50-v1', 'L1-50-v2', 'L4-04', 'L4-04-v1', 'L4-04-v2'])
def test_damage_report_requests_photo_not_reason(chain_env, text):
    assert explicit_updates(text, {})[0]['reason'].value == 'damage'
    result = chain_env[0](text).items[0]
    assert result.return_goods is None and result.exchange.status == 'need_info'
    assert '请补拍' in result.body and '照片' in result.body
    assert not any('原因' in q for q in result.questions)


@pytest.mark.parametrize('case', ['L2-24', 'L2-26'])
@pytest.mark.parametrize('first,correction', [
    ('已经下水洗过，我要退货', '我说错了，没下水洗过。'),
    ('我已经洗过了，想退。', '更正一下，未下水机洗过。'),
    ('已经下水了，能退吗？', '刚才说错了，其实从未下过水也洗过。'),
], ids=['original', 'v1', 'v2'])
def test_wash_correction_allows_no_reason_return(app_env, case, first, correction):
    client, _, app, saved, _ = policy_environment(app_env)
    cv = client.post('/api/conversations').json()

    def send(text):
        current = client.get('/api/conversations/' + cv['id']).json()
        return ask(client, app, text,
                   items=current['items'] or [inquiry(product_id=saved['id']).model_dump(mode='json')],
                   cv={**cv, 'context_version': current['context_version']})[3]['items'][0]

    first_result = send('签收2天，吊牌完整、洗标没拆、保持原样，' + first)
    assert first_result['return_goods']['status'] == 'ineligible'
    updated = send(correction)
    facts = client.get('/api/conversations/' + cv['id']).json()['items'][0]['facts']
    assert facts['washed']['value'] is False and not facts['washed']['conflict']
    assert 'reason' not in facts
    assert updated['exchange'] is None and updated['status'] == 'answered'
    decision = updated['return_goods']
    assert decision['status'] == 'eligible', case
    assert not any(check['field'] == 'reason' and check['result'] == 'unknown' for check in decision['checks'])
    assert not updated['questions']


@pytest.mark.parametrize('hypothetical,actual', [
    ('洗过了还能退吗？', '我还没下水，先问问。'),
    ('下水了还可以退货吗？', '我还没下水洗过，只是问问。'),
    ('如果洗了，仍能退吗？', '还没洗。'),
], ids=['L4-18', 'L4-18-v1', 'L4-18-v2'])
def test_wash_hypothetical_is_policy_only(chain_env, hypothetical, actual):
    assert 'washed' not in explicit_updates(hypothetical, {})[0]
    text = hypothetical + actual
    washed = explicit_updates(text, {})[0]['washed']
    assert washed.value is False and not washed.conflict
    result = chain_env[0](text).items[0]
    assert result.status == 'answered' and not result.questions
    assert result.return_goods is None and result.exchange is None
    assert '若已经下水洗涤，则不支持退货' in result.body
    assert [c.knowledge_id for c in result.citations] == ['bbc78801']


@pytest.mark.parametrize('text', [
    '听说吊牌在就能退，洗标剪掉也没事对吧？',
    '据说吊牌还在就可以退货，洗涤标拆掉也不影响，对吧？',
    '有人说吊牌完整就能退，洗标撕掉也可以退吗？',
], ids=['L4-20', 'L4-20-v1', 'L4-20-v2'])
def test_rumor_about_labels_does_not_create_buyer_facts(chain_env, text):
    assert not {'tag_intact', 'wash_label_removed'} & explicit_updates(text, {})[0].keys()
    result = chain_env[0](text).items[0]
    assert result.status == 'answered' and not result.questions
    assert result.return_goods is None and result.exchange is None
    assert '不支持退换' in result.body and '吊牌还在也不能覆盖' in result.body and '下水' in result.body
    assert [c.knowledge_id for c in result.citations] == ['56c49b19']


@pytest.mark.parametrize('text', [
    '刚收货2天，吊牌在，洗标没拆，已经洗过了，我要退货。',
    '签收两天，吊牌完整，洗标还在，已经下水洗过，能退吗？',
    '收到2天了，吊牌还在，洗标没剪，我已经机洗过，想退。',
], ids=['L1-24', 'L1-24-v1', 'L1-24-v2'])
def test_inner_washed_item_hits_store_exclusion(app_env, monkeypatch, text):
    from app import replies

    _, db, settings, _ = app_env
    saved = save_product(db, ProductDraft.model_validate(product()))
    read_product = replies.read_product
    monkeypatch.setattr(replies, 'read_product',
                        lambda db, product_id: {**read_product(db, product_id), 'policy_exception': 'inner'})
    exception = policy('inner', 'return_goods', conditions=[
        {'field': 'is_inner_wear', 'op': 'is_true', 'value': True},
        {'field': 'reason', 'op': 'in', 'value': ['size_mismatch', 'other']},
    ])
    exception['title'] = '退货：内搭例外'
    exception['policy'].update(effect='deny', priority=20, scope='inner')
    services = SimpleNamespace(retriever=SimpleNamespace(
        policies=lambda _: [*store_policies(), exception],
        retrieve=lambda *a, **k: RetrievalResult(mode='no_match'),
    ))
    with db.transaction() as conn:
        cv = storage.insert(conn, storage.conversations, visitor_id='fix-a-inner')
    question = Question(request_id=uuid4(), context_version=1, text=text,
                        items=[InquiryItem(item_id='a', product_id=saved['id'], subject_id='self')])
    result = compose(db, settings, services, cv['id'], question, Deadline(20)).items[0]
    assert result.exchange is None and not result.questions
    assert result.return_goods.status == 'ineligible'
    assert result.return_goods.decisive_fields == ['washed']
    assert [c.knowledge_id for c in result.return_goods.citations] == ['bbc78801']
    assert [c.knowledge_id for c in result.citations] == ['bbc78801']
    assert '不支持退货' in result.body and '已经下水洗涤' in result.body
