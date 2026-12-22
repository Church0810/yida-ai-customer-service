from datetime import datetime,timezone
import pytest
from app.contracts import InquiryItem,Fact
from app.after_sales import decide_item,decide_action

def fact(value,source='user',conflict=False):return Fact(value=value,source=source,source_id='m',context_version=1,conflict=conflict)
def policy(id='size',action='exchange',conditions=None,exceptions=None,product_id=None,combine='all'):
    return dict(id=id,version=1,title='模拟政策 '+id,body='隔离测试规则；不作为真实经营承诺。',source='自编工程夹具',effective_at=datetime.now(timezone.utc).isoformat(),product_id=product_id,policy=dict(action=action,combine=combine,conditions=conditions or [dict(field='reason',op='eq',value='size_mismatch')],exceptions=exceptions or [],auto_decision=True,reviewed=True,review_note='原文核对记录'))
def item(**facts):return InquiryItem(item_id='a',product_id='shirt',subject_id='me',facts={k:v if isinstance(v,Fact) else fact(v) for k,v in facts.items()})
def reason(value):return dict(field='reason',op='eq',value=value)

def test_size_exchange_no_photo_and_return_independent():
    result=decide_item([policy()],item(reason='size_mismatch'))
    assert result['exchange'].status=='eligible'
    assert '照片' not in result['exchange'].reason and '可见观察' not in result['exchange'].reason
    assert result['return_goods'].status=='human_review'
    assert result['exchange'].citations[0].version==1

@pytest.mark.parametrize('defect',['damage','stain'])
def test_verified_defects_require_visible_evidence(defect):
    p=policy(defect,conditions=[reason(defect),dict(field=defect,op='eq',value=True)])
    facts=item(reason=defect,**{defect:fact(True,'image')})
    assert decide_item([p],facts)['exchange'].status=='eligible'
    assert '本次照片' in decide_item([p],facts)['exchange'].reason
    assert decide_item([p],item(reason=defect,**{defect:True}))['exchange'].status=='need_info'
    assert decide_item([p],item(reason=defect,**{defect:fact(False,'image')}))['exchange'].status=='need_info'

def test_complete_ineligibility_and_purchase_version():
    p=policy('time','return_goods',conditions=[dict(field='days_since_delivery',op='between',value=[0,7])])
    result=decide_item([p],item(days_since_delivery=12,purchase_policy_known=True))
    assert result['return_goods'].status=='ineligible' and result['return_goods'].review_available
    assert result['return_goods'].checks[0].result=='not_met'
    assert decide_item([p],item(days_since_delivery=12))['return_goods'].status=='human_review'
    assert decide_item([p],item(days_since_delivery=3))['return_goods'].status=='eligible'
    assert decide_item([p],item(days_since_delivery=None))['return_goods'].status=='need_info'

def test_exception_complete_catalog_and_unknown():
    p=policy(exceptions=[dict(field='worn',op='eq',value=True)])
    assert decide_item([p],item(reason='size_mismatch',worn=True))['exchange'].status=='ineligible'
    assert decide_item([p],item(reason='size_mismatch',worn=None))['exchange'].status=='need_info'
    assert decide_item([p],item(reason='size_mismatch',worn=fact(True,conflict=True)))['exchange'].status=='human_review'
    # An exception in the 7th policy is still evaluated; rank is irrelevant here.
    catalog=[policy(str(i),conditions=[reason('other')]) for i in range(6)]+[p]
    assert decide_item(catalog,item(reason='size_mismatch',worn=True))['exchange'].status=='ineligible'
    assert decide_item(catalog,item(reason='size_mismatch',worn=True),False)['exchange'].status=='human_review'

def test_policies_not_silently_merged_or_unstructured_denied():
    assert decide_item([policy('one'),policy('two')],item(reason='size_mismatch'))['exchange'].status=='human_review'
    unstructured=policy('text');unstructured['policy']=None
    assert decide_item([unstructured],item(reason='other'))['exchange'].status=='human_review'
    assert decide_item([policy()],item(reason='other'))['exchange'].status=='human_review'

def test_product_scope_corrections_and_no_clear_photo_does_not_override_size():
    p=policy(product_id='shirt')
    a=item(reason='size_mismatch',damage=fact(False,'image'))
    assert decide_item([p],a)['exchange'].status=='eligible'
    a.product_id='pants'
    assert decide_item([p],a)['exchange'].status=='human_review'
    a.product_id='shirt';a.facts['reason']=fact('other')
    assert decide_item([p],a)['exchange'].status=='human_review'

def test_true_or_false_logic_with_independent_exception():
    p=policy(combine='any',conditions=[dict(field='tag_intact',op='eq',value=True),dict(field='worn',op='eq',value=False)])
    assert decide_item([p],item(tag_intact=True,worn=True))['exchange'].status=='eligible'
    assert decide_item([p],item(tag_intact=False,worn=True))['exchange'].status=='ineligible'
    assert decide_item([p],item(tag_intact=False,worn=None))['exchange'].status=='need_info'
