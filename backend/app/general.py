"""Published store information only; never infer a product or decide eligibility."""
import re
from app.body_measurements import has_body_pair
from app.administration import read_shop
from app.contracts import GeneralResult
from app.publication import active_knowledge,citation_of
from app.retrieval import process_question
from app.capability_boundaries import shipping_question,shipping_answer,boundary_category,boundary_notice,boundary_scene_key,priority_boundary_category
from app.intent import NO_REASON_RETURN,seven_day_policy_question,english_material_question

WHICH='您问的是哪一款？可以告诉我款号，或在左侧选择商品。'
CLARIFY_INTENT='您是想查具体订单，还是了解一般规则？'
SCOPE='以上仅为通用说明，未针对具体商品作尺码或退换判断。'

def service_question(text):
    return bool(re.search('客服|营业|时段|几点|工作时间',text)) and not bool(re.search('退|换|尺码|选码|身高|体重|胸围|洗护|怎么洗|保养|发货|库存',text))

def service_result(db):
    hours=read_shop(db).get('service_hours','').strip()
    return GeneralResult(status='answered',body='店铺配置的客服时段：'+hours if hours else '店铺尚未确认客服时段，可在本会话申请人工，暂不承诺接入时间。')

def process_result(db):
    records=[r for r in active_knowledge(db,None,'faq') if r.get('product_id') is None and re.search('退换.*流程|退货.*流程|换货.*流程',r['title'])][:2]
    body='\n'.join(r['body'] for r in records) if records else '退换流程说明：在本会话说明诉求、款号及已知情况；需要人工核实时点击“申请人工复核”，由人工核实适用政策和后续步骤。运费、寄回地址与处理时间需人工确认，系统尚未办理退换或退款。'
    return GeneralResult(status='answered',body=body,citations=[citation_of(r) for r in records])

def size_guide(db,title):
    return [r for r in active_knowledge(db,None,'faq') if r.get('product_id') is None and r['title']==title][:1]


def size_concept_answer(db,text):
    body_comparison=(re.search('成衣|平铺|尺码表|尺寸表',text) and re.search('人体|身体|自己|我的',text)
        and re.search('区别|相同|一样|等于|是不是|就是|是.{0,16}(?:人体|身体|自己|我的)|怎么区分',text))
    circumference_comparison=(re.search('半围',text) and re.search('全围',text)
        and re.search('区别|一样|怎么区分|差别',text))
    if body_comparison or circumference_comparison:
        title='成衣与人体尺寸区别'
    elif (re.search('尺码表|尺寸表|成衣尺寸',text)
          and re.search('看不懂|看懂|怎么看|怎么读|如何看|如何读|看哪[几个些]|读哪[几个些]|单位是什么',text)):
        title='尺码表怎么看'
    else:
        return None
    records=size_guide(db,title)
    return (records[0]['body'],[citation_of(records[0])]) if records else None


