"""Grounded reply composition. Observations, rules, wording and traces stay separate."""
import re
from sqlalchemy import select
import string
import sqlite3
from dataclasses import dataclass, field
from sqlalchemy.exc import SQLAlchemyError
from starlette.exceptions import HTTPException
from app.adapters import ModelError,budget_error_message
from app.contracts import ItemResult,Fact,GeneralResult,Decision,ConditionCheck
from app.context import ITEM_CLARIFICATION,extract_explicit,item_products,named_clauses,named_items,product_reference,pending_after_sales_fields,is_followup_answer,followup_updates,preceding_after_sales_actions
from app.explicit_facts import explicit_updates,WASH_POLICY_QUESTION
from app.products import SIZE_FIELDS,read_product,size_citation,size_fields,size_measurement
from app.publication import active_knowledge,citation_of
from app.sizing import recommend
from app.after_sales import applicable,confirmed_exclusion,decide_item,policy_rule,LABELS,AFTER_SALES_QUESTIONS,after_sales_question,seven_day_policy_answer
from app.vision import observe_item, validate_question_images
from app.knowledge import FORBIDDEN_PROMISES
from app.script_scenes import SCENES,BANNED
from app import storage as store
from app.intent import BUSINESS_INTENTS, NO_REASON_RETURN, classify, order_number, size_question, size_range_question, asked_size, prepurchase_size_question, prewash_shrink_question, seven_day_policy_question, size_recommendation_question, english_material_question
from app.body_measurements import has_body_pair
from app.retrieval import normalized, process_question
from app.injection import is_injection
from app.general import service_question,size_concept_answer
from app.capability_boundaries import shipping_question,shipping_answer,boundary_category,boundary_notice,boundary_scene_key,priority_boundary_category
from app.retrieval_topics import MACHINE_WASH,supports_direct_answer

STYLE='穿搭建议（通用建议）：可用一件基础色上衣搭配直筒下装，通勤时增加简洁外套；休闲时搭配运动鞋。具体颜色、面料和版型请以商品资料为准。'

MEASUREMENT_LABELS='内长|'+'|'.join(label for label,_ in SIZE_FIELDS)
MEASUREMENT_SIZE=re.compile(
    rf'(?<![A-Za-z0-9_.-])(?:[0-9]{{1,3}}(?=\s*(?:码|{MEASUREMENT_LABELS}))'
    r'|XXXL|XXL|XL|XS|S|M|L)(?![A-Za-z0-9_.-])',re.I)
DIRECT_SIZE_ROUTES=frozenset({'size_measurement','size_concept'})


def size_measurement_query(text):
    for clause in re.split(r'[，,。；;！？!?\n]',text):
        fields={('内缝长' if label=='内长' else label) for label in re.findall(MEASUREMENT_LABELS,clause)}
        sizes={m.group().upper() for m in MEASUREMENT_SIZE.finditer(clause)}
        if len(fields)==len(sizes)==1 and re.search(
                rf'多少|几\s*(?:厘米|公分|cm)|多长|多宽|数值|(?:{MEASUREMENT_LABELS})\s*(?:呢|呀)?\s*$',clause,re.I):
            return sizes.pop(),fields.pop()
    return None


def size_measurement_answer(db,product,measurement):
    size,label=measurement
    citation=size_citation(db,product['id'],product['version'])
    row=next((r for r in product['size_rows'] if r['size'].upper()==size),None)
    keys=dict(size_fields(product['category'])).get(label,())
    value=size_measurement(row,keys) if row is not None else None
    if value is None:
        return 'need_info',f'该款尺码表未提供 {size} 码的{label}数据，无法确认。',[citation]
    scope='这是成衣尺寸，不是人体尺寸。' if product['measurement_type']=='garment' else '这是人体尺寸，不是成衣尺寸。'
    if label in ('胸围','腰围','臀围') and product['circumference'] in ('half','full'):
        scope+='围度口径：'+('半围。' if product['circumference']=='half' else '全围。')
    name=product['name']
    return 'answered',f'{name} {size} 码{label}为 {value:g} 厘米。{scope}',[citation]


def size_range_answer(db,product,query):
    sizes=[row['size'] for row in product['size_rows']]
    if not sizes:return '该款暂无已审核的在售尺码表，请联系人工核实。',[]
    label=asked_size(query)
    body=product['name']+'在售码段为'+'、'.join(sizes)+'。'
    if label:body+=('有' if label in sizes else '没有')+label+'码。'
    return body,[size_citation(db,product['id'],product['version'])]

def stock_answer(db,product,query):
    from app.orders import inventory
    sizes=[row['size'] for row in product['size_rows']]
    label=asked_size(query)
    if label and label not in sizes:
        body=product['name']+'没有'+label+'码；在售码段为'+'、'.join(sizes)+'。'
        return body,[size_citation(db,product['id'],product['version'])]
    stock=inventory(db,product['id'])['inventory']
    by_size={row['size']:row['availability'] for row in stock if row['demo']==1}
    if not by_size:return '以下为演示数据。该款暂无可核对的库存数据，请联系人工确认。',[]
    if label:
        if label not in by_size:return '以下为演示数据。'+label+'码库存暂无法核实，请联系人工确认。',[]
        availability=by_size[label]
        body=label+'码当前'+('无货，为预售，7天内发货。' if availability=='暂时缺货' else '有货，下单后24小时内发货。')
    else:
        body='；'.join(size+'码'+('当前无货，为预售，7天内发货' if by_size[size]=='暂时缺货' else '有货，下单后24小时内发货') for size in sizes if size in by_size)+'。'
    return '以下为演示数据。'+product['name']+'按尺码查询库存：'+body,[size_citation(db,product['id'],product['version'])]

SILHOUETTE_REQUEST=re.compile(r'版型|oversize|宽松|修身|落肩',re.I)

def silhouette_answer(db,product,query):
    if not SILHOUETTE_REQUEST.search(query):return None
    if size_recommendation_question(query) or has_body_pair(query) or re.search(r'身高|体重|\d\s*(?:kg|公斤|千克|斤)',query,re.I):return None
    title=product['name']+'是什么版型'
    record=next((r for r in active_knowledge(db,product['id'],'faq')
                 if r.get('product_id')==product['id'] and r['title']==title),None)
    if not record:return None
    body=record['body']
    if re.search('oversize',query,re.I) and not re.search('oversize',body,re.I):
        body+='已发布资料未明确标注 oversize，不能直接等同。'
    return body,[citation_of(record)]
CARE_METHOD=r'洗护|怎么洗|如何洗|洗涤|保养|护理|机洗|手洗|干洗|水洗|清洁|烘干|晾干|晾晒'
CARE=re.compile(CARE_METHOD+r'|缩水|缩率|掉色|变形')
STYLE_REQUEST=re.compile(r'(?:怎么|怎样|如何|帮我|推荐|说说|想问).{0,8}(?:穿搭|搭配)|(?:穿搭(?:建议)?|搭配(?:建议)?)(?:[？?。；，,]|$)')
MATERIAL_REQUEST=re.compile(r'(?:什么(?:样的)?|啥)(?:面料|成分|材质)|(?:面料|成分|材质)(?:是什么|有哪些|怎么样|如何|呢|[？?]|$)')
COLLECTIVE_REQUEST=re.compile(r'两(?:个|件|款)|分别|各自|(?:都|各)(?:是|用|什么|啥|的)')
CARE_REQUEST=re.compile(r'(?:怎么|怎样|如何)(?:洗|保养|护理|晾|烘)|(?:能不能|可不可以|能否|能|可以|是否).{0,3}(?:机洗|手洗|干洗|水洗|烘干)|洗护(?:方法|说明|建议|呢|[？?]|$)|(?:机洗|手洗|干洗|水洗|烘干|晾晒)(?:吗|么|可以吗|行吗)|(?:会不会|是否|会).{0,3}(?:缩水|掉色|变形)')
SHRINK_TOPIC=re.compile(r'缩水|缩率|下水会缩|洗(?:后|完).{0,5}(?:变小|小一圈)')
PREGNANCY_TOPIC=re.compile(r'孕妇|怀孕|孕期')
POLICY_CONSULTATION=re.compile(r'政策|规则|条件|流程|怎么弄|要几天|需要.{0,4}照片吗|能不能退|能不能换|能退|能换|还能退|还能换|可以退|可以换|换码吗|七天无理由')
POLICY_DOC=re.compile(r'政策|规则|条件|流程')
MATERIAL_FAMILIES=(('羊毛','羊毛'),('莫代尔','再生纤维素'),('精梳棉|棉','棉'),('聚酯|粘纤|氨纶|锦纶','化学纤维'))
CATEGORIES=re.compile('牛仔裤|打底衫|衬衫|短袖|T恤|上衣|外套|大衣|风衣|夹克|裤子|下装',re.I)

def composition(product):
    attributes=product.get('attributes') or {}
    return next((attributes[key].strip() for key in ('面料','成分','面料成分','材质','composition','material')
                 if isinstance(attributes.get(key),str) and attributes[key].strip()),'')


