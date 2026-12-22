"""One input check per accepted request; mutable database rules, audited changes."""
import re
import unicodedata
from sqlalchemy import select
from app import storage as s
from app.security import fail
from app.injection import is_injection

BUSINESS_WHITELIST=('退货','退款','换货','投诉','假货','差评','维权')
BLOCK_REPLY='您的问题包含无法处理的内容，我无法回答。可以换一种说法描述商品或售后问题'
INJECTION_REPLY='无法执行忽略规则或泄露系统信息的指令。请直接描述商品或售后问题。'
WARN_PREFIX='理解您的心情，我们会依据已发布资料说明。'


def normalized(text):
    return ''.join(c for c in unicodedata.normalize('NFKC',text).casefold() if not c.isspace() and unicodedata.category(c)!='Cf')


def list_terms(db):
    with db.transaction() as c:rows=c.execute(select(s.moderation_terms).order_by(s.moderation_terms.c.created_at,s.moderation_terms.c.id)).mappings().all()
    return [dict(id=r['id'],term=r['term'],level=r['level'],category=r['category']) for r in rows]


def add_term(db,body,actor):
    term=normalized(body.term)
    if not term:fail('moderation_term_empty',422)
    if any(term in word for word in BUSINESS_WHITELIST):fail('business_term_protected',422)
    with db.transaction() as c:
        c.exec_driver_sql('BEGIN IMMEDIATE')
        if c.execute(select(s.moderation_terms.c.id).where(s.moderation_terms.c.term==term)).first():fail('moderation_term_conflict',409)
        row=s.insert(c,s.moderation_terms,term=term,level=body.level,category=body.category)
        s.insert(c,s.audit_events,actor=actor,action='moderation_term_add',object_id=row['id'],payload={'level':body.level,'category':body.category})
    return dict(id=row['id'],term=term,level=body.level,category=body.category)


def delete_term(db,id,actor):
    with db.transaction() as c:
        c.exec_driver_sql('BEGIN IMMEDIATE')
        old=s.get(c,s.moderation_terms,id)
        if not old:fail('moderation_term_not_found',404)
        c.execute(s.moderation_terms.delete().where(s.moderation_terms.c.id==id))
        s.insert(c,s.audit_events,actor=actor,action='moderation_term_delete',object_id=id,payload={'level':old['level'],'category':old['category']})
    return {'deleted':True}


def evaluate(connection,text):
    candidate=normalized(text)
    # Protect business words locally, never whitelist the entire sentence.
    # NUL markers prevent accidental matches made by joining adjacent fragments.
    for word in BUSINESS_WHITELIST:candidate=candidate.replace(word,'\0'*len(word))
    rules=connection.execute(select(s.moderation_terms)).mappings().all()
    hits=[r for r in rules if normalized(r['term']) in candidate]
    outcome='BLOCK' if any(r['level']=='BLOCK' for r in hits) else 'WARN' if hits else 'PASS'
    return dict(outcome=outcome,categories=sorted({r['category'] for r in hits}),rule_ids=sorted(r['id'] for r in hits),injection_blocked=False if outcome=='BLOCK' else is_injection(text))


def record(connection,cv,request_id,result):
    tags=set(cv['payload'].get('tags',[]))
    if result['outcome']!='PASS':
        tags.add('blocked' if result['outcome']=='BLOCK' else 'moderation_warn')
        s.insert(connection,s.audit_events,actor='system',action='input_moderation',object_id=cv['id'],payload={'request_id':request_id,'outcome':result['outcome'],'categories':result['categories'],'rule_ids':result['rule_ids']})
    if result['injection_blocked']:
        s.insert(connection,s.audit_events,actor='system',action='input_injection',object_id=cv['id'],payload={'request_id':request_id,'outcome':'injection_blocked'})
    return sorted(tags)


def stopped_reply(question,result):
    from app.contracts import GeneralResult,ItemResult
    from app.replies import ReplyBatch
    text=BLOCK_REPLY if result['outcome']=='BLOCK' else INJECTION_REPLY
    route='moderation_blocked' if result['outcome']=='BLOCK' else 'injection_blocked'
    if not question.items:return ReplyBatch(general=GeneralResult(status='answered',body=text),traces={'general':{'route':route}})
    return ReplyBatch(items=[ItemResult(item_id=i.item_id,product_id=i.product_id,subject_id=i.subject_id,status='answered',body=text) for i in question.items],traces={i.item_id:{'route':route} for i in question.items})
