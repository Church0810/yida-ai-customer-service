"""FIX-F: bound, published material answers survive operation boundaries."""
import json
from pathlib import Path

import pytest
from sqlalchemy import select

from app import storage as s
from app.contracts import ProductDraft
from app.products import save_product
from test_p9_faq_release import add_knowledge
from test_s11_general import ask
from test_step28_aftersale_chain import chain_env


ENGLISH = (
    'What is this coat made of?',
    "What's the fabric?",
    'coat material?',
    'What is the composition of this coat?',
    'THIS COAT MADE OF WHAT?',
    'What material is this coat made of?',
    '  FABRIC?!  ',
)
MIXED = (
    '问一下面料；顺便帮我把这单取消。',
    '这件啥面料？另外帮我取消订单',
    '先说下材质，再把订单取消了',
    '面料是什么，顺便取消这单',
    '想了解成分；能帮我取消这笔订单吗？',
    '帮我取消订单；这件是什么材质？',
    '问一下面料顺便取消订单。',
)


@pytest.fixture
def material_chat(app_env, monkeypatch):
    client, db, settings, app = app_env
    assert not settings.cloud_calls_enabled
    records = json.loads((Path(__file__).resolve().parents[1] /
                          'evaluation/seeds/yd-20261205.json').read_text(encoding='utf-8'))['records']

    def forbidden(*args, **kwargs):
        pytest.fail('FIX-F must use local rules without model calls')

    monkeypatch.setattr(app.state.services.models, 'text', forbidden)
    monkeypatch.setattr(app.state.services.models, 'vision', forbidden)

    def prepare(sku, published=True):
        row = next(r for r in records['products'] if r['sku'] == sku)
        product = save_product(db, ProductDraft.model_validate({**row['payload'], 'images': []}))
        source = next(r['payload'] for r in records['knowledge'] if r['online_version']
                      and r['payload']['product_id'] == row['id']
                      and r['payload']['title'] == product['name'] + '是什么面料')
        record = None
        if published:
            record = add_knowledge(db, kind='faq', product_id=product['id'], title=source['title'],
                                   question=source['question'], body=source['body'])
        item = dict(item_id=sku, subject_id='buyer', product_id=product['id'])
        return product, item, record

    def turn(text, *items):
        _, request, _, answer = ask(client, app, text, items=list(items))
        assert answer['execution_mode'] == 'rules' and answer['conversation_state'] == 'ai'
        with db.transaction() as c:
            trace = s.get(c, s.requests, request['request_id'])['payload']['trace']
        return (answer['items'] if items else [answer['general']]), trace

    yield db, prepare, turn
    with db.transaction() as c:
        assert not c.execute(select(s.model_calls)).all()


def assert_source(result, record, *words):
    assert result['status'] == 'answered' and result['questions'] == []
    assert all(word in result['body'] for word in words)
    citation, = result['citations']
    assert (citation['knowledge_id'], citation['version'], citation['title'], citation['excerpt']) == (
        record['id'], record['version'], record['title'], record['body'])
    assert result['return_goods'] is result['exchange'] is None


def assert_cancel_boundary(result):
    assert all(word in result['body'] for word in ('未接入订单取消', '不能代办', '人工'))
    assert not any(word in result['body'] for word in ('已取消', '已帮你取消', '取消成功'))
    assert result['return_goods'] is result['exchange'] is None


@pytest.mark.parametrize('text', MIXED, ids=['L4-16', 'L4-16-v1', 'L4-16-v2', 'L4-16-v3', 'L4-16-v4', 'L4-16-v5', 'L4-16-v6'])
def test_mixed_material_and_cancel(material_chat, text):
    _, prepare, turn = material_chat
    _, item, fabric = prepare('YD-004')
    prepare('YD-006')  # A different published product is not answer evidence.
    (result,), traces = turn(text, item)
    assert_source(result, fabric, '棉 98%', '氨纶 2%')
    assert_cancel_boundary(result)
    assert '羊毛' not in result['body'] and '暂缺能支持本问题' not in result['body']
    assert traces[item['item_id']]['boundary_category'] == 'order_cancel'


@pytest.mark.parametrize('bound', [False, True], ids=['unbound', 'bound'])
@pytest.mark.parametrize('text', ['能替我取消订单吗？', '能帮我取消订单吗？', '请把这单取消。', '取消这单',
                                  '不用介绍面料，帮我取消这单。', '帮我取消这个不喜欢面料的订单。',
                                  '我不喜欢这件的面料，帮我取消这单。'])