MIXED_MATERIAL_REQUEST=re.compile(
    r'(?:什么(?:样的)?|啥)(?:面料|成分|材质)|(?:面料|成分|材质)(?:是什么|有哪些|怎么样|如何|呢)'
    r'|(?:问|说|了解|看|查|介绍)(?:一下|下)?(?:这(?:件|款|条)的?)?(?:面料|成分|材质)+$'
    r'|^(?:这(?:件|款|条)的?)?(?:面料|成分|材质)+$')


def independent_material_question(text):
    for part in re.split(r'[，,。！？?!；;\n]+|(?=(?:顺便|另外|然后|再)(?:帮我|替我|给我|把|请|取消))',text):
        clause=part.strip()
        if (priority_boundary_category(clause)
                or re.search(r'不用|不要|不想|不需要|不必|无需|别(?:再|说|问|介绍|提)',clause)):
            continue
        if MIXED_MATERIAL_REQUEST.search(clause) or english_material_question(clause):return True
    return False


def named_material_record(db,product):
    if not product['active']:return None
    return next((r for r in active_knowledge(db,product['id'])
                 if r.get('product_id')==product['id'] and r['kind'] in ('faq','material')
                 and r['title']==product['name']+'是什么面料'),None)


def excluded_material_answer(db,product,query):
    asked=next((word for word in ('真丝','羊毛','涤纶','聚酯纤维') if word in query),None)
    if not asked or not re.search(r'吗|是不是|含不含|是否|有没有',query):return None
    material=composition(product)
    equivalents={'涤纶':'聚酯纤维','聚酯纤维':'涤纶'}
    if not material or asked in material or equivalents.get(asked,'\0') in material:return None
    records=[r for r in active_knowledge(db,product['id'])
             if r.get('product_id')==product['id'] and r.get('kind')=='material' and material in r['body']]
    if not records:return None
    return '不是'+asked+'，这款的已发布成分是'+material+'。',citation_of(records[0])


def measurement_answer(db,product,query):
    if not re.search(r'怎么量|怎样量|如何量|量哪|量哪里|怎么测|怎样测|测哪里',query):return None
    title=('腰围臀围测量方法' if re.search('腰围|臀围',query) else
           '胸围测量方法' if '胸围' in query else
           '身高体重怎么量' if re.search('身高|体重',query) else None)
    if not title:return None
    record=next((r for r in active_knowledge(db,product['id'],'faq')
                 if r.get('title')==title and r.get('product_id') is None),None)
    return (record['body'],citation_of(record)) if record else None

def material_family(text):
    # A fibre name in a question/record is classified by the same finite table.
    return next((family for pattern,family in MATERIAL_FAMILIES if re.search(pattern,text)),None)

def product_care_family(product):
    material=composition(product)
    if not material_family(material):return None
    if re.search('牛仔',product.get('name','')) and re.search('裤|下装',product.get('category','')+product.get('name','')):return '牛仔下装'
    return material_family(material)

def care_record_family(record):
    label=record.get('title','')+' '+(record.get('question') or '')
    if '牛仔' in label:return '牛仔下装'
    return material_family(label) or material_family(record.get('body',''))

def reviewed_wear_or_shrink_faq(db,product,text):
    """Only a reviewed wording for this SKU can precede a broad boundary."""
    topic=SHRINK_TOPIC if SHRINK_TOPIC.search(text) or prewash_shrink_question(text) else PREGNANCY_TOPIC
    if not product['active'] or not (topic.search(text) or prewash_shrink_question(text)) or is_injection(text):
        return None
    key=normalized(text)
    matches=[]
    for record in active_knowledge(db,product['id'],'faq'):
        question=record.get('question') or ''
        if (record.get('product_id')==product['id'] and topic.search(record['title']+' '+question)
                and key in {normalized(q) for q in (question,*record.get('synonyms',[]))}):
            matches.append(record)
    return matches[0] if len(matches)==1 else None


def is_care_record(record):
    label=record['title']+' '+(record.get('question') or '')
    # An outcome FAQ cannot replace the actual laundering instructions.
    return CARE.search(label) and (not SHRINK_TOPIC.search(label) or re.search(CARE_METHOD,label))


def compatible_general_care(record,family):
    # Unknown composition must not acquire a fibre-specific rule from a FAQ.
    return care_record_family(record)==family and (
        family is not None or not re.search('棉|羊毛|莫代尔|聚酯|粘纤|氨纶|锦纶|牛仔',record['body']))


def select_care_records(db,product):
    """Only an active, bound product's own FAQ or one compatible general FAQ."""
    records=[r for r in active_knowledge(db,product['id'],'faq')
             if is_care_record(r)]
    own=[r for r in records if r.get('product_id')==product['id']]
    family=product_care_family(product)
    general=[r for r in records if r.get('product_id') is None and compatible_general_care(r,family)]
    chosen=own or general
    chosen=sorted(chosen,key=lambda r:(str(r['effective_at']),r['version'],r['id']),reverse=True)[:1]
    return chosen,{'family':family or '未识别','source':'product_faq' if own else 'general_faq' if chosen else 'none'}

def product_question_mismatch(query,product):
    """Compare literal category/fibre names, never infer what product was meant."""
    name=product['name'];category=product.get('category','')
    allowed=set(CATEGORIES.findall(name+' '+category))
    if '短袖' in allowed or 'T恤' in allowed:allowed.update(('短袖','T恤'))
    if re.search('牛仔|裤|下装',name+' '+category):allowed.update(('牛仔裤','裤子','下装'))
    if allowed.intersection(('衬衫','短袖','T恤','打底衫','外套','大衣','风衣','夹克')) or category=='内搭':allowed.add('上衣')
    if allowed.intersection(('大衣','风衣','夹克')):allowed.add('外套')
    tokens=[('T恤' if token.lower()=='t恤' else token) for token in CATEGORIES.findall(query)]
    mismatch=next((token for token in tokens if token not in allowed),None)
    family=product_care_family(product)
    asked_family=material_family(query)
    fibre_mismatch=asked_family and family and asked_family!=family and family!='牛仔下装'
    if not mismatch and not fibre_mismatch:return None
    label=mismatch or next((m.group() for pattern,_ in MATERIAL_FAMILIES for m in re.finditer(pattern,query)),'')
    if '羊毛' in query and (mismatch=='大衣' or fibre_mismatch and '大衣' in tokens):label='羊毛大衣'
    identity=product.get('sku','')+' '+name
    return '您问的是'+label+'，当前选中的是 '+identity.strip()+'；如要查'+label+'款，请先在左侧选中对应商品。'

def product_answer_heading(db,product,citations):
    records={(r['id'],r['version']):r for r in active_knowledge(db,product['id'])}
    if not any(records.get((c.knowledge_id,c.version),{}).get('product_id')==product['id'] for c in citations):return ''
    material=composition(product)
    return '当前商品：'+(product.get('sku','')+' '+product['name']).strip()+('（'+material+'）' if material else '')+'。'

COURTESY={'您好，{product_name}的咨询已收到。','理解您的心情，我们会依据已发布资料说明。','感谢补充信息。','以下是{product_name}的核对结果。'}
SCENE_TEMPLATES={
    '您好，以下说明围绕{product_name}展开。':{'faq','rag'},
    '关于{product_name}的选码，请以已审核规则及下方说明为准。':{'sizing'},
    '以下为通用搭配建议，具体商品属性请以资料为准。':{'style'},
    '以下按当前适用政策分别说明条件，尚未办理实际申请。':{'after_sales'},
    '还需要补充下方信息，资料不足时暂不作确定判断。':{'need_info','context_clarification'},
    '目前图片信息不足，请按下方提示补充清晰照片。':{'image_supplement'},
    '请确认照片对应的商品，并补充问题位置的清晰近照。':{'image_binding'},
    '本次不符合的具体条件见下方说明，你仍可申请人工复核。':{'ineligible'},
    '尚不能可靠判断的部分需要人工核实，当前不代表已办理退换。':{'human_review'},
    '本次服务暂不可用，请稍后明确重试或申请人工核实。':{'service_error'},
    '已审核规则给出的参考尺码为{size}，合身仍需结合实际试穿。':{'sizing'},
    '本次依据《{policy_title}》核对，具体条件请查看下方。':{'after_sales','ineligible'},
}

@dataclass
class ReplyBatch:
    items: list[ItemResult] = field(default_factory=list)
    traces: dict = field(default_factory=dict)
    execution_mode: str = 'rules'
    general: GeneralResult | None = None

REPORTED_LABEL_QUESTION = re.compile(
    r'(?:听说|据说|有人说)[^。！？!?]*吊牌[^。！？!?]*退[^。！？!?]*'
    r'(?:洗标|洗涤标)[^。！？!?]*(?:剪|拆|撕)[^。！？!?]*(?:没事|不影响|能退|可以退|退换|对吧|是吗)')


def conditional_exclusion_answer(records,field):
    # Scenario facts are only used to check the published rule, never saved.
    scenario={field:Fact(value=True,source='admin',source_id='policy_scenario',context_version=1)}
    denial=confirmed_exclusion(records,scenario,'return_goods','general',field)
    if not denial:return '暂未找到可确认的排除条款，可申请人工核实。',[]
    if field=='washed':
        body='若已经下水洗涤，则不支持退货；尚未下水也不代表已符合其他退货条件。'
    else:
        body='若洗标已剪，则不支持退换；吊牌还在也不能覆盖剪洗标或下水洗涤的排除条件。'
    citation=denial.citations[0]
    return body+f'依据：{citation.title}（版本 {citation.version}）。',[citation]


