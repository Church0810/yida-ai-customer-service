"""FIX-D: bound product replies and separate wearer facts through HTTP."""
import json
from pathlib import Path

import pytest
from sqlalchemy import select

from app import storage as s
from app.contracts import ProductDraft
from app.products import save_product
from test_p9_faq_release import add_knowledge
from test_s11_general import ask


@pytest.fixture(scope='module')
def seed_records():
    seed = Path(__file__).resolve().parents[1] / 'evaluation/seeds/yd-20261205.json'
    return json.loads(seed.read_text(encoding='utf-8'))['records']


@pytest.fixture
def bound_chat(app_env, monkeypatch, seed_records):
    client, db, settings, app = app_env
    assert not settings.cloud_calls_enabled

    def forbidden(*args, **kwargs):
        pytest.fail('FIX-D must use local rules without model calls')

    monkeypatch.setattr(app.state.services.models, 'text', forbidden)
    monkeypatch.setattr(app.state.services.models, 'vision', forbidden)

    def prepare(*skus):
        products, items, published = [], [], {}
        for index, sku in enumerate(skus):
            row = next(r for r in seed_records['products'] if r['sku'] == sku)
            product = save_product(db, ProductDraft.model_validate({**row['payload'], 'images': []}))
            products.append(product)
            items.append(dict(item_id=f'i{index + 1}', product_id=product['id'],
                              subject_id=('family', 'self', 'friend')[index]))
            for topic in ('面料', '版型'):
                title = product['name'] + '是什么' + topic
                faq = next(r['payload'] for r in seed_records['knowledge']
                           if r['online_version'] and r['payload']['title'] == title)
                assert faq['product_id'] == row['id']
                published[sku, topic] = add_knowledge(
                    db, kind='faq', product_id=product['id'], title=title,
                    question=faq['question'], body=faq['body'])
        return products, items, published

    def turn(text, items, cv=None):
        if cv is not None:
            cv = client.get(f"/api/conversations/{cv['id']}").json()
            items = cv['items']
        cv, question, _, answer = ask(client, app, text, items=items, cv=cv)
        assert answer['execution_mode'] == 'rules' and answer['conversation_state'] == 'ai'
        with db.transaction() as c:
            traces = s.get(c, s.requests, question['request_id'])['payload']['trace']
        for bound, result in zip(items, answer['items'], strict=True):
            assert all(result[k] == bound[k] for k in ('item_id', 'product_id', 'subject_id'))
            assert result['exchange'] is None and result['return_goods'] is None
        return cv, answer['items'], traces

    yield client, prepare, turn
    with db.transaction() as c:
        assert not c.execute(select(s.model_calls)).all()


def assert_published_answer(result, record, words):
    assert result['status'] == 'answered' and result['questions'] == []
    assert all(word in result['body'] for word in words)
    assert '您指的是哪一件' not in result['body'] and '当前选中的是' not in result['body']
    citation, = result['citations']
    assert (citation['knowledge_id'], citation['version']) == (record['id'], record['version'])


@pytest.mark.parametrize('case,left,right,material_left,material_right,shape', [
    ('L2-21', 'YD-001', 'YD-004', ('精梳棉', '100%'), ('棉 98%', '氨纶 2%'), ('直筒中腰',)),
    ('L2-22', 'YD-002', 'YD-005', ('棉 95%', '氨纶 5%'), ('聚酯纤维 70%', '粘纤 30%'), ('直筒微落肩',)),
    ('L2-23', 'YD-003', 'YD-006', ('莫代尔 92%', '氨纶 8%'), ('羊毛 60%', '聚酯纤维 40%'), ('H 型中长款',)),
], ids=['L2-21', 'L2-22', 'L2-23'])
@pytest.mark.parametrize('variant', range(3), ids=['original', 'shared', 'separate'])
def test_two_wearers_two_turns(bound_chat, case, left, right, material_left, material_right, shape, variant):
    _, prepare, turn = bound_chat
    products, items, published = prepare(left, right)
    a, b = (p['name'] for p in products)
    first = (
        f'{a}是买给妈妈的，{b}我自己穿，两个都是啥面料？',
        f'{a}和{b}分别是什么材质？',
        f'{a}的成分是什么？{b}又是什么面料？',
    )[variant]
    second = (f'{b}是什么版型？', f'只看{b}的版型。', f'想问一下{right}的版型怎么样？')[variant]
    cv, (one, two), _ = turn(first, items)
    assert_published_answer(one, published[left, '面料'], material_left)
    assert_published_answer(two, published[right, '面料'], material_right)
    assert a not in two['body'] and b not in one['body']
    if case == 'L2-23':
        assert not any(word in two['body'] for word in ('洗护', '洗标', '干洗'))

    _, (unaddressed, selected), traces = turn(second, items, cv=cv)
    assert traces[unaddressed['item_id']]['route'] == 'context_not_addressed'
    assert unaddressed['body'] == '' and not unaddressed['citations'] and not unaddressed['questions']
    assert_published_answer(selected, published[right, '版型'], shape)


@pytest.mark.parametrize('text', ['这个是什么面料？', '想知道这件的版型', '我165厘米60公斤，穿几码？'])
def test_unnamed_product_prompts_once(bound_chat, text):
    _, prepare, turn = bound_chat
    _, items, _ = prepare('YD-001', 'YD-006')
    _, results, _ = turn(text, items)
    clarification = '您指的是哪一件？'
    assert [q for result in results for q in result['questions']] == [clarification]
    assert [result['body'] for result in results] == [clarification, '']
    assert all(not result['citations'] for result in results)


def test_scoped_topics_and_wearer_facts_do_not_cross(bound_chat):
    client, prepare, turn = bound_chat
    (a, b, _), items, published = prepare('YD-001', 'YD-006', 'YD-004')
    cv, (one, two, unaddressed), traces = turn(
        f"{a['name']}是什么面料？{b['name']}是什么版型？", items)
    assert_published_answer(one, published['YD-001', '面料'], ('精梳棉',))
    assert_published_answer(two, published['YD-006', '版型'], ('H 型中长款',))
    assert traces[unaddressed['item_id']]['route'] == 'context_not_addressed'
    assert not unaddressed['body'] and not unaddressed['citations']

    cv, _, _ = turn(f"{a['name']}妈妈身高158cm体重52公斤；{b['name']}我身高172cm体重64公斤", items, cv=cv)
    saved = client.get(f"/api/conversations/{cv['id']}").json()['items']
    assert {item['subject_id']: {k: f['value'] for k, f in item['facts'].items()} for item in saved} == {
        'family': {'height_cm': 158, 'weight_kg': 52},
        'self': {'height_cm': 172, 'weight_kg': 64},
        'friend': {},
    }
