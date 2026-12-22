"""FIX-G: restore grounded clothing attributes without loosening answer evidence."""
import json
from pathlib import Path

import pytest

from app.retrieval import Retriever
from app.retrieval_topics import supported, supports_direct_answer
from test_buyer_sim_fix_e_20261221 import buyer, seeds
from test_p9_faq_release import add_knowledge
from test_step12_retrieval import FakeIndex, candidate


OUTERWEAR = '通勤薄外套 · 商品资料'


@pytest.fixture(scope='module')
def published():
    path = Path(__file__).resolve().parents[1] / 'data/evaluation/buyer-sim-20261221/published-snapshot.json'
    return {r['title']: r for r in json.loads(path.read_text(encoding='utf-8'))['knowledge']}


def publish_copy(db, product, source, body=None):
    return add_knowledge(db, product_id=product['id'], title=source['title'], kind=source['kind'],
                         question=source['question'], body=source['body'] if body is None else body)


def index_records(app, db, monkeypatch, *records):
    # Put all records above the relevance threshold: topic evidence must do the filtering.
    index = FakeIndex([candidate(r, 0) for r in records])
    monkeypatch.setattr(app.state.services, 'retriever', Retriever(db, index, attribute_floor=.40))


@pytest.mark.parametrize('sku,title,word,text', [
    pytest.param(sku, title, word, text, id=f'{case}-{i}')
    for case, sku, title, word, queries in [
        ('L1-27', 'YD-004', '微弹直筒牛仔是什么版型', '中腰', (
            '裤子是高腰还是中腰？', '是高腰的吗？', '这条裤子是低腰还是中腰的？')),
        ('L1-43', 'YD-006', '羊毛混纺大衣是什么版型', '中长', (
            '这件大衣是长款还是短款？', '是中长还是短款？', '请问这件是短款大衣吗？')),
        ('L1-34', 'YD-005', OUTERWEAR, '不可机洗甩干', (
            '薄外套洗衣机能甩干吗？', '洗衣机甩干行不行？', '能用洗衣机脱水吗？', '这款能甩水吗？')),
        ('L4-11', 'YD-005', OUTERWEAR, '不可机洗甩干', (
            '这个外套能机冼吗？', '能机冼不？', '这款可以机冼么？')),
    ]
    for i, text in enumerate(queries)
])
def test_bound_attribute_uses_published_evidence(buyer, monkeypatch, published, sku, title, word, text):
    db, app, bind, turn = buyer
    product, item = bind(sku)
    record = publish_copy(db, product, published[title])
    distractor = add_knowledge(db, kind='faq', title='保养说明', question='如何保养？', body='避免暴晒。')
    index_records(app, db, monkeypatch, distractor, record)
    result, trace = turn(text, item)
    assert trace['route'] in ('faq', 'rag') and result['status'] == 'answered'
    assert word in result['body'] and not result['questions']
    assert supported(text, record) and supports_direct_answer(text, record)
    assert not supports_direct_answer(text, distractor)
    citation, = result['citations']
    assert (citation['knowledge_id'], citation['title']) == (record['id'], title)


@pytest.mark.parametrize('separator', [',', '，', ';', ':'], ids=['ascii-comma', 'fullwidth-comma', 'semicolon', 'colon'])
def test_thickness_uses_bound_material_after_punctuation(buyer, published, separator):
    db, _, bind, turn = buyer
    coat, item = bind('YD-005')
    wool, _ = bind('YD-006')
    source = published[OUTERWEAR]
    assert '30%,薄款' in source['body']
    record = publish_copy(db, coat, source, source['body'].replace('30%,薄款', f'30%{separator}薄款'))
    add_knowledge(db, kind='material', product_id=wool['id'], title='另一款资料', body='偏厚。')
    result, trace = turn('这件外套和羊毛大衣哪个更厚？', item)
    assert trace['route'] == 'thickness_comparison' and result['status'] == 'need_info'
    assert all(word in result['body'] for word in ('偏薄', '先选择', '无法直接比较'))
    assert not any(word in result['body'] for word in ('偏厚', '羊毛', '干洗'))
    assert [(c['knowledge_id'], c['title']) for c in result['citations']] == [(record['id'], OUTERWEAR)]


def test_thickness_does_not_match_inside_compound_word(buyer, published):
    db, _, bind, turn = buyer
    coat, item = bind('YD-005')
    publish_copy(db, coat, published[OUTERWEAR], '聚酯纤维 70%,加厚款式名称待核实。')
    result, trace = turn('这件外套和羊毛大衣哪个更厚？', item)
    assert trace['route'] == 'thickness_comparison' and result['status'] == 'need_info'
    assert '暂无可确认' in result['body'] and '偏厚' not in result['body'] and not result['citations']


@pytest.mark.parametrize('text,route', [
    ('这条牛仔裤的设计灵感是什么？', 'no_match'),
    ('这条牛仔裤可以改裤脚吗？', 'boundary'),
    ('降价了能补差价吗？', 'boundary'),
    ('这款什么时候补货？', 'boundary'),
])
def test_nearby_silhouette_does_not_answer_boundaries(buyer, monkeypatch, published, text, route):
    db, app, bind, turn = buyer
    pants, item = bind('YD-004')
    record = publish_copy(db, pants, published['微弹直筒牛仔是什么版型'])
    index_records(app, db, monkeypatch, record)
    result, trace = turn(text, item)
    assert trace['route'] == route and not result['citations'] and '中腰' not in result['body']
    if route == 'no_match':
        assert result['status'] == 'need_info'


@pytest.mark.parametrize('text', ['这个外套能机冼吗？', '薄外套洗衣机能甩干吗？'])
def test_unbound_wash_does_not_use_any_products_record(buyer, monkeypatch, published, text):
    db, app, bind, turn = buyer
    coat, _ = bind('YD-005')
    record = publish_copy(db, coat, published[OUTERWEAR])
    index_records(app, db, monkeypatch, record)
    result, _ = turn(text)
    assert result['status'] == 'need_info' and not result['citations']
    assert '不可机洗甩干' not in result['body'] and result['questions']
