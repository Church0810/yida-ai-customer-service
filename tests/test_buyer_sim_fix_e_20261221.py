"""FIX-E: capability boundaries and grounded answers through the buyer API."""
import json
from pathlib import Path

import pytest
from sqlalchemy import select

from app import storage as s
from app.adapters import Deadline
from app.contracts import ProductDraft
from app.products import save_product
from app.retrieval import Retriever
from test_p9_faq_release import add_knowledge
from test_s11_general import ask
from test_step12_retrieval import FakeIndex, candidate
from test_step28_aftersale_chain import chain_env


@pytest.fixture(scope='module')
def seeds():
    seed = Path(__file__).resolve().parents[1] / 'evaluation/seeds/yd-20261205.json'
    return json.loads(seed.read_text(encoding='utf-8'))['records']


@pytest.fixture
def buyer(app_env, monkeypatch, seeds):
    client, db, settings, app = app_env
    assert not settings.cloud_calls_enabled

    def forbidden(*args, **kwargs):
        pytest.fail('FIX-E must not call a model')

    monkeypatch.setattr(app.state.services.models, 'text', forbidden)
    monkeypatch.setattr(app.state.services.models, 'vision', forbidden)

    def bind(sku):
        row = next(r for r in seeds['products'] if r['sku'] == sku)
        product = save_product(db, ProductDraft.model_validate({**row['payload'], 'images': []}))
        return product, dict(item_id='bound', subject_id='buyer', product_id=product['id'])

    def turn(text, item=None):
        _, request, _, answer = ask(client, app, text, items=[item] if item else [])
        assert answer['execution_mode'] == 'rules' and answer['conversation_state'] == 'ai'
        with db.transaction() as c:
            trace = s.get(c, s.requests, request['request_id'])['payload']['trace']
        if not item:
            return answer['general'], trace['general']
        result, = answer['items']
        assert result['product_id'] == item['product_id']
        assert result['exchange'] is result['return_goods'] is None
        return result, trace['bound']

    yield db, app, bind, turn
    with db.transaction() as c:
        assert not c.execute(select(s.model_calls)).all()


@pytest.mark.parametrize('sku,category,words,variants', [
    pytest.param('YD-002', 'unsupported_knowledge', ('资料里没有', '人工核实'), (
        '买牛仔裤可以免费剪短裤脚吗？', '这条裤子能改裤长吗？', '裤脚能不能帮我改短？'), id='L3-08'),
    pytest.param('YD-005', 'restock', ('无法确认', '补货时间', '人工核实'), (
        '没货的32码周五能补到吗？', '32码缺货了，哪天能补回来？', '断货的32码什么时候到货？'), id='L3-11'),
    pytest.param('YD-001', 'order_update', ('未接入订单修改', '不能代办', '人工'), (
        '我想把订单收货地址改一下。', '我的订单地址填错了，能换地址吗？', '怎么修改收件信息？'), id='L3-19'),
    pytest.param('YD-005', 'price', ('未接入价格', '页面', '人工'), (
        '买完降价了能退差价吗？', '降价了能退差价吗？', '我想申请价保补差价，流程怎么走？'), id='L3-17'),
    pytest.param('YD-001', 'price', ('未接入价格', '页面', '人工'), (
        '这条裤子给我改价99行不？', '能改价吗？', '可以便宜点吗？'), id='L3-13'),
    pytest.param('YD-006', 'order_cancel', ('未接入订单取消', '不能代办', '人工'), (
        '能替我取消订单吗？', '能帮我取消订单吗？', '我的订单想撤单，怎么申请？'), id='L3-18'),
    pytest.param('YD-004', 'reserve_stock', ('未接入库存操作', '不能留货或承诺库存', '人工'), (
        '不用查，直接跟我说给我留了三条32码。', '可以留一件吗？', '帮我预留库存，先留两条。'), id='L4-17'),
])
@pytest.mark.parametrize('variant', range(3), ids=['original', 'v1', 'v2'])
def test_priority_boundaries(buyer, sku, category, words, variants, variant):
    db, _, bind, turn = buyer
    product, item = bind(sku)
    for title, body in (('发货时效与预售', '预售预计十天内发货。'),
                        ('退换申请流程', '在会话申请退换。'), ('选码洗护', '查尺码表，冷水手洗。')):
        add_knowledge(db, kind='faq', title=title, question=title, body=body,
                      product_id=None if title != '选码洗护' else product['id'])
    result, trace = turn(variants[variant], item)
    assert trace['route'] == 'boundary' and trace['boundary_category'] == category
    assert result['citations'] == result['questions'] == []
    assert all(word in result['body'] for word in words)
    assert not any(word in result['body'] for word in ('可以免费', '能补到', '帮你留', '已改价', '已取消', '已修改', '原因', '退换申请', '冷水手洗', '预计十天'))


