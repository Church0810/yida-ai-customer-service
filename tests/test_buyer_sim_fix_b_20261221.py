"""FIX-B buyer simulation regressions against isolated published data."""
from types import SimpleNamespace
from uuid import uuid4

import pytest

from app import storage as s
from app.adapters import Deadline
from app.contracts import InquiryItem, ProductDraft, Question
from app.products import save_product
from app.replies import compose, size_measurement_query
from seed_general_faq import FAQS
from test_p9_faq_release import add_knowledge
from test_size_gap import product


TOP_QUERIES = ('L码的衣长是多少厘米呀？', 'L 码衣长多少？', '想知道 L 码衣长有多长。')
PANTS_QUERIES = ('30码的裤长是多少厘米呀？', '30 码裤长几厘米？', '请问30码裤长多长？')
MEASUREMENT_CASES = [
    ('L1-05', 'YD-001', 'L', '衣长', 72, TOP_QUERIES),
    ('L1-13', 'YD-002', 'L', '衣长', 70, TOP_QUERIES),
    ('L1-21', 'YD-003', 'L', '衣长', 64, TOP_QUERIES),
    ('L1-29', 'YD-004', '30', '裤长', 102, PANTS_QUERIES),
    ('L1-37', 'YD-005', 'L', '衣长', 74, TOP_QUERIES),
    ('L1-45', 'YD-006', 'L', '衣长', 98, TOP_QUERIES),
]


def create_product(db, sku):
    draft = ProductDraft.model_validate({**product(sku), 'images': []})
    saved = save_product(db, draft)
    return save_product(db, draft, saved['id'], 1)


def ask(app_env, text, *products, simulate_allowance=True):
    _, db, settings, _ = app_env
    assert not settings.cloud_calls_enabled
    with db.transaction() as conn:
        cv = s.insert(conn, s.conversations, visitor_id='fix-b')
    items = [InquiryItem(item_id=f'item{i}', product_id=p['id'], subject_id='self')
             for i, p in enumerate(products)]
    q = Question(request_id=uuid4(), context_version=1, text=text, items=items)
    # Neither a model nor a retriever is available to these deterministic routes.
    allowance = object() if simulate_allowance else None
    return compose(db, settings, SimpleNamespace(), cv['id'], q, Deadline(2), allowance=allowance)


@pytest.mark.parametrize('sku,size,label,value,text', [
    pytest.param(sku, size, label, value, text, id=f'{case}-{i}')
    for case, sku, size, label, value, queries in MEASUREMENT_CASES
    for i, text in enumerate(queries)
])
def test_single_size_measurement(app_env, sku, size, label, value, text):
    p = create_product(app_env[1], sku)
    batch = ask(app_env, text, p)
    result, = batch.items
    trace = batch.traces[result.item_id]
    assert trace['route'] == 'size_measurement' and trace['scripts'] == []
    assert result.status == 'answered' and not result.questions and not result.size_recommendations
    assert result.body == f"{p['name']} {size} 码{label}为 {value} 厘米。这是成衣尺寸，不是人体尺寸。"
    citation, = result.citations
    assert (citation.source_type, citation.knowledge_id, citation.version) == ('product', p['id'], 2)
    assert f'{size}码：' in citation.excerpt and f'{label}{value}厘米' in citation.excerpt
    if label == '裤长':
        assert '衣长' not in citation.excerpt


@pytest.mark.parametrize('text,size,label', [
    ('XS码衣长多少？', 'XS', '衣长'),
    ('L 码的内缝长是多少？', 'L', '内缝长'),
])
def test_missing_measurement_uses_only_product_citation(app_env, text, size, label):
    db = app_env[1]
    p = create_product(db, 'YD-001')
    for faq in FAQS[:4]:
        add_knowledge(db, kind='faq', **faq)
    batch = ask(app_env, text, p)
    result, = batch.items
    assert batch.traces[result.item_id]['route'] == 'size_measurement'
    assert result.status == 'need_info' and not result.questions and not result.size_recommendations
    assert result.body == f'该款尺码表未提供 {size} 码的{label}数据，无法确认。'
    citation, = result.citations
    assert (citation.source_type, citation.knowledge_id, citation.version) == ('product', p['id'], 2)


