"""Deterministic four-valued policy evaluation; retrieval rank never decides rights."""
import re
from app.contracts import ConditionCheck,Decision,Fact,PolicyRule,Truth,Verdict
from app.intent import SEVEN_DAY_NO_REASON
from app.publication import citation_of

LABELS={'reason':'咨询原因','damage':'可辨识破损','stain':'可辨识污渍','days_since_delivery':'收货后天数','tag_intact':'吊牌状态','worn':'穿着状态','purchase_policy_known':'购买时适用政策','wash_label_removed':'洗标已拆','washed':'已经下水洗涤','original_condition':'保持原样','has_clear_photo':'可辨照片','category':'商品品类','is_inner_wear':'内搭类别','tried_on':'已经试穿','packaging_intact':'包装完整','seam_open':'可见开线'}
AFTER_SALES_QUESTIONS={
    'reason':'请说明售后原因，例如尺码不合、破损或污渍',
    'wash_label_removed':'请确认洗标是否还在（未拆）','washed':'请确认是否已经下水洗涤',
    'tag_intact':'请确认吊牌是否完整','original_condition':'请确认是否保持原样、不影响二次销售',
    'days_since_delivery':'请确认签收至今多少天','damage':'请补拍能看清破损位置的清晰照片（清晰近照）',
    'stain':'请补拍能看清污渍的清晰照片（清晰近照）','seam_open':'请补充问题位置清晰近照和整体照，需能看清开线位置',
    'has_clear_photo':'请补拍能看清问题位置的清晰照片'}

def after_sales_question(field):return AFTER_SALES_QUESTIONS.get(field,'请补充'+LABELS.get(field,field))+'。'

# Compatibility metadata for the four reviewed store clauses. Keep persisted
# versions, source text and sealed fixtures immutable; never infer image facts.
NECESSARY_FIELDS=('days_since_delivery','tag_intact','wash_label_removed','washed','original_condition')
STORE_ALLOW_POLICIES={'退货：七天无理由':'return_goods','换货：尺码不合':'exchange',
    '换货：可见破损':'exchange','换货：可见污渍':'exchange'}


def policy_rule(record):
    rule=PolicyRule.model_validate(record['policy'])
    if (STORE_ALLOW_POLICIES.get(record.get('title','').replace(':','：'))==rule.action and
            rule.effect=='allow' and rule.combine=='all' and not rule.deny_on and
            not rule.review_on and rule.scope=='general'):
        fields={c.field for c in rule.conditions}
        if set(NECESSARY_FIELDS)<=fields:
            rule=rule.model_copy(update={'deny_on':list(NECESSARY_FIELDS)})
    return rule


def denial_reason(checks,*,exclusion=False,inner=False):
    if exclusion:
        decisive=[LABELS[c.field] for c in checks if c.result==Truth.MET]
        text='已命中排除条件：'+'；'.join(dict.fromkeys(decisive))+'。'
        if any(c.field=='washed' and c.result==Truth.MET for c in checks):
            text+='已下水不满足未洗涤要求；吊牌完整也不能覆盖洗涤排除。'
        if inner:
            text+='内搭属贴身衣物，非质量问题不支持七天无理由；换货仅支持符合条件的换码。质量问题请提供清晰近照与整体照。'
    else:
        met=[c.explanation for c in checks if c.result==Truth.MET]
        unmet=[c.explanation for c in checks if c.result==Truth.NOT_MET]
        text='不满足条件：'+'；'.join(unmet)+'。'
        if met:text+='已满足条件：'+'；'.join(met)+'。'
    return text+'其他未确认条件未视为满足。可申请人工复核。'

