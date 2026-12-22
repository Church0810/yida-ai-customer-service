"""Explicit per-item/wearer context. No guessing item associations from pronouns."""
from app import storage as s
from app.contracts import Fact,InquiryItem
from app.explicit_facts import explicit_updates
from app.security import fail
from sqlalchemy import select
from datetime import datetime,timezone
import re
from app.explicit_facts import CORRECTION
from app.explicit_facts import ExplicitValue, _day_number

BODY_FIELDS={'height_cm','weight_kg','chest_cm','waist_cm','hip_cm'}
BOOL_FIELDS={'tag_intact','worn','purchase_policy_known','damage','stain','washed','wash_label_removed','original_condition','tried_on','packaging_intact'}
SERVER_FIELDS={'has_clear_photo','seam_open','category','is_inner_wear'}
USER_FIELDS=BODY_FIELDS|BOOL_FIELDS|{'preference','reason','days_since_delivery'}

FOLLOWUP_FIELDS=('reason','days_since_delivery','tag_intact','wash_label_removed','washed','original_condition')

def pending_after_sales_fields(db,conversation_id,item_id):
    with db.transaction() as c:
        rows=c.execute(select(s.messages.c.role,s.messages.c.payload).where(
            s.messages.c.conversation_id==conversation_id).order_by(
            s.messages.c.created_at.desc(),s.messages.c.id.desc()).limit(12)).mappings().all()
    for row in rows:
        if row['role']=='user':continue
        if row['role']=='assistant':
            answer=row['payload'].get('answer') or {}
            item=next((i for i in answer.get('items',[]) if i.get('item_id')==item_id),None)
            if not item:return []
            from app.replies import question_field
            return [field for q in item.get('questions',[]) if (field:=question_field(q))]
    return []

def preceding_after_sales_actions(db,conversation_id,request_id,item):
    """Inherit only from the preceding completed turn of the unchanged item."""
    with db.transaction() as c:
        current=s.get(c,s.requests,str(request_id))
        if not current or current['conversation_id']!=conversation_id:return frozenset()
        previous=c.execute(select(s.requests).where(s.requests.c.conversation_id==conversation_id,
            s.requests.c.sequence==current['sequence']-1)).mappings().first()
    if (not previous or previous['state']!='completed'
            or previous['context_version']!=current['payload'].get('submitted_context_version')):
        return frozenset()
    payload=previous['payload']
    answer=payload.get('answer') or {}
    matching=any((r.get('item_id'),r.get('product_id'),r.get('subject_id'))==
        (item.item_id,item.product_id,item.subject_id) and r.get('status') in ('answered','need_info')
        and not r.get('error_code') for r in answer.get('items',[]))
    if not matching:return frozenset()
    trace=payload.get('trace',{}).get(item.item_id,{})
    if trace.get('route') not in ('after_sales','return_policy'):return frozenset()
    return frozenset(trace.get('after_sales_actions',[])) & {'return_goods','exchange'}


def is_followup_answer(text):
    if re.search(r'[?？]|吗|呢|^(?:什么|怎么|如何|为何|为什么|能否|可否|能不能)',text):return False
    if re.search(r'退换|退货|换货|退款|政策|赔|破损|污渍|商品|尺码|订单',text):return False
    return True