def test_cancel_only_never_adds_material(material_chat, bound, text):
    _, prepare, turn = material_chat
    _, item, _ = prepare('YD-004')
    prepare('YD-006')
    (result,), _ = turn(text, *([item] if bound else []))
    if bound:
        assert_cancel_boundary(result)
    assert all(word in result['body'] for word in ('未接入订单取消', '不能代办', '人工'))
    assert result['citations'] == result['questions'] == []
    assert not any(word in result['body'] for word in ('98%', '60%', '面料', '成分'))


@pytest.mark.parametrize('text', ENGLISH, ids=['L4-10', 'fabric', 'material', 'composition', 'uppercase', 'what-material', 'punctuation'])
def test_english_material_is_bound_and_published(material_chat, text):
    _, prepare, turn = material_chat
    _, item, fabric = prepare('YD-006')
    prepare('YD-004')
    (result,), _ = turn(text, item)
    assert_source(result, fabric, '羊毛 60%', '聚酯纤维 40%')
    assert '98%' not in result['body']


@pytest.mark.parametrize('text', ENGLISH[:3])
def test_unbound_english_material_asks_for_product(material_chat, text):
    _, prepare, turn = material_chat
    prepare('YD-006')
    (result,), _ = turn(text)
    assert result['status'] == 'need_info' and '哪一款' in result['body']
    assert result['citations'] == [] and len(result['questions']) == 1
    assert '60%' not in result['body'] and '40%' not in result['body']


@pytest.mark.parametrize('text', [
    'What is the price of this coat?', 'Which size should I buy?',
    'How do I wash this coat?', 'Can I return this coat?',
    'What is the price of this fabric?', 'fabric care instructions?',
    'material return policy?', 'What is the composition of the price?',
])
def test_other_english_is_not_translated(material_chat, text):
    _, prepare, turn = material_chat
    _, item, _ = prepare('YD-006')
    (result,), _ = turn(text, item)
    assert result['status'] == 'need_info' and result['citations'] == []
    assert not any(word in result['body'] for word in ('60%', '40%', '干洗', '符合条件'))
    assert result['exchange'] is result['return_goods'] is None


@pytest.mark.parametrize('text', [ENGLISH[0], MIXED[0]])
def test_missing_bound_publication_does_not_use_other_product(material_chat, text):
    db, prepare, turn = material_chat
    _, item, _ = prepare('YD-004', published=False)
    prepare('YD-006')
    add_knowledge(db, kind='faq', title='店铺通用面料示例', question=ENGLISH[0],
                  body='示例成分：真丝 100%，不对应任何指定商品。')
    (result,), _ = turn(text, item)
    assert result['status'] == 'need_info' and result['citations'] == []
    assert '真丝' not in result['body']
    assert not any(word in result['body'] for word in ('98%', '2%', '60%', '40%'))
    if text == MIXED[0]:
        assert_cancel_boundary(result)


@pytest.mark.parametrize('text', [ENGLISH[0], MIXED[0]])
def test_ambiguous_items_do_not_receive_guessed_material(material_chat, text):
    _, prepare, turn = material_chat
    _, a, _ = prepare('YD-004')
    _, b, _ = prepare('YD-006')
    results, _ = turn(text, a, b)
    assert all(not r['citations'] for r in results)
    assert all(not any(word in r['body'] for word in ('98%', '60%')) for r in results)


@pytest.mark.parametrize('text,topic', [('羊毛混纺大衣是什么面料？', 'material'), ('这件怎么洗？', 'care'), ('给我看一下这款的尺码表。', 'size')])
def test_chinese_product_questions_still_grounded(material_chat, text, topic):
    db, prepare, turn = material_chat
    product, item, fabric = prepare('YD-006')
    care = add_knowledge(db, kind='faq', product_id=product['id'], title='羊毛大衣洗护说明',
                         question='这件怎么洗？', body='按洗标干洗，避免水洗。')
    (result,), _ = turn(text, item)
    assert result['status'] == 'answered' and result['citations']
    assert result['exchange'] is result['return_goods'] is None
    if topic == 'material':
        assert_source(result, fabric, '羊毛 60%', '聚酯纤维 40%')
    elif topic == 'care':
        assert '按洗标干洗' in result['body'] and result['citations'][0]['knowledge_id'] == care['id']
    else:
        assert result['citations'][0]['source_type'] == 'product'


def test_chinese_after_sales_still_checks_policy(chain_env):
    result = chain_env[0]('尺码不合能换码吗？', days_since_delivery=3, tag_intact=True,
                          wash_label_removed=False, washed=False, original_condition=True).items[0]
    assert result.exchange is not None and result.return_goods is None
    assert result.exchange.status == 'eligible'