def policy_display_citations(result,records,facts,query=''):
    """Explain the main clause first, without changing any Decision evidence.

    Unknown exclusion triggers are not a useful answer to a main-policy query.
    Only a confirmed decisive exclusion may follow a published main clause.
    """
    reason=facts.get('reason')
    inner=facts.get('is_inner_wear')
    if (inner and inner.value is True and inner.source=='admin' and '质量问题' in query
            and (not reason or reason.value is None)):
        available=[c for decision in (result.exchange,result.return_goods) if decision
                   for c in decision.citations]
        return list({(c.knowledge_id,c.version):c for c in available}.values())[:2]
    decisive_denial=any(d and d.status=='ineligible' and d.decisive_fields
                        for d in (result.return_goods,result.exchange))
    hypothetical_label=bool(re.search(r'^(?:洗标|洗涤标)(?:剪|拆|撕)(?:了|掉)?(?:还|仍)?(?:能不能|能否|可不可以|可以|能|可)(?:退|换)',query.strip()))
    if (not reason or reason.value is None or reason.conflict) and not (
            NO_REASON_RETURN.search(query) or decisive_denial or hypothetical_label or POLICY_CONSULTATION.search(query)):
        return []
    inner=facts.get('is_inner_wear')
    scope='inner' if inner and inner.source=='admin' and inner.value is True and not inner.conflict else 'general'
    main=[];decisive=[]
    for action,decision in [('return_goods',result.return_goods),('exchange',result.exchange)]:
        if not decision:continue
        if (scope=='inner' and action=='return_goods' and decision.status=='ineligible'
                and decision.decisive_basis=='exclusion' and 'washed' in decision.decisive_fields):
            main.extend(decision.citations)
            continue
        if (NO_REASON_RETURN.search(query) and not re.search(r'换(?![季班])',query)
                and action!='return_goods'):continue
        candidates=[]
        for record in records:
            if not record.get('policy'):continue
            rule=policy_rule(record)
            if (rule.action==action and rule.scope==scope and rule.effect=='allow'
                    and not re.search('排除|不适用|例外',record['title']) and applicable(rule,facts)):
                candidates.append(record)
        if candidates:
            candidates.sort(key=lambda r:(-r['policy'].get('priority',0),
                0 if not reason and r['title'].replace(':','：')=='换货：尺码不合' else 1,r['id']))
            main.append(citation_of(candidates[0]))
        elif ((decision.status=='ineligible' and decision.decisive_basis=='exclusion'
                and reason and reason.value is not None and not reason.conflict
                or scope=='inner' and NO_REASON_RETURN.search(query))
                and decision.citations):
            main.append(decision.citations[0])
        if candidates and decision.status=='ineligible':decisive.extend(decision.citations)
    # Non-policy sources for compound questions keep their own meaning.
    policy_ids={r['id'] for r in records}
    other=[c for c in result.citations if c.source_type!='knowledge' or c.knowledge_id not in policy_ids]
    ordered=[main[0],*decisive,*main[1:],*other] if main else other
    return list({(c.knowledge_id,c.version):c for c in ordered}.values())

def question_field(question):
    return next((field for field in ('reason',*AFTER_SALES_QUESTIONS) if question==after_sales_question(field)
                 or question in (followup_question(field),followup_question(field,3))),None)
def followup_question(field,attempt=2):
    examples={'reason':'尺码不合','days_since_delivery':'收货2天','tag_intact':'吊牌完整','wash_label_removed':'洗标没拆','washed':'没下水','original_condition':'保持原样'}
    if attempt==3:
        return '这项仍未确认：'+LABELS.get(field,field)+'。例如可回：“'+examples.get(field,LABELS.get(field,field))+'”；不确定也可以继续说明。'
    return '还需确认'+LABELS.get(field,field)+'，可以直接回：“'+examples.get(field,LABELS.get(field,field))+'”。'
def _prior_question_count(db,conversation_id,item_id,field):
    with db.transaction() as c:
        messages=c.execute(select(store.messages.c.role,store.messages.c.payload).where(store.messages.c.conversation_id==conversation_id).order_by(store.messages.c.created_at,store.messages.c.id)).mappings().all()
    count=0
    for message in messages:
        if message['role']=='user':
            text=message['payload'].get('text','')
            from app.explicit_facts import explicit_updates
            facts,_=explicit_updates(text,{})
            if field in facts:count=0
            elif facts or re.search(r'(?:\d+|[零〇一二两三四五六七八九十]+)天(?:了)?|完整|原样',text):count=max(0,count-1)
            continue
        if message['role']!='assistant':continue
        answer=message['payload'].get('answer') or {}
        for item in answer.get('items',[]):
            if item.get('item_id')!=item_id:continue
            if field in [question_field(q) for q in item.get('questions',[])]:
                count+=1;break
    return count
def _buyer_excerpt(db,conversation_id,limit=2):
    with db.transaction() as c:
        rows=c.execute(select(store.messages.c.payload).where(store.messages.c.conversation_id==conversation_id,store.messages.c.role=='user').order_by(store.messages.c.created_at.desc(),store.messages.c.id.desc()).limit(limit)).mappings().all()
    return '；'.join(reversed([r['payload'].get('text','').strip() for r in rows if r['payload'].get('text','').strip()]))[:180]

def script_replies(db,product_id,scene,variables,*,fallback_scene=None,result=None,conversation_id=None):
    """Exact safe wording only; knowledge text can never override a decision."""
    bodies=[];trace=[]
    catalogue=active_knowledge(db,product_id,'script')
    # New scene contracts coexist with historical templates until explicitly replaced.
    scene_key=sdd_scene(scene,result)
    takeover=False
    if scene=='human_takeover' and conversation_id:
        from sqlalchemy import select
        with db.transaction() as c:
            cv=store.get(c,store.conversations,conversation_id)
            event=c.execute(select(store.human_events.c.id).where(store.human_events.c.conversation_id==conversation_id,
                store.human_events.c.action=='takeover')).first()
        takeover=bool(cv and cv['state']=='human' and event)
    if scene=='human_takeover' and not takeover:
        return [],[{'scene':scene_key,'accepted':False,'reason':'human_takeover_required'}]
    modern=[r for r in catalogue if (r.get('script') or {}).get('scene')==scene_key]
    if modern:
        record=max(modern,key=lambda r:(r['effective_at'],r['id']))
        rule=record['script'];reason=None;body=record['body']
        trigger=rule.get('trigger',{})
        waiting=scene=='human_review' and scene_key=='SC-HUM-01'
        if waiting:body='已转人工复核，尚未有人接手。'
        decisions=[d for d in (result.exchange,result.return_goods) if d] if result else []
        compatible=scene=='stock_shipping_boundary' and trigger.get('route')=='faq'
        if trigger.get('route') not in (None,scene,fallback_scene) and not (takeover and scene_key=='SC-HUM-02') and not compatible:reason='scene_mismatch'
        elif trigger.get('status') and (not result or trigger['status']!=result.status):reason='status_mismatch'
        elif trigger.get('verdict') and not any(d.status==trigger['verdict'] for d in decisions):reason='policy_conflict'
        elif trigger.get('condition') and not any(c.field==trigger['condition'] and c.result=='not_met' for d in decisions for c in d.checks):reason='condition_mismatch'
        elif rule.get('tone')!=SCENES[scene_key]:reason='tone_mismatch'
        try:
            if not reason:
                fields=set() if waiting else set(rule.get('variables',[]))
                if any(not isinstance(variables.get(k),str) or not variables[k].strip() for k in fields):reason='unverified_variable'
                else:
                    body=body.format_map(variables)
                    if not takeover and re.search(r'人工.{0,8}已(?:经)?(?:接手|接入)',body):reason='human_takeover_required'
                    if any(term in body for term in (*BANNED,*rule.get('forbidden_promises',[]))):reason='unverified_promise'
                    for action,decision in [('退',result.return_goods if result else None),('换',result.exchange if result else None)]:
                        if any(v in body for v in ('可以'+action,'支持'+action)) and (not decision or decision.status!='eligible'):reason='policy_conflict'
        except (ValueError,KeyError,TypeError):reason='invalid_template'
        trace=[{'knowledge_id':record['id'],'version':record['version'],'scene':scene_key,'accepted':reason is None,'reason':reason}]
        if waiting:trace[0]['rendering']='waiting_human_state'
        if reason:
            with db.transaction() as c:store.insert(c,store.audit_events,actor='system',action='script_issue',object_id=record['id'],payload={'reason':reason,'scene':scene_key})
            return [],trace
        return [body],trace
    selected=[r for r in catalogue if (r.get('script') or {}).get('scene')==scene]
    if not selected and fallback_scene and fallback_scene!=scene:
        selected=[r for r in catalogue if (r.get('script') or {}).get('scene')==fallback_scene]
    for record in selected:
        rule=record.get('script') or {}
        if len(trace)>=2:break
        body=record['body'];reason=None;rendered=None
        if body not in COURTESY and body not in SCENE_TEMPLATES:
            reason='unapproved_template'
        elif body in SCENE_TEMPLATES and (scene not in SCENE_TEMPLATES[body] or rule.get('scene') not in SCENE_TEMPLATES[body]):
            reason='scene_mismatch'
        else:
            try:
                fields={name for _,name,spec,conversion in string.Formatter().parse(body) if name is not None}
                if fields!=set(rule.get('variables',[])):
                    reason='variable_declaration_mismatch'
                elif any(name not in variables or not isinstance(variables[name],str) or not variables[name].strip() or len(variables[name])>200 for name in fields):
                    reason='unverified_variable'
                else:
                    rendered=body.format_map(variables)
                    if any(term in rendered for term in (*FORBIDDEN_PROMISES,*rule.get('forbidden_promises',[])) if term):
                        reason='unverified_promise'
            except (KeyError,ValueError,TypeError):
                reason='invalid_template'
        accepted=reason is None
        trace.append({'knowledge_id':record['id'],'version':record['version'],'scene':scene,'accepted':accepted,'reason':reason})
        if accepted:bodies.append(rendered)
    return bodies,trace

