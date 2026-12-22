"""Merchant-specific reviewed body ranges; garment dimensions imply no body range."""
from app.contracts import ProductDraft,ItemResult

LABELS={'height_cm':'身高（厘米）','weight_kg':'体重（公斤）','chest_cm':'胸围（厘米，全围）','waist_cm':'腰围（厘米，全围）','hip_cm':'臀围（厘米，全围）','preference':'合身或宽松偏好'}
RANGE_LABELS={'height_cm':'身高','weight_kg':'体重','chest_cm':'胸围','waist_cm':'腰围','hip_cm':'臀围'}


def gap_explanation(facts,rules):
    """Describe reviewed boundaries, never extrapolate a recommended size."""
    def distance(rule):
        gaps=[max(lo-facts[field],0,facts[field]-hi)/(hi-lo or 1)
              for field,(lo,hi) in rule.ranges.items()]
        return (sum(gap>0 for gap in gaps),sum(gaps))
    nearest=[]
    for rule in sorted(rules,key=distance):
        if rule.size not in [r.size for r in nearest]:nearest.append(rule)
        if len(nearest)==2:break
    details=[]
    for index,rule in enumerate(nearest):
        fields=[]
        for field,(lo,hi) in rule.ranges.items():
            value=facts[field];label=RANGE_LABELS.get(field,field)
            unit='公斤' if field=='weight_kg' else '厘米'
            if value<lo:fields.append(f'{label}低于下限{lo:g}差{lo-value:g}{unit}')
            elif value>hi:fields.append(f'{label}超上限{hi:g}差{value-hi:g}{unit}')
            elif index==0:fields.append(label+'符合')
        details.append(rule.size+'：'+'，'.join(fields))
    return '；'.join(details)+'。规则未覆盖，勿直接下单，建议人工核实或试穿。'

def _center_distance(value, lo, hi):
    # Normalize each measurement: 0 at the center, 1 at a boundary.
    return abs(2 * value - lo - hi) / (hi - lo) if hi > lo else 0


def _fit_distance(rule, facts):
    return sum(_center_distance(facts[field], lo, hi)
               for field, (lo, hi) in rule.ranges.items()) / len(rule.ranges)


def recommend(item,product,question_slots=2):
    product=ProductDraft.model_validate({k:v for k,v in product.items() if k not in ('id','version')})
    result=ItemResult(item_id=item.item_id,product_id=item.product_id,subject_id=item.subject_id,status='need_info',body='')
    if not product.active:
        result.body='该商品已下架，历史尺码资料可查看，暂不再推荐该款。';return result
    if not product.size_rules:
        result.body='当前只有尺码表，缺少已审核的人体选码规则，暂不能推荐尺码。';return result
    facts={k:v.value for k,v in item.facts.items() if not v.conflict and v.value is not None}
    preference=facts.get('preference')
    preferences={rule.preference for rule in product.size_rules}
    if preference is None and len(preferences)==1:
        preference=next(iter(preferences))
    if preference is None and all(rule.preference!='any' for rule in product.size_rules):
        result.questions=['请选择合身或宽松偏好，才能按本款规则选码。'] if question_slots else []
        result.body=''.join(result.questions) or '缺少穿着偏好，暂无法按本款规则选码。';return result
    considered=[rule for rule in product.size_rules if rule.preference=='any' or rule.preference==preference]
    if not considered:
        result.body='暂无适用于当前穿着偏好的审核规则，可申请人工建议。';result.status='human_review';return result
    required=set().union(*(r.ranges.keys() for r in considered))
    missing=sorted(k for k in required if k not in facts or type(facts[k]) not in (int,float))
    if missing:
        result.questions=[f'请再提供{LABELS.get(k,k)}，才能按本款规则选码。' for k in missing[:question_slots]]
        result.body=''.join(result.questions) or '缺少必要的人体尺寸，暂无法按本款规则选码。'
        return result
    matched = [rule for rule in considered
               if all(lo <= facts[field] <= hi for field, (lo, hi) in rule.ranges.items())]
    size_order = {row.size: index for index, row in enumerate(product.size_rows)}
    if matched:
        chosen = min(matched, key=lambda rule: (rule.preference != preference,
                     _fit_distance(rule, facts), size_order.get(rule.size, len(size_order))))
        result.status = 'answered'
        result.size_recommendations = [chosen.size]
        ranges = '、'.join(f'{RANGE_LABELS.get(field,field)} {lo:g}–{hi:g}'
                          + ('公斤' if field == 'weight_kg' else '厘米')
                          for field, (lo, hi) in chosen.ranges.items())
        result.body = f'按本款审核规则，建议 {chosen.size} 码（{ranges}）。'
        return result

    # Only the height bound may be relaxed, and only for a reference size.
    references = [rule for rule in considered if 'weight_kg' in rule.ranges
                  and all(lo <= facts[field] <= hi for field, (lo, hi) in rule.ranges.items()
                          if field != 'height_cm')]
    if not references:
        result.status='human_review';result.body=gap_explanation(facts,considered)
        return result

    chosen = min(references, key=lambda rule: (rule.preference != preference,
                 _center_distance(facts['weight_kg'], *rule.ranges['weight_kg']), size_order[rule.size]))
    w_min, w_max = chosen.ranges['weight_kg']
    h_min, h_max = chosen.ranges['height_cm']
    checks = '裤长、腰围和臀围' if product.category in ('pants', '裤装') else '衣长和袖长'
    result.status = 'answered'
    result.size_recommendations = [chosen.size]
    result.body = (f'{chosen.size} 码可作参考（审核体重{w_min:g}–{w_max:g}公斤），'
                   f'身高不在{h_min:g}–{h_max:g}厘米内。'
                   f'请先核对{checks}，不保证合身。')
    return result

def recommend_many(items,products):
    results=[];remaining=2
    for item in items:
        result=recommend(item,products[item.product_id],remaining)
        remaining-=len(result.questions);results.append(result)
    return results