def followup_updates(text,fields):
    if not fields or not is_followup_answer(text):return {}
    chunks=[part.strip() for part in re.split(r'[，,、；;\s]+',text) if part.strip()]
    updates={}
    for chunk in chunks:
        day=re.fullmatch(r'(\d+|[零〇一二两三四五六七八九十]{1,3})天(?:了)?',chunk)
        if day and (n:=_day_number(day[1])) is not None and 0<=n<=3650:
            updates['days_since_delivery']=ExplicitValue(float(n));continue
        for field,patterns in {
            'tag_intact':((True,r'完整|在的|有吊牌|吊牌没拆'),(False,r'剪了|拆了|没了')),
            'wash_label_removed':((False,r'没拆|在的|完整'),(True,r'剪了|拆了|没了')),
            'washed':((False,r'没下水|没洗过'),(True,r'下水了|洗过了')),
            'original_condition':((True,r'保持原样|都保持原样|原样'),(False,r'没保持原样|影响二次销售')),
        }.items():
            if field in updates:continue
            if field not in fields and not (field=='tag_intact' and 'wash_label_removed' not in fields):continue
            for value,pattern in patterns:
                if re.fullmatch(pattern,chunk):updates[field]=ExplicitValue(value);break
    if not updates and len(fields)==1 and chunks and chunks[0] in ('是','对','没有'):
        field=fields[0]
        if field in ('tag_intact','wash_label_removed','washed','original_condition'):
            affirmative=chunks[0] in ('是','对')
            updates[field]=ExplicitValue(not affirmative if field=='wash_label_removed' else affirmative)
    return updates

def expire_context(db,conversation_id,at=None):
    """Expire active facts only; immutable historical messages remain available."""
    at=at or datetime.now(timezone.utc)
    with db.transaction() as c:
        c.exec_driver_sql('BEGIN IMMEDIATE')
        row=s.get(c,s.conversations,conversation_id)
        if not row or row['state']=='ended':return
        payload=row['payload'];items=payload.get('items',[])
        updated=datetime.fromisoformat(payload.get('context_updated_at',row['created_at']))
        if (at-updated).total_seconds()<1800 or not any(i.get('facts') or i.get('attachment_ids') for i in items):return
        cleared=[{**i,'facts':{},'attachment_ids':[],'supplement_round':0} for i in items]
        s.update(c,s.conversations,conversation_id,context_version=row['context_version']+1,payload={**payload,'items':cleared,'context_updated_at':at.isoformat(),'context_expired':True})
        for item in c.execute(select(s.items).where(s.items.c.conversation_id==conversation_id)).mappings().all():
            s.update(c,s.items,item['id'],payload=next((i for i in cleared if i['item_id']==item['item_key']),{**item['payload'],'facts':{},'attachment_ids':[],'supplement_round':0}))
        c.execute(s.subjects.update().where(s.subjects.c.conversation_id==conversation_id).values(payload={}))
        c.execute(s.requests.update().where(s.requests.c.conversation_id==conversation_id,s.requests.c.state.in_(['queued','running'])).values(state='cancelled'))

def context_items(db,conversation_id):
    expire_context(db,conversation_id)
    with db.transaction() as c: row=s.get(c,s.conversations,conversation_id)
    if not row:fail('conversation_not_found',404)
    return [InquiryItem.model_validate(i) for i in row['payload'].get('items',[])]