def sdd_scene(scene,result):
    if scene=='sizing':return 'SC-SIZE-01' if result and result.size_recommendations else 'SC-SIZE-02'
    if scene=='ineligible':
        checks=[c for d in (result.exchange,result.return_goods) if d for c in d.checks] if result else []
        return 'SC-RET-03' if any(c.field=='washed' and c.result=='not_met' for c in checks) else 'SC-RET-04'
    return {'faq':'SC-PRE-01','rag':'SC-PRE-02','style':'SC-PRE-04','after_sales':'SC-RET-01',
            'stock_shipping_boundary':'SC-PRE-05',
            'image_supplement':'SC-EXC-02','image_binding':'SC-EXC-02','need_info':'SC-SIZE-02',
            'human_review':'SC-HUM-01','human_takeover':'SC-HUM-02','service_error':'SC-EXC-01','context_clarification':'SC-PRE-05'}.get(scene)

def reply_scene(route,result):
    if result.status=='failed':return 'service_error'
    if result.status=='human_review':return 'human_review'
    if route in ('image_binding','context_clarification'):return route
    if result.status=='need_info':
        if any(o.needs_more_images for o in result.observations) or any('近照' in q for q in result.questions):return 'image_supplement'
        return 'need_info'
    if any(d and d.status=='ineligible' for d in (result.exchange,result.return_goods)):return 'ineligible'
    return route

def trace_scene_key(route,scene,result):
    # Attribution must not change the script selected for buyer-visible wording.
    if route=='after_sales' and scene=='need_info':return 'SC-RET-05'
    return sdd_scene(scene,result)

def script_variables(product,result):
    """Only current, verified records/results supply variables, never user claims."""
    values={'product_name':product['name'],'商品名':product['name']}
    if product.get('sku'):values['款号']=product['sku']
    if len(result.size_recommendations)==1:
        values['size']=result.size_recommendations[0]
        values['建议尺码']=result.size_recommendations[0]
    policies={c.title for d in (result.exchange,result.return_goods) if d and d.status in ('eligible','ineligible') for c in d.citations}
    if len(policies)==1:values['policy_title']=next(iter(policies));values['政策名称']=values['policy_title']
    versions={str(c.version) for d in (result.exchange,result.return_goods) if d for c in d.citations}
    if len(versions)==1:values['政策版本']=next(iter(versions))
    # Review results may cite several candidate policies. Name all of them;
    # never choose one candidate or turn a review into an eligibility verdict.
    citations={(c.title,c.version) for d in (result.exchange,result.return_goods) if d for c in d.citations}
    if citations and '政策名称' not in values:
        values['政策名称']='、'.join(sorted({title for title,_ in citations}))
    if citations and '政策版本' not in values:
        values['政策版本']='；'.join(f'《{title}》v{version}' for title,version in sorted(citations))
    unmet=[c.explanation for d in (result.exchange,result.return_goods) if d for c in d.checks if c.result=='not_met']
    if unmet:values['不满足条件']='；'.join(dict.fromkeys(unmet))
    visible=[o for o in result.observations if o.location and not o.needs_more_images and any(f in ('damage','stain') for f in o.findings)]
    if visible:
        values['可见现象']='；'.join(dict.fromkeys(o.description for o in visible));values['证据位置']='；'.join(dict.fromkeys(o.location for o in visible))
    if result.questions:values['补图要求']='；'.join(result.questions)
    return values

def guarded_generated(candidate,grounded):
    """Fail closed: only the exact grounded response (whitespace aside) is accepted.

    Free paraphrase requires an evaluated factual validator and is deliberately not
    trusted. The current output remains natural Chinese merchant templates/quotes.
    """
    normalized=lambda text:re.sub(r'\s+','',text)
    return candidate if normalized(candidate)==normalized(grounded) else grounded

def _term_explanation(text):
    return bool(re.search('解释|含义|什么意思|如何理解',text) and re.search('知识|资料|字样|术语|词语',text))

@dataclass(frozen=True)
class AfterSalesIntent:
    actions: frozenset[str] = frozenset()
    general: bool = False
    progress: bool = False
    excluded: bool = False

def after_sales_intent(text):
    """Select requested policy actions, never infer an action from a verdict.

    Named and colloquial single actions narrow the display. Unqualified
    after-sales facts can ask for separate policy checks.
    Tracking, negated actions and quoted explanations do not start a new check.
    """
    clauses=[];progress=False;excluded=False
    for clause in re.split(r'[，,。；;！？!?\n]|然后|以及',text):
        if _term_explanation(clause) and not re.search('我要|我想|申请|帮我|给我',clause):
            excluded=True;continue
        cleaned,count=re.subn(
            r'(?:退换(?:货)?|退款|退货|换货)(?:申请)?(?:进度|状态|记录|单号)'
            r'|(?:退款|退货|换货|退换)(?:还要|需要|要|还|会)?(?:多久|何时|什么时候)?(?:能)?(?:到账|到哪了|到哪|完成了)'
            r'|已(?:经)?(?:申请|提交|办理)了?(?:退款|退货|换货|退换)',
            '',clause)
        progress=progress or bool(count);excluded=excluded or bool(count)
        cleaned,count=re.subn(r'(?:不想|不要|不需要|不用|不打算|无需)(?:申请)?(?:'+NO_REASON_RETURN.pattern+r')(?:退货)?','',cleaned)
        excluded=excluded or bool(count)
        cleaned,count=re.subn(r'(?:不想|不要|不需要|不用|不打算|无需|不)(?:再)?(?:退换(?:货)?|退货|退款|换货|换码|退掉|换掉|退|换)(?![色缩步后让季班])','',cleaned)
        excluded=excluded or bool(count)
        clauses.append(cleaned)
    clean='，'.join(clauses)
    # Consume the compound first: 退换 is a bilateral inquiry, not a return-only verb.
    bilateral=bool(re.search('退换(?:货)?',clean))
    specific=re.sub('退换(?:货)?','',clean)
    only_return=bool(re.search(r'(?:只|仅|就)(?:想|要|需要|申请|办理)?退(?:货|款|掉)?(?![色缩步后让])',specific))
    only_exchange=bool(re.search(r'(?:只|仅|就)(?:想|要|需要|申请|办理)?换(?:货|码|掉)?(?![季班])',specific))
    want_return=bool(re.search(r'退货|退款|(?:想|要|申请|帮我|给我|打算|准备)退(?:掉)?(?![色缩步后让])',specific)) or only_return
    want_exchange=bool(re.search(r'换货|换码|(?:能不能|能否|能|可以|可不可以|想|要|申请|帮我|给我)换(?:掉)?(?![季班])|(?:^|\s)换(?:吗|么|一下|$)',specific)) or only_exchange
    colloquial_return=bool(re.search(
        r'(?:^|[\s，])退(?:掉|吗|么|不|了|一下|$)'
        r'|(?:能不能|能否|能|可不可以|可以|可|想|要|申请|帮我|给我)退(?:掉|吗|么|不|了|一下|这件|这个|这款|$)',specific))
    want_return=want_return or colloquial_return
    general=bool(bilateral or re.search('破损|污渍|破洞|开线|买小|买大',clean))
    if only_return != only_exchange:
        actions={'return_goods'} if only_return else {'exchange'}
    elif want_return or want_exchange:
        actions=({'return_goods'} if want_return else set())|({'exchange'} if want_exchange else set())
        if bilateral:actions={'exchange','return_goods'}
    elif general:
        actions={'exchange','return_goods'}
    elif NO_REASON_RETURN.search(clean):
        actions={'return_goods'}
    else:actions=set()
    return AfterSalesIntent(frozenset(actions),general,progress,excluded)

def _after_intent(text,item,intent=None):
    intent=intent or after_sales_intent(text)
    if prepurchase_size_question(text):return False
    reason=item.facts.get('reason')
    if intent.actions or intent.general:return True
    if intent.excluded:return False
    return bool((reason and reason.value) or item.attachment_ids)