def check(condition,facts):
    fact=facts.get(condition.field)
    field=condition.field;label=LABELS[field]
    if fact and fact.conflict:return ConditionCheck(field=field,result=Truth.CONFLICT,explanation=label+'信息相互冲突')
    if not fact or fact.value is None:return ConditionCheck(field=field,result=Truth.UNKNOWN,explanation='尚未确认'+label)
    value=fact.value
    if field in ('damage','stain','seam_open','has_clear_photo'):
        # A user's allegation or a photo without a clear defect is not a verified absence.
        if fact.source!='image' or value is not True:return ConditionCheck(field=field,result=Truth.UNKNOWN,explanation=label+'需要清晰图片观察')
    if condition.op in ('between','lte','gte'):
        if type(value) not in (int,float):return ConditionCheck(field=field,result=Truth.UNKNOWN,explanation=label+'需明确数值')
        matched=(condition.value[0]<=value<=condition.value[1]) if condition.op=='between' else value<=condition.value if condition.op=='lte' else value>=condition.value
    elif condition.op=='in':matched=value in condition.value
    else:
        if type(value) is not type(condition.value) and not (type(value) in (int,float) and type(condition.value) in (int,float)):
            return ConditionCheck(field=field,result=Truth.UNKNOWN,explanation=label+'类型尚未明确')
        matched=value!=condition.value if condition.op=='ne' else value==condition.value
    def show(v):
        if v is True:return '是'
        if v is False:return '否'
        if isinstance(v,(int,float)):return f'{v:g}'
        return {'size_mismatch':'尺码不合','damage':'破损','stain':'污渍','other':'其他原因'}.get(v,str(v))
    actual=show(value)
    if condition.op=='between':expected=f'{show(condition.value[0])}–{show(condition.value[1])} 天'
    elif condition.op=='in':expected='、'.join(show(v) for v in condition.value)
    elif field=='wash_label_removed':expected='已拆洗标' if condition.value else '未拆洗标'
    elif field=='washed':expected='已下水洗涤' if condition.value else '未下水洗涤'
    elif condition.op=='ne':expected='不能为'+show(condition.value)
    else:expected=show(condition.value)
    source='（根据你提供的签收时间）' if field=='days_since_delivery' else ''
    if field=='days_since_delivery':
        label=f'收货后天数'
        if condition.op in ('between','lte'):
            limit=condition.value[1] if condition.op=='between' else condition.value
            if value>limit:
                return ConditionCheck(field=field,result=Truth.NOT_MET,
                    explanation=f'收货后天数：{value:g} 天（已超过政策允许的 {limit:g} 个自然日）')
    elif field=='tag_intact' and value is True:label='吊牌完整（吊牌状态）'
    requirement=('政策要求：'+expected) if condition.op not in ('lte','gte') else ('政策要求：'+('不超过' if condition.op=='lte' else '不少于')+expected)
    return ConditionCheck(field=field,result=Truth.MET if matched else Truth.NOT_MET,
        explanation=f'{label}：{actual}{source}（{requirement}）')


def applicable(rule,facts):
    if rule.combine!='all':return True
    # An exclusion whose necessary trigger is false is not an applicable denial.
    if rule.effect=='deny' and any(check(c,facts).result==Truth.NOT_MET for c in rule.conditions):return False
    reason=facts.get('reason')
    if (rule.effect=='deny' and rule.scope=='inner' and reason
            and reason.value in ('damage','stain') and not reason.conflict):
        return False
    if rule.effect=='allow' and reason and reason.value is not None and not reason.conflict:
        # Defect conditions select their own quality policy; the customer's
        # allegation selects a branch but never substitutes for image evidence.
        for condition in rule.conditions:
            if condition.field in ('damage','stain') and condition.value is True:
                if reason.value!=condition.field and check(condition,facts).result!=Truth.MET:return False
    selectors=[condition for condition in rule.conditions if condition.field in ('reason','category','is_inner_wear') and condition.op in ('eq','ne','in')]
    return not any(check(selector,facts).result==Truth.NOT_MET for selector in selectors)

