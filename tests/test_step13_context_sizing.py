from app.contracts import InquiryItem,ProductDraft,ItemsUpdate
from app.context import extract_explicit,context_items
from app.sizing import recommend,recommend_many

def fact(value,source='user'):return dict(value=value,source=source,source_id='test-message',context_version=1)
def product(sku='S',chest=(88,96)):
    return dict(sku=sku,name='模拟服装',category='上衣',active=True,attributes={},measurement_type='garment',circumference='full',unit='cm',size_rows=[dict(size='M',measurements={'chest_cm':100}),dict(size='L',measurements={'chest_cm':108})],size_rules=[dict(size='M',ranges={'chest_cm':list(chest)},source='已审核样例')])
def item(id='a',product_id='shirt',subject='me',**facts):return InquiryItem(item_id=id,product_id=product_id,subject_id=subject,facts={k:fact(v) for k,v in facts.items()})

def test_sizing_missing_table_only_overlap_outside_and_preference():
    p=product()
    result=recommend(item(height_cm=170,weight_kg=60),p)
    assert not result.size_recommendations and '胸围' in result.questions[0]
    p['size_rules']=[]
    assert not recommend(item(chest_cm=90),p).size_recommendations
    p=product();p['size_rules'].append(dict(size='L',ranges={'chest_cm':[90,100]},source='已审核样例'))
    assert recommend(item(chest_cm=92),p).size_recommendations==['M']
    assert recommend(item(chest_cm=110),p).status=='human_review'
    p['size_rules'][0]['preference']='relaxed';p['size_rules']=p['size_rules'][:1]
    single=recommend(item(chest_cm=92),p)
    assert single.size_recommendations==['M'] and not single.questions and single.body=='按本款审核规则，建议 M 码（胸围 88–96厘米）。'
    assert recommend(item(chest_cm=92,preference='relaxed'),p).size_recommendations==['M']
    p['size_rules'].append(dict(size='L',ranges={'chest_cm':[90,100]},preference='fitted',source='已审核样例'))
    assert '偏好' in recommend(item(chest_cm=92),p).questions[0]

def test_overlap_prefers_explicit_preference_and_breaks_ties_by_table_order():
    p=product()
    p['size_rules'].insert(0,dict(size='L',ranges={'chest_cm':[88,96]},source='已审核样例'))
    assert recommend(item(chest_cm=92),p).size_recommendations==['M']
    p['size_rules'][0].update(preference='relaxed',ranges={'chest_cm':[92,100]})
    assert recommend(item(chest_cm=92,preference='relaxed'),p).size_recommendations==['L']
    assert recommend(item(chest_cm=92,preference='fitted'),p).size_recommendations==['M']

def test_multi_products_subjects_and_total_question_limit():
    items=[item('a','shirt','me'),item('b','pants','friend'),item('c','shirt','child')]
    results=recommend_many(items,{'shirt':product(),'pants':product('P',(100,110))})
    assert sum(len(r.questions) for r in results)==2
    results=recommend_many([item('a','shirt','me',chest_cm=92),item('b','pants','friend',chest_cm=105)],{'shirt':product(),'pants':product('P',(100,110))})
    assert all(r.size_recommendations==['M'] for r in results)
    assert [r.subject_id for r in results]==['me','friend']

def test_context_versions_corrected_dimensions_and_isolation(admin_env):
    client,db,*_=admin_env
    first=client.post('/api/admin/products',json=product()).json()
    other=client.post('/api/admin/products',json=product('OTHER')).json()
    conv=client.post('/api/conversations').json();path='/api/conversations/'+conv['id']+'/items'
    data=dict(context_version=1,items=[item('a',first['id'],'me',chest_cm=92).model_dump(mode='json'),item('b',first['id'],'friend',chest_cm=105).model_dump(mode='json')])
    response=client.put(path,json=data)
    assert response.status_code==200 and response.json()['context_version']==2
    assert client.put(path,json=data).status_code==409
    data=response.json();no_op=client.put(path,json=data).json();assert no_op['context_version']==2
    data['items'][0]['facts']['chest_cm']['value']=94
    corrected=client.put(path,json=data).json();assert corrected['context_version']==3
    assert corrected['items'][1]['facts']['chest_cm']['value']==105
    data=corrected;data['items'][0]['product_id']=other['id'];data['items'][0]['facts']['reason']=fact('size_mismatch')
    changed=client.put(path,json=data).json();assert 'reason' not in changed['items'][0]['facts']
    new=client.post('/api/conversations').json()
    assert not context_items(db,new['id'])
    data['context_version']=changed['context_version'];data['items']=data['items'][:1]
    assert len(client.put(path,json=data).json()['items'])==1

def test_fact_source_is_not_forgeable_and_subject_conflicts(admin_env):
    client,*_=admin_env
    p=client.post('/api/admin/products',json=product()).json()
    conv=client.post('/api/conversations').json();path='/api/conversations/'+conv['id']+'/items'
    bad=item('a',p['id'],damage=True).model_dump(mode='json');bad['facts']['damage']['source']='image'
    assert client.put(path,json={'context_version':1,'items':[bad]}).status_code==422
    a=item('a',p['id'],'me',chest_cm=90);b=item('b',p['id'],'me',chest_cm=100)
    assert client.put(path,json={'context_version':1,'items':[a.model_dump(mode='json'),b.model_dump(mode='json')]}).status_code==422

def test_explicit_units_or_labels_and_ambiguous_multi_item():
    parsed,questions=extract_explicit('胸围92cm，身高170厘米，体重60kg', [item()], 'm',1)
    assert parsed[0].facts['chest_cm'].value==92 and not questions
    parsed,_=extract_explicit('胸围92', [item()], 'm',1)
    assert parsed[0].facts['chest_cm'].value==92
    parsed,_=extract_explicit('175 70', [item()], 'm',1)
    assert {k:v.value for k,v in parsed[0].facts.items()}=={'height_cm':175,'weight_kg':70}
    parsed,questions=extract_explicit('他的胸围92cm', [item(),item('b',subject='other')], 'm',1)
    assert questions and all(not i.facts for i in parsed)