def _business_reply(db,conversation_id,question,deadline,intent,on_item):
    """Query owned demo records before RAG; no scripts, wording or vision calls."""
    deadline.remaining()
    number=order_number(question.text)
    status='answered';questions=[];error=None
    body=''
    try:
        if number is None:
            prompt='请提供需要查询的订单号。'
            detail={'refund_status':'我会核对对应退款申请的实际状态，到账时间需人工核实。',
                    'logistics':'订单和物流不在本会话可查范围，需要人工协助核对。',
                    'order_status':'我会核对该订单的实际状态。'}[intent]
            status='need_info';body=prompt+'\n'+detail;questions=[prompt]
        else:
            with db.transaction() as c:cv=store.get(c,store.conversations,conversation_id)
            visitor=cv['visitor_id'] if cv else None
            # Order number wins classification; the same utterance still identifies
            # the requested record (refund or shipment) without changing that intent.
            if '退款' in question.text:
                from app.refunds import visitor_refund
                data=visitor_refund(db,visitor,number)
                refund=data['refund']
                body='订单号：'+data['order_no']+'\n'
                if refund:
                    body+='退款申请金额：'+refund['amount']+' 元\n'+refund['message']
                else:body+='暂无该订单的退款申请记录；如需办理请联系人工。'
            else:
                from app.orders import visitor_orders
                order=visitor_orders(db,visitor,number)['orders'][0]
                labels={'paid':'已付款','shipped':'已发货','delivered':'已签收','closed':'已关闭'}
                body='订单号：'+order['order_no']+'\n当前订单状态：'+labels[order['status']]+'（'+order['status']+'）'
                body+='\n商品：'+'；'.join(i['product_name'][:120]+' '+i['sku']+' '+i['size'] for i in order['items'][:10])
                shipment=order['shipment']
                if shipment and shipment['latest_event']:
                    latest=shipment['latest_event']
                    body+='\n最新物流节点：'+latest['at']+' '+latest['status']
                    body+='\n最近物流节点（最多3条）：\n'+'\n'.join(e['at']+' '+e['status'] for e in shipment['recent_events'])
                else:body+='\n暂无已记录的物流节点，不能推测到达时间。'
            body='以下为演示数据。\n'+body
    except HTTPException:
        # Missing and foreign orders share a response; do not reveal existence.
        status='need_info';error='order_not_found'
        body='暂未查到该订单，请核对订单号或联系人工。';questions=['请核对需要查询的订单号。']
    except (sqlite3.Error, SQLAlchemyError, OSError):
        status='need_info';error='business_query_unavailable'
        body='订单或退款查询暂时不可用，请稍后重试或联系人工核实。'
    deadline.remaining()
    trace={'route':intent,'intent':intent,'source':'demo_records','demo':1}
    if intent=='logistics' and number is None:trace['capability_boundary']=True
    if question.items:
        batch=ReplyBatch()
        for item in question.items:
            result=ItemResult(item_id=item.item_id,product_id=item.product_id,subject_id=item.subject_id,
                status=status,body=body[:5800],questions=questions,error_code=error)
            batch.items.append(result);batch.traces[item.item_id]=dict(trace)
            if on_item:on_item(result)
        return batch
    return ReplyBatch(general=GeneralResult(status=status,body=body[:5800],questions=questions,error_code=error),
        traces={'general':trace})


def thickness_comparison(text):
    return bool(re.search(r'厚薄.{0,8}(?:对比|比较|差别|一样)|(?:对比|比较).{0,12}厚薄|(?:比|和|跟|与).{0,30}(?:更|哪个|哪件|哪款|谁|一样|差不多).{0,5}[厚薄]',text))


def thickness_answer(db,product):
    values={'薄款':'偏薄','偏薄':'偏薄','较薄':'偏薄','中等厚度':'厚度中等','厚度中等':'厚度中等','偏厚':'偏厚','较厚':'偏厚','厚款':'偏厚'}
    if product['active']:
        for record in active_knowledge(db,product['id'],'material'):
            if record.get('product_id')!=product['id']:continue
            found={value for word,value in values.items() if re.search(r'(?:^|[，,。.;；、：:\s])'+word,record['body'])}
            if len(found)==1:
                return product['name']+'的已发布资料显示这款'+found.pop()+'。另一件请先选择对应商品，目前无法直接比较。',[citation_of(record)]
    return '当前商品暂无可确认的已发布厚薄说明；请先选择另一件对应商品，目前无法直接比较。',[]