def evaluate_policy(record,facts):
    rule=policy_rule(record)
    citation=citation_of(record)
    if rule.requires_manual or not rule.reviewed or not rule.auto_decision:
        return Decision(status=Verdict.REVIEW,reason='该政策尚未审核为可自动判定规则。',citations=[citation])
    reason=facts.get('reason')
    # These no-reason return rules use reason to route explicit quality claims,
    # not to require a reason from buyers. Keep conflicts and all other checks.
    optional_reason=(rule.action=='return_goods' and rule.scope=='general' and
                     rule.effect=='allow' and rule.combine=='all' and
                     citation.title.replace(':','：') in ('退货：七天无理由','七天无理由退货') and
                     (reason is None or (reason.value is None and not reason.conflict)))
    base=[check(c,facts) for c in rule.conditions if not (optional_reason and c.field=='reason')]
    exceptions=[check(c,facts) for c in rule.exceptions]
    checks=base+exceptions
    if any(c.result==Truth.CONFLICT for c in checks):
        return Decision(status=Verdict.REVIEW,reason='事实存在冲突，需要核实。',checks=checks,citations=[citation])
    proven=[c for c in base if c.field in rule.deny_on and c.result==Truth.NOT_MET]
    if proven:
        version_fact=facts.get('purchase_policy_known')
        other_unknown=any(c.result==Truth.UNKNOWN and c.field not in ('days_since_delivery','reason')
                          for c in base)
        if all(c.field=='days_since_delivery' for c in proven):
            if version_fact and (version_fact.value is not True or version_fact.conflict):
                return Decision(status=Verdict.REVIEW,reason='根据你提供的签收时间已超当前时限，但购买时政策版本需人工核实。',checks=checks,citations=[citation])
            reason_fact=facts.get('reason')
            if not version_fact and other_unknown and reason_fact and reason_fact.value is not None:
                return Decision(status=Verdict.REVIEW,reason='已超当前时限，其余必要条件尚未确认，需要人工核实。',checks=checks,citations=[citation])
        fields=list(dict.fromkeys(c.field for c in proven))
        return Decision(status=Verdict.INELIGIBLE,reason=denial_reason(checks),checks=checks,citations=[citation],decisive_fields=fields)
    if any(c.field in rule.review_on and c.result==Truth.NOT_MET for c in base):
        return Decision(status=Verdict.REVIEW,reason='原样或二次销售状态需要人工核实。',checks=checks,citations=[citation])
    if any(c.result==Truth.UNKNOWN for c in checks):
        missing_image=next((c for c in checks if c.field in ('damage','stain') and c.result==Truth.UNKNOWN),None)
        reason=('请补拍能看清'+('破损位置' if missing_image.field=='damage' else '污渍')+'的清晰照片。'
                if missing_image else '请补充政策核对所需信息，未知不会当作不符合。')
        return Decision(status=Verdict.NEED_INFO,reason=reason,checks=checks,citations=[citation])
    qualifies=(all(c.result==Truth.MET for c in base) if rule.combine=='all' else any(c.result==Truth.MET for c in base))
    excluded=any(c.result==Truth.MET for c in exceptions)
    if qualifies and not excluded:
        if rule.effect=='deny':
            fields=list(dict.fromkeys(c.field for c in base if c.result==Truth.MET))
            return Decision(status=Verdict.INELIGIBLE,reason=denial_reason(checks,exclusion=True,inner=rule.scope=='inner'),checks=checks,citations=[citation],decisive_fields=fields,decisive_basis='exclusion')
        used_images=any(facts.get(c.field) and facts[c.field].source=='image' for c in checks)
        evidence='你提供的信息、本次照片的可见观察及当前有效政策' if used_images else '你提供的信息和当前有效政策'
        timing='（签收时间根据你提供的信息）' if any(c.field=='days_since_delivery' for c in checks) else ''
        return Decision(status=Verdict.ELIGIBLE,reason='根据'+evidence+timing+'，符合该项条件；尚未办理实际申请。',checks=checks,citations=[citation])
    version_fact=facts.get('purchase_policy_known')
    if any(c.field=='days_since_delivery' for c in checks) and (not version_fact or version_fact.value is not True or version_fact.conflict):
        return Decision(status=Verdict.REVIEW,reason='当前政策的时限可能不等于购买时承诺，需要核实适用版本。',checks=checks,citations=[citation])
    if rule.effect=='deny':
        return Decision(status=Verdict.REVIEW,reason='排除条件未成立，不能据此否定资格。',checks=checks,citations=[citation])
    fields=list(dict.fromkeys(c.field for c in base if c.result==Truth.NOT_MET))
    if excluded:
        fields=list(dict.fromkeys(c.field for c in exceptions if c.result==Truth.MET))
    return Decision(status=Verdict.INELIGIBLE,reason=denial_reason(checks,exclusion=excluded),checks=checks,citations=[citation],decisive_fields=fields,decisive_basis='exclusion' if excluded else 'necessary_condition')

def confirmed_exclusion(records,facts,action,scope,field=None):
    for record in sorted(records,key=lambda r:(r.get('policy') or {}).get('priority',0),reverse=True):
        if not record.get('policy'):continue
        rule=policy_rule(record)
        if rule.action!=action or rule.scope!=scope or rule.effect!='deny' or not applicable(rule,facts):continue
        decision=evaluate_policy(record,facts)
        if (decision.status==Verdict.INELIGIBLE and decision.decisive_basis=='exclusion'
                and (field is None or field in decision.decisive_fields)):
            return decision
    return None


