"""FIX-C: isolated HTTP answers and persisted sizing facts."""
import json
from pathlib import Path

import pytest
from sqlalchemy import func, select

from app import storage as s
from app.contracts import ProductDraft
from app.explicit_facts import explicit_updates
from app.intent import classify
from app.products import save_product
from seed_general_faq import FAQS
from test_p9_faq_release import add_knowledge
from test_s11_general import ask


@pytest.fixture(scope='module')
def product_payloads():
    source = Path(__file__).resolve().parents[1] / 'evaluation/seeds/yd-20261205.json'
    return {r['sku']: r['payload'] for r in json.loads(source.read_text(encoding='utf-8'))['records']['products']}


@pytest.fixture
def sizing_client(app_env, monkeypatch, product_payloads):
    client, db, settings, app = app_env
    assert client.get('/api/health').status_code == 200
    assert not settings.cloud_calls_enabled

    def forbidden(*args, **kwargs):
        pytest.fail('FIX-C must use local rules without model calls')

    monkeypatch.setattr(app.state.services.models, 'text', forbidden)
    monkeypatch.setattr(app.state.services.models, 'vision', forbidden)

    def model_calls():
        with db.transaction() as conn:
            return conn.execute(select(func.count()).select_from(s.model_calls)).scalar_one()

    before = model_calls()
    add_knowledge(db, kind='faq', **next(f for f in FAQS if f['title'] == '选码为何需要身体数据'))

    def create(sku):
        p = save_product(db, ProductDraft.model_validate({**product_payloads[sku], 'images': []}))
        add_knowledge(db, kind='faq', product_id=p['id'], title=p['name'] + '是什么版型',
                      question='这件是什么版型？', body='直筒版型。')
        return p

    def selected(cv, p, text):
        items = [{'item_id': 'i1', 'product_id': p['id'], 'subject_id': 'self'}]
        cv, _, _, answer = ask(client, app, text, items=items, cv=cv)
        assert answer['execution_mode'] == 'rules' and answer['conversation_state'] == 'ai'
        result, = answer['items']
        assert result['product_id'] == p['id'] and result['subject_id'] == 'self'
        assert result['exchange'] is None and result['return_goods'] is None
        facts = client.get(f"/api/conversations/{cv['id']}").json()['items'][0]['facts']
        assert not any(f['conflict'] for f in facts.values())
        return result, {k: f['value'] for k, f in facts.items()}

    yield client, app, create, selected
    assert model_calls() == before == 0


@pytest.mark.parametrize('text', [
    '选好了，我165厘米，120斤，喜欢合身，穿几码？',
    '就这条，身高165cm 体重120 斤，想穿得合身，选多少码？',
    '这款我选好了，165cm 60公斤，偏好合身，该买哪个码？',
], ids=['original', 'spaced-jin', 'explicit-kg'])
def test_l2_29_selects_product_and_normalizes_weight(sizing_client, text):
    client, app, create, select_size = sizing_client
    p = create('YD-004')
    cv, _, _, first = ask(client, app, '我165，120，牛仔裤选几码？')
    assert first['execution_mode'] == 'rules' and first['general']['status'] == 'need_info'
    assert not first['items'] and '哪一款' in first['general']['body']
    cv = client.get(f"/api/conversations/{cv['id']}").json()
    result, facts = select_size(cv, p, text)
    assert result['status'] == 'answered' and result['size_recommendations'] == ['30']
    assert not result['questions']
    assert facts == {'height_cm': 165, 'weight_kg': 60, 'preference': 'fitted'}
    citation, = result['citations']
    assert (citation['source_type'], citation['knowledge_id'], citation['version']) == ('product', p['id'], p['version'])


@pytest.mark.parametrize('text', [
    '我165 120，裤子穿几码？',
    '165cm 120，这条裤子选多少码？',
    '身高165 体重120，该选几码？',
], ids=['original', 'height-unit', 'labelled'])
def test_l4_15_only_asks_for_unit(sizing_client, text):
    _, _, create, select_size = sizing_client
    result, facts = select_size(None, create('YD-004'), text)
    assert result['status'] == 'need_info' and not result['size_recommendations']
    assert result['body'] == '120 是斤还是公斤？'
    assert result['questions'] == [result['body']]
    assert facts == {'height_cm': 165}


@pytest.mark.parametrize('sku,preference,text', [
    pytest.param(f'YD-{number:03d}', preference, text, id=f'L2-{number:02d}-{variant}')
    for number in range(1, 7)
    for fit, preference in [('合身', 'fitted') if number <= 4 else ('宽松', 'relaxed')]
    for variant, text in enumerate((
        f'我64公斤，喜欢{fit}，该选几码？',
        f'我64kg，想穿得{fit}一点，这款选多少码？',
        f'我128斤，偏好{fit}版型，买哪个码合适？',
    ))
])
def test_l2_01_to_06_only_ask_for_height(sizing_client, sku, preference, text):
    _, _, create, select_size = sizing_client
    p = create(sku)
    result, facts = select_size(None, p, text)
    assert result['status'] == 'need_info' and not result['size_recommendations']
    assert result['questions'] == ['请再提供身高（厘米），才能按本款规则选码。']
    assert '直筒版型' not in result['body']
    assert all(c['source_type'] == 'product' and c['knowledge_id'] == p['id'] for c in result['citations'])
    assert facts == {'weight_kg': 64, 'preference': preference}


@pytest.mark.parametrize('text,expected', [
    ('165 60', 60),
    ('165cm 120斤', 60),
    ('165 160斤', 80),
    ('身高165 体重120公斤', 120),
])
def test_explicit_units_and_reasonable_bare_pairs_have_no_clarification(text, expected):
    facts, questions = explicit_updates(text, {})
    assert classify(text) == 'product' and not questions
    assert {k: f.value for k, f in facts.items()} == {'height_cm': 165, 'weight_kg': expected}


def test_ambiguous_weight_is_not_a_second_height():
    facts, questions = explicit_updates('165cm 150', {})
    assert questions == ['150 是斤还是公斤？']
    assert {k: f.value for k, f in facts.items()} == {'height_cm': 165}
