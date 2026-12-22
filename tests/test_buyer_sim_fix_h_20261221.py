"""FIX-H: a care answer must match the bound product, even through RAG."""
import pytest

from app.contracts import ProductDraft
from app.products import save_product
from test_buyer_sim_fix_e_20261221 import buyer, seeds
from test_buyer_sim_fix_g_20261221 import index_records, publish_copy, published
from test_p9_faq_release import add_knowledge


WOOL = '羊毛混纺衣物护理'
COAT = '通勤薄外套怎么洗'
SHIRT = '云感棉衬衫怎么洗'


def assert_own_care(result, trace, record, word):
    assert result['status'] == 'answered' and trace['route'] == 'faq'
    assert trace['care_selection']['source'] == 'product_faq'
    assert word in result['body']
    assert all(word not in result['body'] for word in (WOOL, '羊毛及含羊毛混纺', '专业干洗'))
    assert [(c['knowledge_id'], c['title']) for c in result['citations']] == [(record['id'], record['title'])]


@pytest.mark.parametrize('text', ['这个外套能机冼吗？', '这个外套能机冼不？', '请问能机冼吗？'])
def test_machine_wash_typo_uses_own_care_faq(buyer, published, monkeypatch, text):
    db, app, bind, turn = buyer
    product, item = bind('YD-005')
    own = publish_copy(db, product, published[COAT])
    wool = publish_copy(db, {'id': None}, published[WOOL])
    index_records(app, db, monkeypatch, wool, own)
    result, trace = turn(text, item)
    assert_own_care(result, trace, own, '不可机洗甩干')


@pytest.mark.parametrize('sku,text,title,word', [
    ('YD-005', '薄外套洗衣机能甩干吗？', COAT, '不可机洗甩干'),
    ('YD-001', '衬衫能用洗衣机洗吗？', SHIRT, '轻柔'),
])
def test_normal_washing_uses_only_bound_products_evidence(buyer, published, monkeypatch, sku, text, title, word):
    db, app, bind, turn = buyer
    product, item = bind(sku)
    own = publish_copy(db, product, published[title])
    wool = publish_copy(db, {'id': None}, published[WOOL])
    index_records(app, db, monkeypatch, wool, own)
    result, trace = turn(text, item)
    assert result['status'] == 'answered' and trace['route'] in ('faq', 'rag')
    assert word in result['body'] and '专业干洗' not in result['body']
    assert [(c['knowledge_id'], c['title']) for c in result['citations']] == [(own['id'], title)]


@pytest.mark.parametrize('title,body', [
    (WOOL, '羊毛混纺的脱水要求以洗标为准。'),
    ('牛仔衣物护理', '牛仔衣服的脱水要求以洗标为准。'),
])
def test_rag_rejects_incompatible_global_care(buyer, monkeypatch, title, body):
    db, app, bind, turn = buyer
    _, item = bind('YD-005')
    wrong = add_knowledge(db, kind='faq', title=title, question='怎么护理？', body=body)
    index_records(app, db, monkeypatch, wrong)
    result, trace = turn('这个外套能脱水不？', item)
    assert 'care_selection' not in trace
    assert result['status'] == 'need_info' and trace['route'] == 'no_match'
    assert body not in result['body'] and not result['citations']


@pytest.mark.parametrize('known_fibre', [False, True], ids=['unknown-neutral', 'known-compatible'])
def test_rag_keeps_compatible_global_care(buyer, monkeypatch, known_fibre):
    db, app, bind, turn = buyer
    if known_fibre:
        _, item = bind('YD-005')
        title, body = '化学纤维护理', '聚酯纤维脱水前请核对洗标。'
    else:
        product = save_product(db, ProductDraft(sku='unknown', name='待核实外套', category='外套',
            measurement_type='garment', circumference='full', unit='cm'))
        item = dict(item_id='bound', subject_id='buyer', product_id=product['id'])
        title, body = '通用衣物护理', '脱水前请核对洗标。'
    # 没在标题/问题提及牛仔，仍不可当成未知纤维适用的说明。
    wrong = add_knowledge(db, kind='faq', title='简单洗护', question='怎么护理？', body='牛仔衣物脱水前请核对洗标。')
    good = add_knowledge(db, kind='faq', title=title, question='怎么护理？', body=body)
    index_records(app, db, monkeypatch, wrong, good)
    result, trace = turn('这个外套能脱水不？', item)
    assert result['status'] == 'answered' and trace['route'] == 'rag' and 'care_selection' not in trace
    assert body in result['body'] and wrong['body'] not in result['body']
    assert [c['knowledge_id'] for c in result['citations']] == [good['id']]


@pytest.mark.parametrize('bind_sku,text', [(None, '这个外套能机冼吗？'), ('YD-005', '这件外套的设计灵感是什么？')])
def test_unbound_or_unrelated_question_does_not_quote_global_care(buyer, published, monkeypatch, bind_sku, text):
    db, app, bind, turn = buyer
    item = bind(bind_sku)[1] if bind_sku else None
    wool = publish_copy(db, {'id': None}, published[WOOL])
    index_records(app, db, monkeypatch, wool)
    result, _ = turn(text, item)
    assert result['status'] == 'need_info' and not result['citations'] and '专业干洗' not in result['body']