def decide_action(records,facts,action,catalog_complete=True):
    if not catalog_complete:return Decision(status=Verdict.REVIEW,reason='尚不能确认政策及关联例外已完整覆盖，需要核实。')
    candidates=[];unstructured=[]
    inner=facts.get('is_inner_wear')
    inner=bool(inner and inner.source=='admin' and inner.value is True and not inner.conflict)
    # Inner exchange uses store-wide exchange rules only if the catalogue has
    # no inner exchange policy. Inner returns never fall back to a general allow.
    scope='inner' if inner else 'general'
    if inner and action=='exchange' and not any(
            (r.get('policy') or {}).get('scope')=='inner' and
            r['policy'].get('action')=='exchange' for r in records):
        scope='general'
    reason=facts.get('reason')
    quality=bool(reason and reason.value in ('damage','stain') and not reason.conflict)
    all_records=records
    scoped=[r for r in records if r.get('policy') and r['policy'].get('scope','general')==scope]
    records=scoped+[r for r in records if not r.get('policy')]
    for record in records:
        raw=record.get('policy')
        if not raw:
            unstructured.append(record);continue
        rule=policy_rule(record)
        if rule.action==action and applicable(rule,facts):candidates.append(record)
    if unstructured:
        return Decision(status=Verdict.REVIEW,reason='存在尚未结构化审核的政策，不能确认完整适用条件。',citations=[citation_of(r) for r in unstructured])
    washed=facts.get('washed')
    if inner and action=='return_goods' and washed and washed.value is True and not washed.conflict:
        # An independently proven shop-wide exclusion is not a general allow fallback.
        exclusion=(confirmed_exclusion(candidates,facts,action,'inner')
                   or confirmed_exclusion(all_records,facts,action,'general','washed'))
        if exclusion:return exclusion
    if not candidates:
        action_records=[r for r in records if r.get('policy') and r['policy'].get('action')==action]
        if action=='return_goods' and quality:
            main=next((r for r in action_records if r.get('title','').replace(':','：')=='退货：七天无理由'),None)
            if main and not inner:
                checks=[check(c,facts) for c in policy_rule(main).conditions if c.field!='reason']
                return Decision(status=Verdict.NEED_INFO if any(c.result==Truth.UNKNOWN for c in checks) else Verdict.REVIEW,
                    reason='退货可先按七天无理由的时限、吊牌、洗标、下水及原样条件核对；质量问题的适用范围还需人工确认。',
                    checks=checks,citations=[citation_of(main)])
        if action_records:
            return Decision(status=Verdict.REVIEW,reason='现有政策未覆盖已确认的原因，需人工核实适用条款。',
                citations=[citation_of(r) for r in action_records[:2]])
        return Decision(status=Verdict.REVIEW,reason='目录中没有该类政策，需人工核实。')
    if inner and action=='return_goods' and (not reason or reason.value is None):
        exception=next((r for r in candidates if '内搭例外' in r.get('title','')),None)
        if exception:
            return Decision(status=Verdict.NEED_INFO,
                reason='若您咨询的是非质量问题，内搭不支持七天无理由；若确有破损或污渍，需核实具体情况和适用政策。',
                checks=[ConditionCheck(field='reason',result=Truth.UNKNOWN,explanation='尚未确认售后原因')],
                citations=[citation_of(exception)])
    highest=max(r['policy'].get('priority',0) for r in candidates)
    lower_candidates=[r for r in candidates if r['policy'].get('priority',0)<highest]
    candidates=[r for r in candidates if r['policy'].get('priority',0)==highest]
    evaluated=[evaluate_policy(r,facts) for r in candidates]
    denials=[d for r,d in zip(candidates,evaluated) if r['policy'].get('effect','allow')=='deny']
    for decision in denials:
        if decision.status==Verdict.INELIGIBLE:return decision
    # An unproven exclusion blocks approval, but cannot stand in for the
    # applicable allow policy or become the buyer's main citation.
    if denials:
        allows=lower_candidates+[r for r in candidates if r['policy'].get('effect','allow')!='deny']
        lower=decide_action(allows,facts,action,catalog_complete) if allows else None
        if lower and lower.status in (Verdict.INELIGIBLE,Verdict.NEED_INFO,Verdict.REVIEW):return lower
        pending=list({(c.field,c.result):c for d in denials for c in d.checks
                      if c.result in (Truth.UNKNOWN,Truth.CONFLICT)}.values())
        conflict=any(c.result==Truth.CONFLICT for c in pending)
        missing=list(dict.fromkeys(c.field for c in pending if c.result==Truth.UNKNOWN))
        detail='；'.join(after_sales_question(field).rstrip('。') for field in missing)
        return Decision(status=Verdict.REVIEW if conflict else Verdict.NEED_INFO,
            reason='排除条件存在冲突，需要核实。' if conflict else detail+'，确认后再核对资格。',
            checks=(lower.checks if lower else [])+pending,
            citations=lower.citations if lower else [citation_of(r) for r in candidates])
    if len(candidates)>1:
        # A known exclusion shared by every still-applicable branch is decisive
        # even while the unprovided reason stays unknown.
        if (not denials and all(d.status==Verdict.INELIGIBLE for d in evaluated) and
                len({d.decisive_basis for d in evaluated})==1):
            shared=set.intersection(*(set(d.decisive_fields) for d in evaluated))
            if shared:
                # Duplicate necessary clauses need one source each, not every
                # alternative's full policy. Different decisive clauses retain
                # their own citations, so the common exclusion stays auditable.
                sources={}
                for record in candidates:
                    rule=policy_rule(record)
                    conditions=rule.exceptions if evaluated[0].decisive_basis=='exclusion' else rule.conditions
                    signature=tuple(sorted((c.field,c.op,str(c.value)) for c in conditions if c.field in shared))
                    sources.setdefault(signature,citation_of(record))
                result=evaluated[0].model_copy(deep=True)
                result.citations=list(sources.values());result.decisive_fields=sorted(shared)
                return result
        reason=facts.get('reason')
        if not reason or reason.value is None:
            return Decision(status=Verdict.REVIEW if reason and reason.conflict else Verdict.NEED_INFO,reason='请明确售后原因：尺码、破损、污渍或其他；暂不猜测。',checks=[ConditionCheck(field='reason',result=Truth.CONFLICT if reason and reason.conflict else Truth.UNKNOWN,explanation='尚未确认咨询原因')],citations=[citation_of(r) for r in candidates])
        return Decision(status=Verdict.REVIEW,reason='存在多条适用政策，但尚未明确组合关系或优先级，需要核实。',citations=[citation_of(r) for r in candidates])
    return evaluated[0]