def update_context(db,conversation_id,body):
    expire_context(db,conversation_id)
    if len({i.item_id for i in body.items})!=len(body.items):fail('duplicate_item',422)
    with db.transaction() as c:
        c.exec_driver_sql('BEGIN IMMEDIATE')
        conversation=s.get(c,s.conversations,conversation_id)
        if not conversation:fail('conversation_not_found',404)
        if conversation['state']=='ended':fail('conversation_ended',409)
        if body.context_version!=conversation['context_version']:fail('context_version_conflict',409)
        old={i['item_id']:i for i in conversation['payload'].get('items',[])}
        for item in body.items:
            previous=old.get(item.item_id)
            if previous and (previous['product_id']!=item.product_id or previous['subject_id']!=item.subject_id):
                item.facts={k:v for k,v in item.facts.items() if k in (BODY_FIELDS|{'preference'}) and previous['subject_id']==item.subject_id}
                item.attachment_ids=[];item.supplement_round=0
            if not s.get(c,s.products,item.product_id):fail('product_not_found',422)
            if not previous or (previous['product_id']==item.product_id and previous['subject_id']==item.subject_id):
                if item.supplement_round!=old.get(item.item_id,{}).get('supplement_round',0):fail('supplement_is_server_managed',422)
            for name,fact in item.facts.items():
                unchanged_server_fact=previous and previous.get('facts',{}).get(name)==fact.model_dump(mode='json')
                if (name not in USER_FIELDS and not (name in SERVER_FIELDS and unchanged_server_fact)) or (fact.source!='user' and not unchanged_server_fact):fail('fact_source_or_field_forbidden',422)
                if name in BODY_FIELDS and fact.value is not None and (type(fact.value) not in (int,float) or not 0<float(fact.value)<=300):fail('body_measurement_invalid',422)
                if fact.value is not None:
                    if name in BOOL_FIELDS and type(fact.value) is not bool:fail('fact_value_invalid',422)
                    if name=='days_since_delivery' and (type(fact.value) not in (int,float) or not 0<=fact.value<=3650):fail('fact_value_invalid',422)
                    if name=='reason' and fact.value not in ('size_mismatch','damage','stain','other'):fail('fact_value_invalid',422)
                    if name=='preference' and fact.value not in ('fitted','relaxed'):fail('fact_value_invalid',422)
            for attachment_id in item.attachment_ids:
                attachment=s.get(c,s.attachments,attachment_id)
                if not attachment or attachment['conversation_id']!=conversation_id:fail('attachment_not_found',404)
        # No-op refresh / selection focus does not invalidate in-flight output.
        def comparable(items):
            return sorted([{**i,'facts':{k:{kk:vv for kk,vv in v.items() if kk not in ('context_version','source_id')} for k,v in i.get('facts',{}).items()}} for i in items],key=lambda i:i['item_id'])
        raw=[i.model_dump(mode='json') for i in body.items]
        if comparable(raw)==comparable(list(old.values())):return {'context_version':body.context_version,'items':list(old.values())}
        version=conversation['context_version']+1
        # Same confirmed wearer can share body measurements, never garment preference.
        incoming_subject_facts={}
        for item in body.items:
            target=incoming_subject_facts.setdefault(item.subject_id,{})
            for field,fact in item.facts.items():
                if field not in BODY_FIELDS:continue
                if field in target and target[field].value!=fact.value:fail('ambiguous_subject_measurement',422)
                target[field]=fact
        saved=[]
        for item in body.items:
            item=item.model_copy(deep=True)
            for name,fact in incoming_subject_facts[item.subject_id].items():item.facts[name]=fact.model_copy(deep=True)
            for fact in item.facts.values():
                fact.context_version=version
                if fact.source=='user':fact.source_id='context_'+str(version)
            subject=c.execute(select(s.subjects).where(s.subjects.c.conversation_id==conversation_id,s.subjects.c.subject_key==item.subject_id)).mappings().first()
            if not subject:subject=s.insert(c,s.subjects,conversation_id=conversation_id,subject_key=item.subject_id,payload={})
            s.update(c,s.subjects,subject['id'],payload={'facts':{k:v.model_dump(mode='json') for k,v in item.facts.items() if k in BODY_FIELDS}})
            existing=c.execute(select(s.items).where(s.items.c.conversation_id==conversation_id,s.items.c.item_key==item.item_id)).mappings().first()
            fields=dict(conversation_id=conversation_id,item_key=item.item_id,product_id=item.product_id,subject_id=subject['id'],payload=item.model_dump(mode='json'))
            if existing:
                if existing['product_id']==item.product_id and existing['subject_id']==subject['id'] and 'image_assessment' in existing['payload']:
                    fields['payload']['image_assessment']=existing['payload']['image_assessment']
                s.update(c,s.items,existing['id'],**fields)
            else:s.insert(c,s.items,**fields)
            saved.append(item.model_dump(mode='json'))
        payload={**conversation['payload'],'items':saved,'context_updated_at':s.now(),'context_expired':False}
        s.update(c,s.conversations,conversation_id,context_version=version,payload=payload)
        c.execute(s.requests.update().where(s.requests.c.conversation_id==conversation_id,s.requests.c.state.in_(['queued','running'])).values(state='cancelled'))
    return {'context_version':version,'items':saved}