def compose_general(db,question,deadline):
    from app.replies import ReplyBatch
    deadline.remaining()
    text=question.text.strip()
    body_pair=has_body_pair(text)
    shipping=shipping_question(text)
    boundary_kind=boundary_category(text)
    size_question=body_pair or bool(re.search('身高|体重|胸围|腰围|选码|尺码|穿几码|什么码',text))
    material_question=(bool(re.search('面料|成分|材质',text)) and not re.search('面料常识',text)) or english_material_question(text)
    eligibility=bool(re.search(r'(?:能不能|能否|可不可以|可以|还能|还可以|能)(?:退(?:货)?|换(?:货|码)?)(?:吗|么|[？?]|$)',text))
    generic_return_window=bool(re.fullmatch(r'(?:七|[7７])\s*天内能退(?:货)?(?:吗|么)?[？?。]*',text))
    specific=bool(boundary_kind) or size_question or material_question or bool(re.search('这款|这件|(?:这|这个|该)(?:款|件)?(?:商品|衣服|裤子)|我买|我这|几天到|多久到|时效|发货|物流|到账',text))
    policy_question=bool(NO_REASON_RETURN.search(text) or re.search('政策|规则|条件|流程|怎么算|如何计算|怎么申请|怎么退|如何退|怎么换|如何换|七天无理由|洗护|怎么洗|保养|客服|时段',text))
    concept=None
    if not question.attachment_ids and priority_boundary_category(text):
        result=GeneralResult(status='answered',body=boundary_notice(boundary_kind))
    elif not question.attachment_ids and service_question(text):
        result=service_result(db)
    elif not question.attachment_ids and process_question(text):
        result=process_result(db)
    elif not question.attachment_ids and (concept:=size_concept_answer(db,text)):
        result=GeneralResult(status='answered',body=concept[0],citations=concept[1])
    elif not question.attachment_ids and ((eligibility and not generic_return_window) or (specific and not boundary_kind and seven_day_policy_question(text))):
        result=GeneralResult(status='need_info',body=WHICH,questions=[WHICH])
    elif question.attachment_ids or specific or (re.search('退|换|洗过|下水|吊牌|洗标',text) and not policy_question):
        follow='请说明是否已下水洗涤、吊牌是否还在；选定商品后才能依据适用政策核对。'
        if boundary_kind=='shipping':follow=shipping_answer(db,query=text)[0]
        elif boundary_kind=='inventory':follow='请先选择商品，并说明要查的尺码；库存为演示数据，暂无商品时可联系人工核实。'
        elif boundary_kind:follow=boundary_notice(boundary_kind)
        elif re.search('库存|有货|几天到|多久到|时效|发货|物流|到账',text):follow='当前未接入库存、订单或物流，不能承诺时效；选定商品后可联系人工核实。'
        elif body_pair or re.search('身高|体重|胸围|腰围|选码|尺码|穿几码|什么码',text):follow='选定商品后，请补充穿着者身高、体重和胸围，依据该款审核规则选码。'
        elif material_question:follow='选定商品后，可查询该款已发布的面料与成分资料。'
        result=GeneralResult(status='need_info',body=WHICH+'\n'+follow,questions=[WHICH] if material_question and not size_question and not boundary_kind and not question.attachment_ids else [WHICH,follow])
        if body_pair and not question.attachment_ids:
            result.citations=[citation_of(r) for r in size_guide(db,'选码为何需要身体数据')]
    elif re.search('客服|营业|时段|几点|工作时间',text):
        result=service_result(db)
    elif re.search('洗护|怎么洗|如何洗|保养|面料常识',text):
        result=GeneralResult(status='answered',body='洗护常识：先查看衣物洗标，按洗标要求洗涤、晾晒和熨烫，深浅色分开；具体水温和洗涤方式需核对所选商品，不能套用到所有面料。')
    elif re.search('流程|怎么申请|怎么退|如何退|怎么换|如何换',text):
        result=process_result(db)
    elif generic_return_window or re.search('七天|无理由|政策|规则|条件|吊牌|洗标|下水|洗过',text):
        # A complete published store clause is quoted, never evaluated against
        # unbound buyer facts. Product-specific and inner-wear exceptions stay out.
        records=[r for r in active_knowledge(db,None,'policy') if r.get('product_id') is None and re.search('七天|无理由',r['title']) and not re.search('例外|内搭',r['title'])][:2]
        if records:
            result=GeneralResult(status='answered',body='店铺已发布政策原文：\n'+'\n'.join('《'+r['title']+'》v'+str(r['version'])+'：'+r['body'] for r in records)+'\n'+SCOPE,citations=[citation_of(r) for r in records])
        else:result=GeneralResult(status='need_info',body='当前暂无有效的全店退换政策资料，不能编造七天起算或条件。可申请人工核实。')
    else:
        result=GeneralResult(status='need_info',body='我可以说明店铺政策、洗护常识、客服时段和退换流程。\n'+CLARIFY_INTENT,questions=[CLARIFY_INTENT])
    trace={'route':'size_concept' if concept else 'general_only','scripts':[]}
    if boundary_kind and not result.citations and not question.attachment_ids:
        trace.update(route='boundary',boundary_category=boundary_kind,scene_key=boundary_scene_key(boundary_kind),
            capability_boundary=True,retrieval={'mode':'no_match','capability_boundary':True})
        if not trace['scene_key']:trace['scene_note']='无对应键，建议由边界话术承接'
        else:trace['script_note']='未选择商品，保留场景归属，不填造商品变量'
    elif size_question and result.status=='need_info' and not question.attachment_ids:
        trace.update(route='sizing',script_scene='sizing',scene_key='SC-SIZE-02',script_note='先确认商品，不重复渲染身体信息追问模板')
    return ReplyBatch(general=result,traces={'general':trace})