def seven_day_policy_answer(records,product):
    """Describe offer coverage, not eligibility of the buyer's purchase."""
    inner=product.get('policy_exception')=='inner'
    # Evaluate the non-quality scenario with only product attributes. No facts
    # about the buyer, receipt, labels, washing or condition are asserted.
    facts={field:Fact(value=value,source='admin',source_id=product['id'],context_version=1)
           for field,value in {'reason':'other','is_inner_wear':inner,'category':product['category']}.items()}
    decision=decide_action(records,facts,'return_goods')
    if len(decision.citations)==1:
        citation=decision.citations[0]
        record=next(r for r in records if r['id']==citation.knowledge_id and r['version']==citation.version)
        if not record.get('policy'):return '暂无法确认这款是否支持七天无理由退货，可申请人工核实。',[]
        rule=policy_rule(record)
        if (decision.status==Verdict.INELIGIBLE and rule.scope=='inner'
                and rule.effect=='deny' and 'is_inner_wear' in decision.decisive_fields):
            return '这款内搭非质量问题不支持七天无理由退货。',[citation]
        if (decision.status in (Verdict.NEED_INFO,Verdict.ELIGIBLE) and rule.effect=='allow'
                and rule.combine=='all' and re.search(SEVEN_DAY_NO_REASON,citation.title)
                and any(c.field=='days_since_delivery' and (c.op=='lte' and c.value==7
                    or c.op=='between' and c.value==(0,7)) for c in rule.conditions)):
            clause=record['body'].strip().removesuffix('。')
            for ending in ('，可申请七天无理由退货',',可申请七天无理由退货'):
                if clause.endswith(ending):
                    return '支持七天无理由退货，需'+clause.removesuffix(ending)+'。',[citation]
            return '支持七天无理由退货。'+clause+'。',[citation]
    return '暂无法确认这款是否支持七天无理由退货，可申请人工核实。',[]


def decide_item(records,item,catalog_complete=True):
    # Callers pass the complete applicable catalogue, never only the top-five RAG groups.
    scoped=[r for r in records if not r.get('product_id') or r['product_id']==item.product_id]
    return {'exchange':decide_action(scoped,item.facts,'exchange',catalog_complete),'return_goods':decide_action(scoped,item.facts,'return_goods',catalog_complete)}