def item_products(db,items):
    """Read only the products explicitly bound to this request."""
    with db.transaction() as c:
        return {row['id']:{'sku':row['sku'],'name':row['payload']['name']}
                for row in c.execute(select(s.products).where(s.products.c.id.in_([i.product_id for i in items]))).mappings()}


def product_reference(product):
    sku=product.get('sku','');name=product.get('name','')
    patterns=[r'(?i:(?<![A-Za-z0-9_-])'+re.escape(sku)+r'(?![A-Za-z0-9_-]))'] if sku else []
    if name:patterns.append(re.escape(name))
    return '|'.join(patterns)


def named_items(text,items,products):
    matches=[]
    for candidate in items:
        pattern=product_reference((products or {}).get(candidate.product_id,{}))
        if pattern and re.search(pattern,text):
            matches.append(candidate.item_id)
    return matches


def named_clauses(text,items,products):
    return [(clause,named_items(clause,items,products))
            for clause in re.split(r'(?<=[，,。！？!?；;\n])',text) if clause.strip()]


ITEM_CLARIFICATION='您指的是哪一件？'


def extract_explicit(text,items,source_id,version,products=None,followup_fields=None):
    """A safe deterministic subset; unparsed language is left for clarification."""
    result=[i.model_copy(deep=True) for i in items]
    if not result:return result,[]
    if len(result)==1:
        targets={result[0].item_id:text}
    else:
        matches=named_items(text,result,products)
        selected=[item for item in result if item.item_id in matches]
        if not selected or len({item.product_id for item in selected})!=len(selected):
            return result,[ITEM_CLARIFICATION]
        if len(selected)==1:targets={matches[0]:text}
        else:
            targets={}
            for clause,owners in named_clauses(text,selected,products):
                if len(owners)==1:
                    targets.setdefault(owners[0],[]).append(clause)
                elif any(explicit_updates(clause,{})) or followup_updates(clause,FOLLOWUP_FIELDS):
                    return result,[ITEM_CLARIFICATION]
            # Shared questions may apply to several products; facts never do.
            targets={key:''.join(clauses) for key,clauses in targets.items()}
    questions=[]
    for item in result:
        if item.item_id in targets:
            questions.extend(_apply_explicit(targets[item.item_id],item,source_id,version,followup_fields))
    return result,list(dict.fromkeys(questions))


def _apply_explicit(text,item,source_id,version,followup_fields):
    updates,questions=explicit_updates(text,item.facts)
    for field,value in followup_updates(text,(followup_fields or {}).get(item.item_id,[])).items():
        updates.setdefault(field,value)
    for field,value in updates.items():
        previous=item.facts.get(field)
        if previous and previous.source!='user':
            if previous.value!=value.value or previous.conflict!=value.conflict:
                questions.append('本次描述与已记录依据不同，请确认相关信息或申请人工复核。')
            continue
        if previous and previous.value==value.value and previous.conflict==value.conflict:
            continue
        # A changed positive measurement requires confirmation. Explicit
        # corrections/retractions retain the existing language semantics.
        confirmed=bool(CORRECTION.search(text) or re.search(r'确认|不是.+(?:是|而是)',text))
        if (previous and field in BODY_FIELDS|{'preference'} and value.value is not None
                and not value.conflict and (previous.value is not None or previous.conflict) and not confirmed):
            item.facts[field]=previous.model_copy(update={'conflict':True})
            label={'height_cm':'身高','weight_kg':'体重','chest_cm':'胸围','waist_cm':'腰围','hip_cm':'臀围','preference':'偏好'}[field]
            display=value.value
            if isinstance(display,(int,float)) and not isinstance(display,bool):
                display=str(int(display)) if float(display).is_integer() else f'{display:.1f}'
            questions.append(f'已记录的{label}与本次不同，请确认{label}是否改为{display}？')
            continue
        item.facts[field]=Fact(value=value.value,conflict=value.conflict,source='user',source_id=source_id,context_version=version)
    return questions