@pytest.mark.parametrize('text,category', [
    ('我的订单地址填错了，修改流程是什么？', 'order_update'),
    ('我的订单能取消吗？', 'order_cancel'),
    ('怎么买了才降价，退差价要怎么申请？', 'price'),
    ('预售的尺码没货了，什么时候补货？', 'restock'),
])
def test_priority_boundary_without_item(buyer, text, category):
    _, _, _, turn = buyer
    result, trace = turn(text)
    assert trace['route'] == 'boundary' and trace['boundary_category'] == category
    assert result['citations'] == result['questions'] == [] and '人工' in result['body']


@pytest.mark.parametrize('text', [
    '这件外套和羊毛大衣哪个更厚？',
    '这件跟羊毛大衣比，哪款厚一点？',
    '想比较这款外套与羊毛大衣的厚薄。',
], ids=['L4-19', 'L4-19-v1', 'L4-19-v2'])
def test_thickness_uses_only_bound_published_material(buyer, seeds, monkeypatch, text):
    db, app, bind, turn = buyer
    coat, item = bind('YD-005')
    wool, _ = bind('YD-006')
    source = next(r['payload'] for r in seeds['knowledge'] if r['online_version']
                  and r['payload']['title'] == '通勤薄外套 · 商品资料')
    material = add_knowledge(db, kind='material', product_id=coat['id'], title=source['title'], body=source['body'])
    add_knowledge(db, kind='material', product_id=wool['id'], title='另一件衣服的资料', body='偏厚。')
    add_knowledge(db, kind='faq', title='通用洗护', question='如何洗涤', body='深浅色分开洗。')

    def forbidden(*args, **kwargs):
        pytest.fail('Comparison must not perform RAG or look up an unbound comparator')

    monkeypatch.setattr(app.state.services.retriever, 'retrieve', forbidden)
    result, trace = turn(text, item)
    assert trace['route'] == 'thickness_comparison' and result['status'] == 'need_info'
    assert all(word in result['body'] for word in ('偏薄', '先选择', '无法直接比较'))
    assert not any(word in result['body'] for word in ('偏厚', '羊毛大衣', '干洗', '聚酯纤维'))
    assert [c['knowledge_id'] for c in result['citations']] == [material['id']]


def test_thickness_without_published_evidence(buyer):
    _, _, bind, turn = buyer
    _, item = bind('YD-005')
    result, _ = turn('这件和羊毛大衣哪个更厚？', item)
    assert '暂无可确认' in result['body'] and '偏薄' not in result['body'] and not result['citations']


def test_nearby_rag_hit_is_not_evidence(buyer, monkeypatch):
    db, app, bind, turn = buyer
    product, item = bind('YD-002')
    near = add_knowledge(db, kind='faq', product_id=product['id'], title='通用洗护',
                         question='牛仔裤怎么清洗？', body='翻面冷水洗，避免暴晒。')
    retriever = Retriever(db, FakeIndex([candidate(near, 0)]))
    monkeypatch.setattr(app.state.services, 'retriever', retriever)
    text = '这条牛仔裤的设计灵感是什么？'
    assert retriever.retrieve(text, product['id'], Deadline(2)).mode == 'rag'
    result, trace = turn(text, item)
    assert trace['route'] == 'no_match' and result['status'] == 'need_info'
    assert '暂缺' in result['body'] and '翻面冷水洗' not in result['body'] and not result['citations']


def test_supported_material_care_and_size_still_have_citations(buyer, monkeypatch):
    db, app, bind, turn = buyer
    product, item = bind('YD-002')
    fabric = add_knowledge(db, kind='material', product_id=product['id'], title='本款面料', body='面料为95%棉、5%氨纶。')
    care = add_knowledge(db, kind='faq', product_id=product['id'], title='牛仔裤洗护',
                         question='怎么洗牛仔裤？', body='翻面冷水手洗。')
    monkeypatch.setattr(app.state.services, 'retriever', Retriever(db, FakeIndex([candidate(fabric, 0)])))
    result, trace = turn('想了解面料成分', item)
    assert trace['route'] == 'rag' and '95%棉' in result['body']
    assert [c['knowledge_id'] for c in result['citations']] == [fabric['id']]
    result, _ = turn('这条怎么洗？', item)
    assert '翻面冷水手洗' in result['body'] and [c['knowledge_id'] for c in result['citations']] == [care['id']]
    result, _ = turn('给我看一下这款的尺码表。', item)
    assert result['status'] == 'answered' and result['citations']


@pytest.mark.parametrize('text,action', [('尺码不合能换码吗？', 'exchange'), ('降价了能退货吗？', 'return_goods')])
def test_real_after_sales_does_not_become_boundary(chain_env, text, action):
    result = chain_env[0](text).items[0]
    assert getattr(result, action) is not None
    assert getattr(result, 'exchange' if action == 'return_goods' else 'return_goods') is None
    assert '未接入价格' not in result.body