@pytest.mark.parametrize('text', ['能看下成衣尺码表吗？', '请发一下这款尺寸表。', '这款成衣尺码表是什么？'])
def test_l1_28_pants_table_uses_pants_length(app_env, text):
    p = create_product(app_env[1], 'YD-004')
    result, = ask(app_env, text, p, simulate_allowance=False).items
    assert result.status == 'answered' and not result.questions
    citation, = result.citations
    assert (citation.source_type, citation.knowledge_id, citation.version) == ('product', p['id'], 2)
    assert result.body == citation.excerpt
    assert all(f'裤长{value}厘米' in result.body for value in (100, 102, 104))
    assert '衣长' not in result.body


@pytest.mark.parametrize('sku,title,text', [
    pytest.param(None, '尺码表怎么看', '衣服尺码表我看不懂，应该看哪几项？', id='L1-58-0'),
    pytest.param(None, '尺码表怎么看', '尺寸表应该怎么读？', id='L1-58-1'),
    pytest.param(None, '尺码表怎么看', '成衣的尺码表要看哪些项目？', id='L1-58-2'),
    pytest.param('YD-004', '成衣与人体尺寸区别', '成衣腰围是我身体的腰围吗？', id='L1-59-0'),
    pytest.param('YD-004', '成衣与人体尺寸区别', '成衣胸围和身体胸围一样吗？', id='L1-59-1'),
    pytest.param('YD-004', '成衣与人体尺寸区别', '平铺尺寸跟人体尺寸有什么区别？', id='L1-59-2'),
])
def test_size_concept_quotes_only_published_store_faq(app_env, sku, title, text):
    db = app_env[1]
    faq = next(f for f in FAQS if f['title'] == title)
    saved = add_knowledge(db, kind='faq', **faq)
    if sku:
        p = create_product(db, sku)
        add_knowledge(db, kind='faq', product_id=p['id'], **{**faq, 'body': '商品 FAQ，不是全店原文。'})
        batch = ask(app_env, text, p)
        result, = batch.items
        assert not result.size_recommendations
        trace = batch.traces[result.item_id]
    else:
        batch = ask(app_env, text)
        result, trace = batch.general, batch.traces['general']
    assert trace['route'] == 'size_concept' and trace['scripts'] == []
    assert result.status == 'answered' and not result.questions and result.body == faq['body']
    assert '半围' in result.body and '全围' in result.body
    citation, = result.citations
    assert (citation.source_type, citation.knowledge_id, citation.version) == ('knowledge', saved['id'], 1)
    assert citation.title == title and citation.excerpt == faq['body']


def test_measurement_stays_on_named_product(app_env):
    shirt = create_product(app_env[1], 'YD-001')
    coat = create_product(app_env[1], 'YD-006')
    batch = ask(app_env, 'YD-001 L码衣长多少？', shirt, coat)
    addressed, other = batch.items
    assert '72 厘米' in addressed.body and addressed.citations[0].knowledge_id == shirt['id']
    assert batch.traces[other.item_id]['route'] == 'context_not_addressed'
    assert not other.body and not other.citations
    ambiguous = ask(app_env, 'L码衣长多少？', shirt, coat)
    assert all(trace['route'] == 'context_clarification' for trace in ambiguous.traces.values())
    assert [question for item in ambiguous.items for question in item.questions] == ['您指的是哪一件？']


@pytest.mark.parametrize('text', ['YD-004裤长多少？', '腰围80厘米，裤长多长？', '80.5厘米腰围，裤长多少？'])
def test_sku_and_measurement_values_are_not_size_codes(text):
    assert size_measurement_query(text) is None