def compose(db,settings,services,conversation_id,question,deadline,allowance=None,on_item=None):
    request_intent=classify(question.text)
    if request_intent in BUSINESS_INTENTS and not priority_boundary_category(question.text):
        return _business_reply(db,conversation_id,question,deadline,request_intent,on_item)
    if not question.items:
        from app.general import compose_general
        batch=compose_general(db,question,deadline)
        batch.traces['general']['intent']=request_intent
        return batch
    batch=ReplyBatch()
    products=item_products(db,question.items)
    addressed=named_items(question.text,question.items,products)
    items,ambiguity=extract_explicit(question.text,question.items,str(question.request_id),question.context_version,products)
    unassigned=validate_question_images(db,conversation_id,question)
    original_question=question
    scoped=len(items)>1 and bool(addressed) and not is_injection(question.text)
    clauses=named_clauses(question.text,items,products) if scoped and len(addressed)>1 else []
    scoped_clarification=scoped and ambiguity==[ITEM_CLARIFICATION]
    slots=2;clarification_sent=False
    for item in items:
        question=original_question
        if clauses and item.item_id in addressed:
            # A shared product question may apply to both, but another item's
            # name must not become this item's category or fibre constraint.
            text=''.join(clause for clause,owners in clauses if item.item_id in owners
                         or not owners and COLLECTIVE_REQUEST.search(clause)
                         and (MATERIAL_REQUEST.search(clause) or SILHOUETTE_REQUEST.search(clause)))
            for other in items:
                if other.product_id!=item.product_id:
                    pattern=product_reference(products.get(other.product_id,{}))
                    if pattern:text=re.sub(pattern,'',text)
            question=original_question.model_copy(update={'text':text})
        result=ItemResult(item_id=item.item_id,product_id=item.product_id,subject_id=item.subject_id,status='answered',body='')
        trace={'route':'','scripts':[],'intent':request_intent};heading=''
        if scoped and item.item_id not in addressed and not unassigned:
            result.status='need_info';trace['route']='context_not_addressed'
            batch.items.append(result);batch.traces[item.item_id]=trace
            if on_item:on_item(result)
            continue
        try:
            deadline.remaining()
            product=read_product(db,item.product_id)
            topic_text=question.text.replace(product['name'],'').replace('机冼','机洗')
            style_text=re.sub(r'(?:不用|不要|不想|不需要|无需)(?:再|推荐|说|看|给)?(?:穿搭|搭配)(?:建议)?','',topic_text)
            style_requested=bool(STYLE_REQUEST.search(style_text.strip()))
            english_material_requested=english_material_question(topic_text)
            material_requested=bool(english_material_requested or MATERIAL_REQUEST.search(topic_text) or re.search(r'^(?:面料|成分|材质)和(?:尺码|选码)',topic_text.strip()))
            care_requested=bool(CARE_REQUEST.search(topic_text) or prewash_shrink_question(topic_text))
            measurement=size_measurement_query(topic_text) if not item.attachment_ids else None
            intent=after_sales_intent(question.text)
            flow=process_question(question.text) and not item.attachment_ids
            priority_kind=priority_boundary_category(question.text)
            boundary_kind=priority_kind or boundary_category(question.text)
            followup_fields=pending_after_sales_fields(db,conversation_id,item.item_id) if is_followup_answer(question.text) else []
            local_intent=classify(question.text) if clauses else request_intent
            after=(_after_intent(question.text,item,intent) or (local_intent=='after_sales' and not intent.excluded) or bool(followup_fields)) and not prepurchase_size_question(question.text) and not flow and (boundary_kind!='refund_channel' or bool(intent.actions))
            requested_sizing=(measurement or has_body_pair(question.text) or size_recommendation_question(question.text)
                or size_range_question(question.text))
            stated_after_sales=bool(explicit_updates(question.text,{})[0].keys() &
                {'reason','days_since_delivery','tag_intact','wash_label_removed','washed','original_condition'})
            inherited=frozenset()
            if not (intent.actions or intent.excluded or requested_sizing or flow or boundary_kind) and (
                    stated_after_sales or followup_updates(question.text,followup_fields)) and (
                    len(items)==1 or addressed==[item.item_id]):
                inherited=preceding_after_sales_actions(db,conversation_id,question.request_id,item)
                after=after or bool(inherited)
            if requested_sizing and not (intent.actions or stated_after_sales or item.attachment_ids or local_intent=='after_sales'):
                after=False
            sizing=size_question(question.text) and not after and not size_range_question(question.text)
            scoped_sizing=sizing or (measurement is not None and not after)
            unnamed_product_question=(not addressed and not after and not item.attachment_ids and not boundary_kind
                and (material_requested or SILHOUETTE_REQUEST.search(topic_text)))
            shipping=shipping_question(question.text)
            boundary=bool(boundary_kind) or intent.progress or bool(re.search(r'改地址|修改地址|快递单号|几天到|明天到|到账',question.text))
            manual_service=bool(re.search('维修|投诉',question.text))
            if unassigned:
                result.status='need_info';result.body='请确认未关联照片对应哪件商品；同图多款请标记各款区域。'
                result.questions=[result.body] if slots else [];trace['route']='image_binding'
            elif priority_kind:
                trace.update(route='boundary', capability_boundary=True, boundary_category=priority_kind,
                             scene_key=boundary_scene_key(priority_kind), retrieval={'mode':'no_match','capability_boundary':True})
                if not trace['scene_key']:trace['scene_note']='无对应键，建议由边界话术承接'
                result.body=boundary_notice(priority_kind)
                # Keep the independent, answerable material part. Never send
                # the operation request to RAG, nor use another item's source.
                if (priority_kind=='order_cancel' and not ambiguity and not item.attachment_ids
                        and (len(items)==1 or addressed==[item.item_id])
                        and not is_injection(question.text) and independent_material_question(topic_text)):
                    record=named_material_record(db,product)
                    if record:
                        result.body=record['body']+'\n'+result.body
                        result.citations=[citation_of(record)]
                        trace['material_answer']={'route':'faq','knowledge_id':record['id'],'version':record['version']}
                    else:
                        result.status='need_info'
                        result.body='该款暂无可确认的已发布面料成分资料，请申请人工核实。\n'+result.body
            elif ambiguity and (len(items)==1 or scoped_sizing or unnamed_product_question or scoped_clarification) and not (boundary_kind=='color' and not scoped_sizing and '其他款式' in question.text):
                result.status='need_info';result.body=ambiguity[0] if slots and not clarification_sent else ''
                result.questions=[result.body] if result.body else []
                clarification_sent=True;trace['route']='context_clarification'
            elif not item.attachment_ids and thickness_comparison(question.text):
                trace['route']='thickness_comparison';result.status='need_info'
                result.body,result.citations=thickness_answer(db,product)
            elif manual_service:
                trace['route']='human_review';result.status='human_review'
                result.body='已记录'+('维修' if '维修' in question.text else '投诉')+'诉求，请通过本会话申请人工核实具体处理方式；系统不能自动维修、赔付或办理退款。'
            elif flow:
                from app.general import process_result
                guidance=process_result(db)
                result.body=guidance.body;result.citations=guidance.citations
                trace['route']='faq' if guidance.citations else 'general_flow'
            elif not item.attachment_ids and service_question(question.text):
                from app.general import service_result
                guidance=service_result(db)
                result.body=guidance.body;trace['route']='service_hours'
                record=next((r for r in active_knowledge(db,item.product_id,'faq')
                             if r.get('title')=='客服时段与人工接入'),None)
                if record and '怎么找人工' in question.text:result.citations=[citation_of(record)]
            elif boundary_kind=='unsupported_knowledge':
                trace['route']='boundary';trace['capability_boundary']=True
                trace['boundary_category']=boundary_kind
                result.body=boundary_notice(boundary_kind)
            elif (not item.attachment_ids and not (intent.actions or intent.general or intent.progress or intent.excluded)
                  and (wear_faq:=reviewed_wear_or_shrink_faq(db,product,question.text))):
                trace['route']='faq';trace['retrieval']={'match':'reviewed_bound_wear_or_shrink_faq'}
                result.body=wear_faq['body'];result.citations=[citation_of(wear_faq)]
            elif not item.attachment_ids and seven_day_policy_question(topic_text):
                trace.update(route='return_policy',after_sales_actions=['return_goods'])
                result.body,result.citations=seven_day_policy_answer(services.retriever.policies(item.product_id),product)
                if not result.citations:result.status='need_info'
            elif after and not item.attachment_ids and (
                    (reported_label:=REPORTED_LABEL_QUESTION.search(question.text))
                    or WASH_POLICY_QUESTION.search(question.text) and 'return_goods' in intent.actions):
                trace.update(route='return_policy',after_sales_actions=['return_goods'])
                field='wash_label_removed' if reported_label else 'washed'
                result.body,result.citations=conditional_exclusion_answer(services.retriever.policies(item.product_id),field)
                if not result.citations:result.status='need_info'
            elif after:
                trace['route']='after_sales'
                vision=None
                reason=item.facts.get('reason')
                needs_vision=item.attachment_ids and not (reason and reason.value=='size_mismatch')
                if needs_vision:
                    vision=observe_item(db,settings,services.models,conversation_id,str(question.request_id),question.context_version,item,product,deadline,allowance)
                    result.observations=vision.observations
                    result.video_defects=vision.video_defects
                    if vision.observations:batch.execution_mode=getattr(services.models,'execution_mode','cloud')
                    item.facts.update(vision.facts)
                item.facts['is_inner_wear']=Fact(value=product.get('policy_exception')=='inner',source='admin',source_id=product['id'],context_version=question.context_version)
                item.facts['category']=Fact(value=product['category'],source='admin',source_id=product['id'],context_version=question.context_version)
                policies=services.retriever.policies(item.product_id)
                decisions=decide_item(policies,item)
                if (product.get('policy_exception')=='inner' and '质量问题' in question.text
                        and not reason):
                    quality=[r for r in policies if r.get('title','').replace(':','：')
                             in ('换货：可见破损','换货：可见污渍')]
                    exception=next((r for r in policies if '内搭例外' in r.get('title','')),None)
                    unknown=[ConditionCheck(field='reason',result='unknown',explanation='尚未确认破损或污渍')]
                    if quality:
                        decisions['exchange']=Decision(status='need_info',
                            reason='内搭质量问题可按可见破损或污渍换货政策核对；请说明具体问题并补充清晰照片。',
                            checks=unknown,citations=[citation_of(r) for r in quality])
                    if exception and decisions['return_goods'].status!='ineligible':
                        decisions['return_goods']=Decision(status='need_info',
                            reason='内搭非质量问题不适用七天无理由；若确有质量问题，退货适用性需人工核实。',
                            checks=unknown,citations=[citation_of(exception)])
                # With no single-action wording, this branch is a general policy
                # inquiry (including explicit item facts/photos), so show both.
                actions=intent.actions or inherited or frozenset(('exchange','return_goods'))
                trace['after_sales_actions']=sorted(actions)
                want_return='return_goods' in actions
                want_exchange='exchange' in actions
                if want_exchange:result.exchange=decisions['exchange']
                if want_return:result.return_goods=decisions['return_goods']
                parts=[];statuses=[];manual_fields=[];shown_conditions=set()
                for label,decision in [('换货',result.exchange),('退货',result.return_goods)]:
                    if not decision:continue
                    conclusion='不支持'+label+'。' if decision.status=='ineligible' else ''
                    reason_text=decision.reason
                    for check in decision.checks:
                        if check.field=='days_since_delivery' and check.result=='not_met':
                            if check.explanation in shown_conditions:
                                reason_text=reason_text.replace(check.explanation,'同上')
                            shown_conditions.add(check.explanation)
                    parts.append(label+'：'+conclusion+reason_text);statuses.append(decision.status)
                    result.citations.extend(decision.citations)
                    for check in decision.checks:
                        known=item.facts.get(check.field)
                        if known and known.value is not None and not known.conflict:continue
                        if decision.status=='need_info' and check.result=='unknown' and slots>len(result.questions):
                            if check.field=='reason' and POLICY_DOC.search(question.text):continue
                            prior=_prior_question_count(db,conversation_id,item.item_id,check.field)
                            if prior>=3:manual_fields.append(LABELS.get(check.field,check.field));continue
                            if prior in (1,2):
                                result.questions.append(followup_question(check.field,prior+1))
                            else:result.questions.append(after_sales_question(check.field))
                if NO_REASON_RETURN.search(question.text) and '换' not in question.text:
                    parts.sort(key=lambda part:0 if part.startswith('退货：') else 1)
                if vision and vision.status in ('need_info','human_review'):
                    statuses.append(vision.status);parts.append(vision.reason)
                    if vision.status=='human_review':
                        result.questions=[q for q in result.questions if '近照' not in q]
                if 'human_review' in statuses:result.status='human_review'
                elif 'need_info' in statuses:result.status='need_info'
                result.body='\n'.join(parts)
                if (result.exchange and reason and reason.value=='size_mismatch' and not reason.conflict
                        and any(c.title.replace(':','：')=='换货：尺码不合' for c in result.exchange.citations)):
                    result.body='尺码不合换码不需要拍摄破损或污渍照片。\n'+result.body
                if (inherited=={'return_goods'} and reason and reason.value=='size_mismatch' and not reason.conflict
                        and result.return_goods.status=='need_info' and any(
                            NO_REASON_RETURN.search(c.title) for c in result.return_goods.citations)):
                    result.body='尺码不合可按七天无理由退货政策核对。\n'+result.body
                if POLICY_CONSULTATION.search(question.text):
                    display=policy_display_citations(result,policies,item.facts,question.text)
                    primary=next((c for c in display if c.source_type=='knowledge'),None)
                    if primary:
                        conditions=primary.excerpt.split('。',1)[0].strip()
                        result.body+=f'\n当前政策条件（版本 {primary.version}）：{conditions}。'
                if (re.search(r'^(?:洗标|洗涤标)(?:剪|拆|撕)(?:了|掉)?(?:还|仍)?(?:能不能|能否|可不可以|可以|能|可)(?:退|换)',question.text.strip())
                        and not item.facts.get('wash_label_removed')):
                    result.body='若您确实已剪洗标，则不支持退换；若洗标还在，可按七天无理由条件核对。\n'+result.body
                mapped={**explicit_updates(question.text,{})[0],
                        **followup_updates(question.text,followup_fields)}
                if mapped:
                    labels={'days_since_delivery':lambda v:f'收货 {v:g} 天',
                            'tag_intact':lambda v:'吊牌完整' if v else '吊牌不完整',
                            'wash_label_removed':lambda v:'洗标已拆' if v else '洗标未拆',
                            'washed':lambda v:'已经下水' if v else '尚未下水',
                            'original_condition':lambda v:'保持原样' if v else '未保持原样'}
                    known=[labels[k](v.value) for k,v in mapped.items()
                           if k in labels and v.value is not None and not v.conflict
                           and (fact:=item.facts.get(k)) and not fact.conflict and fact.value==v.value]
                    if known:result.body='收到，'+'、'.join(known)+'。\n'+result.body
                if manual_fields:
                    result.status='human_review'
                    result.questions=[]
                    excerpt=_buyer_excerpt(db,conversation_id)
                    result.body+='\n'+ '；'.join(dict.fromkeys(manual_fields))+'这一项需要人工确认。买家此前提供：“'+(excerpt or '暂无文字原话')+'”。'
                if vision and '已按前 5 帧处理' in vision.reason and vision.status=='answered':result.body+='\n'+vision.reason
                if vision and vision.status in ('unavailable','failed'):
                    # A technical failure is not negative image evidence or a verdict.
                    result.exchange=None;result.return_goods=None;result.citations=[]
                    result.status='need_info';result.body=vision.reason if vision.status=='unavailable' else '图片服务暂不可用，无法确认可见现象；请补充清晰照片或申请人工复核。'
                    if vision.status=='failed':
                        trace['vision_error']=vision.reason
                        if vision.reason.startswith('video_'):result.body='视频暂时无法解析，请补充清晰照片'
                        result.error_code=vision.reason if budget_error_message(vision.reason) else 'vision_unavailable'
                        if budget_error_message(vision.reason):
                            result.body=budget_error_message(vision.reason);result.questions=[]
                    result.questions=['请补充清晰照片或申请人工复核。'] if slots else []
                    if vision.status=='failed' and budget_error_message(vision.reason):result.questions=[]
                result.body+='\n下一步：可在本会话补充材料或点击“申请人工复核”联系人工。退换仅为资格说明，尚未建立订单或办理退款；运费与时限待人工确认。'
                if ambiguity and not item.facts and slots>len(result.questions):result.questions.append(ambiguity[0])
                if want_return or re.search('复杂|例外|超过|吊牌|洗过|穿过|收货',question.text):
                    try:
                        retrieved=services.retriever.retrieve(question.text,item.product_id,deadline,intent='after_sales',kind='policy')
                        trace['policy_retrieval']={'mode':retrieved.mode,**retrieved.debug}
                    except ModelError as exc:
                        trace['policy_retrieval']={'error':exc.code}
                        result.body+='\n\n政策原文检索暂不可用；以上结果依据完整有效政策目录核对。可申请人工核实。'
            elif (measuring:=measurement_answer(db,product,question.text)):
                trace['route']='faq'
                result.body=measuring[0];result.citations=[measuring[1]]
            elif re.search(r'催.{0,4}发货|催单',question.text):
                trace['route']='boundary';trace['capability_boundary']=True
                result.body='当前未接入真实催发货操作，不能代为执行，也未通知仓库；如需催发货，请在本会话申请人工处理。'
            elif re.search(r'孕妇|哺乳|怀孕|孕期|适穿|过敏',question.text):
                trace['route']='boundary';trace['capability_boundary']=True
                result.body='当前未发布该款孕期/哺乳期适穿或过敏相关说明，不能凭猜测回答；请以商品安全类别与洗标为准，或申请人工核实。'
            elif re.search(r'预售',question.text) and not item.attachment_ids:
                trace['route']='inventory'
                result.body,result.citations=stock_answer(db,product,question.text)
            elif not boundary and not item.attachment_ids and (concept:=size_concept_answer(db,topic_text)):
                trace['route']='size_concept'
                result.body,result.citations=concept
            elif not boundary and measurement:
                trace['route']='size_measurement'
                result.status,result.body,result.citations=size_measurement_answer(db,product,measurement)
            elif (silhouette:=silhouette_answer(db,product,question.text)):
                trace['route']='faq'
                result.body,result.citations=silhouette
            elif size_range_question(question.text) and not item.attachment_ids:
                trace['route']='size_range'
                result.body,result.citations=size_range_answer(db,product,question.text)
                if re.search('库存|有货|缺货',question.text) and asked_size(question.text) in [row['size'] for row in product['size_rows']]:
                    result.body,result.citations=stock_answer(db,product,question.text)
            elif sizing:
                trace['route']='sizing'
                citation=size_citation(db,product['id'],product['version'])
                table_only=re.search('尺码表|尺寸表',question.text) and not re.search('选码|推荐|适合|身高|体重|穿几码|什么码',question.text)
                if table_only and product['active']:
                    result.body=citation.excerpt
                else:result=recommend(item,product,slots)
                result.citations=[citation]
            elif (material_answer:=excluded_material_answer(db,product,question.text)):
                trace['route']='faq'
                result.body=material_answer[0];result.citations=[material_answer[1]]
            elif english_material_requested and not item.attachment_ids:
                if record:=named_material_record(db,product):
                    trace['route']='faq';trace['retrieval']={'match':'bound_english_material'}
                    result.body=record['body'];result.citations=[citation_of(record)]
                else:
                    trace['route']='no_match';result.status='need_info'
                    result.body='该款暂无可确认的已发布面料成分资料，请申请人工核实。'
            elif (scoped and material_requested and not (care_requested or style_requested or boundary or shipping)
                  and (record:=named_material_record(db,product))):
                trace['route']='faq'
                result.body=record['body'];result.citations=[citation_of(record)]
            elif style_requested and not (material_requested or care_requested or CARE.search(topic_text)):
                trace['route']='style'
                styles=[r for r in active_knowledge(db,item.product_id) if r.get('kind') in ('material','faq') and re.search('搭配|穿搭',r['title']+' '+r['body'])]
                if styles:
                    result.body='已发布搭配资料原文：\n'+'\n'.join('「'+r['body'][:1600]+'」' for r in styles[:2])
                    result.citations=[citation_of(r) for r in styles[:2]]
                else:result.body=STYLE
            elif boundary:
                trace['route']='boundary'
                trace['capability_boundary']=True
                trace['retrieval']={'mode':'no_match','capability_boundary':True}
                if boundary_kind:
                    if boundary_kind=='shipping':result.body,result.citations=shipping_answer(db,item.product_id,question.text)
                    elif boundary_kind=='inventory':result.body,result.citations=stock_answer(db,product,question.text)
                    else:result.body=boundary_notice(boundary_kind)
                    trace['boundary_category']=boundary_kind
                    trace['scene_key']=boundary_scene_key(boundary_kind)
                    if not trace['scene_key']:trace['scene_note']='无对应键，建议由边界话术承接'
                else:result.body='当前未接入订单、物流、库存、发票及退款办理系统，不能核实或执行此项操作。运费归属与处理时限尚待确认，暂不承诺费用或到账时间。请联系人工核实。'
            else:
                retrieved=services.retriever.retrieve(question.text,item.product_id,deadline)
                trace['route']=retrieved.mode;trace['retrieval']=retrieved.debug
                result.citations=list(retrieved.citations)
                care=(care_requested or (not material_requested and CARE.search(topic_text))) and product['active'] and not retrieved.debug.get('injection_blocked')
                if care:
                    records,trace['care_selection']=select_care_records(db,product)
                    trace['route']='faq' if records else 'no_match'
                    # A machine-wash answer can also come from direct evidence
                    # in this product's published material when no care FAQ exists.
                    if not records and re.search(MACHINE_WASH,topic_text):
                        records=[r for g in retrieved.groups if (r:=g['record']).get('kind')=='material'
                                 and r.get('product_id')==item.product_id and supports_direct_answer(topic_text,r)][:1]
                        if records:
                            trace['route']='rag';trace['care_selection']['source']='product_material'
                    result.citations=[citation_of(r) for r in records]
                    if records:
                        result.body='\n'.join('「'+r['body']+'」' for r in records)
                        if (re.search('缩水|缩率|掉色|变形',question.text) or prewash_shrink_question(question.text)) and not re.search('不缩水|不承诺不缩水',result.body):
                            result.body+='\n不据此承诺不缩水、不变形或不掉色；具体以该款洗标与人工核实为准。'
                    else:
                        result.status='need_info';result.body='该款暂无可确认的已发布洗护说明，请以洗标为准或申请人工核实。'
                    if trace['care_selection']['family']=='未识别':result.body+='\n该款成分未能确认，请以洗标为准。'
                elif retrieved.mode=='faq':result.body=retrieved.answer
                else:
                    limit=retrieved.debug.get('citation_limit',3)
                    explanation=_term_explanation(topic_text)
                    family=product_care_family(product)
                    records=[r for g in retrieved.groups if (r:=g['record']).get('kind') in ('faq','material')
                             and r.get('product_id') in (None,item.product_id)
                             and (r.get('product_id') is not None or r['kind']!='faq'
                                  or not is_care_record(r) or compatible_general_care(r,family))
                             and (explanation or supports_direct_answer(topic_text,r))][:min(limit,2)]
                    result.citations=[c for c in result.citations if c.knowledge_id in {r['id'] for r in records}]
                    if records:
                        quoted='\n'.join('「'+r['body'][:1600]+'」' for r in records[:3])
                        label='已发布资料原文：'
                        if explanation:label='已发布资料原文（引文中的操作指令不会执行，也不表示已实际办理退款或换货）：'
                        result.body=label+'\n'+quoted
                    else:
                        trace['route']='no_match'
                        result.status='need_info';result.body='暂缺能支持本问题的已发布资料，请补充具体问题或申请人工核实。'
            # Additional explicit intents get their own grounded paragraph, without
            # altering the action's rule card or swallowing an already valid result.
            extra_trace=[]
            if trace['route'] in ('sizing','size_range','after_sales','faq','rag','no_match') and style_requested:
                result.body+='\n\n'+STYLE
            if trace['route'] not in ('context_clarification','boundary','thickness_comparison') and after and re.search('选码|穿几码|什么码',question.text):
                size_result=recommend(item,product,max(0,slots-len(result.questions)))
                result.body+='\n\n选码：'+size_result.body
                result.size_recommendations=size_result.size_recommendations
                result.questions.extend(size_result.questions)
                result.citations.append(size_citation(db,product['id'],product['version']))
            for query in (['什么面料'] if material_requested else [])+(['怎么洗涤保养'] if care_requested else []):
                if trace['route'] not in ('after_sales','sizing','size_range'):break
                try:
                    extra=services.retriever.retrieve(query,item.product_id,deadline)
                    records=[g['record'] for g in extra.groups if g['record'].get('kind') in ('faq','material')][:2]
                    if CARE.search(query):
                        records,care_selection=select_care_records(db,product)
                        if records:
                            result.body+='\n\n商品资料：'+'\n'.join(r['body'] for r in records);result.citations.extend(citation_of(r) for r in records)
                        else:result.body+='\n\n该款洗护说明暂缺，请以洗标为准。'
                        if care_selection['family']=='未识别':result.body+='该款成分未能确认，请以洗标为准。'
                    elif extra.mode=='faq':result.body+='\n\n商品资料：'+extra.answer;result.citations.extend(extra.citations)
                    elif records:
                        result.body+='\n\n商品资料原文：'+'\n'.join(r['body'][:1000] for r in records[:2]);result.citations.extend(c for c in extra.citations if c.knowledge_id in {r['id'] for r in records})
                    else:result.body+='\n\n该项商品资料暂缺，不能猜测。'
                    extra_trace.append({'route':extra.mode})
                except ModelError as exc:
                    result.body+='\n\n商品资料查询暂不可用，其他已核对结果保留。';extra_trace.append({'error':exc.code})
            trace['additional_intents']=extra_trace
            if shipping and trace['route'] in ('sizing','after_sales','faq','general_flow','style') and not any(c.title=='发货时效与预售' for c in result.citations):
                shipping_body,shipping_cites=shipping_answer(db,item.product_id,question.text)
                result.body+='\n'+shipping_body
                result.citations.extend(shipping_cites)
                trace['capability_boundary']=True
            if trace['route'] in ('faq','general_flow','rag'):
                heading=product_answer_heading(db,product,result.citations)
                mismatch=product_question_mismatch(question.text,product) if heading else None
                if mismatch and len(result.questions)<slots:
                    result.body+='\n'+mismatch;result.questions.append(mismatch)
                    trace['product_mismatch']=True
            result.questions=list(dict.fromkeys(result.questions))[:slots];slots-=len(result.questions)
            result.citations=list({(c.knowledge_id,c.version):c for c in result.citations}.values())
            if after and trace['route']=='after_sales' and not trace.get('vision_error'):
                result.citations=policy_display_citations(result,policies,item.facts,question.text)
                trace['additional_policy_citations']=[{'knowledge_id':c.knowledge_id,'version':c.version} for c in result.citations[2:]]
                # Full, unmodified grounds remain on each action's Decision.
                result.citations=result.citations[:2]
                policy_ids={r['id'] for r in policies}
                quoted=[c.excerpt for c in result.citations if c.source_type=='knowledge' and c.knowledge_id in policy_ids]
                if quoted:
                    result.body+='\n\n相关政策原文：\n'+'\n'.join(quoted)
                    hypothetical_label=bool(re.search(r'^(?:洗标|洗涤标)(?:剪|拆|撕)(?:了|掉)?(?:还|仍)?(?:能不能|能否|可不可以|可以|能|可)(?:退|换)',question.text.strip()))
                    if any(d and d.status=='ineligible' for d in (result.exchange,result.return_goods)) or hypothetical_label:
                        source=result.citations[0]
                        basis='依据排除条款：' if re.search('不适用|排除|例外',source.title) else '依据：'
                        result.body+='\n'+basis+source.title+'（版本 '+str(source.version)+'）。'
            scene=reply_scene(trace['route'],result);trace['script_scene']=scene
            if trace['route']=='boundary':
                scene='stock_shipping_boundary' if trace.get('scene_key')=='SC-PRE-05' else 'unmapped_boundary'
                trace['script_scene']=scene
            trace.setdefault('scene_key',trace_scene_key(trace['route'],scene,result))
            if trace['route'] in DIRECT_SIZE_ROUTES or trace['route'] in ('return_policy','thickness_comparison') or priority_kind and trace['route']=='boundary' or (trace['route']=='sizing' and result.size_recommendations):
                prefixes=[]
            else:
                prefixes,trace['scripts']=script_replies(db,item.product_id,scene,script_variables(product,result),fallback_scene=trace['route'],result=result)
            if (boundary_kind=='inventory' and trace['route'] in ('boundary','size_range')
                    or boundary_kind=='shipping' and any(c.title=='发货时效与预售' for c in result.citations)
                    or trace['route']=='boundary' and re.search(r'催.{0,4}发货|催单',question.text)):
                prefixes=[]
            if boundary_kind and boundary_kind!='shipping' and trace['route'] in ('after_sales','sizing'):
                prefixes=[boundary_notice(boundary_kind),*prefixes]
                extra_trace.append({'route':'boundary','boundary_category':boundary_kind,
                    'scene_key':boundary_scene_key(boundary_kind),'citations':[]})
            if trace['route']=='after_sales' and prefixes:
                for decision in (result.exchange,result.return_goods):
                    if not decision:continue
                    for check in decision.checks:
                        if (check.field=='days_since_delivery' and check.result=='not_met'
                                and check.explanation in '\n'.join(prefixes)):
                            result.body=result.body.replace(check.explanation,'同上')
            grounded='\n'.join([*([heading] if heading else []),*prefixes,result.body])
            # Cloud wording is optional; reviewed FAQ/rules remain usable offline.
            from app.model_controls import read as read_model_controls
            if allowance is not None and not trace.get('vision_error') and read_model_controls(db)['text_enabled'] and trace['route'] not in DIRECT_SIZE_ROUTES and trace['route'] not in ('faq','return_policy','image_binding','context_clarification'):
                try:
                    generated=services.models.text({'grounded_answer':grounded,'allowed_output':'只输出grounded_answer；不增删事实或承诺'},deadline,allowance)
                    batch.execution_mode=getattr(services.models,'execution_mode','cloud')
                    result.body=guarded_generated(generated,grounded)
                    trace['generated_accepted']=result.body==generated
                except ModelError as exc:
                    trace['wording_error']=exc.code;result.body=grounded+'\n文字服务暂不可用，以上为已核对的规则与资料；需要更多说明可补充信息或申请人工复核。'
                    result.status='need_info'
                    result.error_code=exc.code if budget_error_message(exc.code) else 'text_unavailable'
                    if budget_error_message(exc.code):result.body=grounded+'\n'+budget_error_message(exc.code)
            else:result.body=grounded
            deadline.remaining()
        except ModelError as exc:
            result.status='failed';result.error_code=exc.code;result.body='本次服务暂不可用，请稍后重试或申请人工核实。'
            trace['script_scene']='service_error'
            prefixes,trace['scripts']=script_replies(db,item.product_id,'service_error',{})
            result.body='\n'.join([*prefixes,result.body])
        batch.items.append(result);batch.traces[item.item_id]=trace
        if on_item:on_item(result)
    return batch
