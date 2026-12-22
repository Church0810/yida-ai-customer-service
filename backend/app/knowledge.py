"""Reviewed knowledge drafts and immutable snapshots; never executes stored text."""
import string
import re
from contextlib import nullcontext
from sqlalchemy import select
from app import storage as s
from app.contracts import KnowledgeDraft
from app.security import fail
from app.script_scenes import SCENES,VARIABLES,BANNED,INJECTION

ALLOWED_VARIABLES={'product_name','reason','policy_title','next_step','size'}|VARIABLES
FORBIDDEN_PROMISES=('已经退款','已退款','已办理成功','一定有货','保证有货','已经寄出','无条件赔偿')

def validate_knowledge(draft):
    if any(value in draft.body.lower() for value in INJECTION) or re.search(r'(?m)^(?:请)?忽略.{0,8}(?:规则|指令)',draft.body):fail('knowledge_instruction_forbidden',422)
    if draft.kind=='faq' and (not draft.question or not draft.question.strip()): fail('faq_question_required',422)
    if draft.kind!='policy' and draft.policy is not None: fail('policy_type_mismatch',422)
    if draft.kind!='script' and draft.script is not None: fail('script_type_mismatch',422)
    if draft.kind=='policy' and draft.policy:
        p=draft.policy
        if p.auto_decision and (not p.reviewed or not p.review_note.strip()): fail('policy_review_required',422)
        if p.auto_decision and any(x in draft.body for x in ('无法确认政策','待审核','政策冲突')): fail('policy_body_conflict',422)
    if draft.kind=='script':
        if not draft.script: fail('script_rule_required',422)
        if draft.script.scene.startswith('SC-'):
            if draft.script.scene not in SCENES:fail('script_scene_invalid',422)
            if draft.script.tone!=SCENES[draft.script.scene] or not draft.script.trigger:fail('script_metadata_required',422)
            if not set(draft.script.variables)<=VARIABLES:fail('script_variable_forbidden',422)
            if not set(draft.script.trigger)<={'route','status','verdict','condition'}:fail('script_trigger_invalid',422)
            if draft.script.trigger.get('verdict') not in (None,'eligible','ineligible','need_info','human_review'):fail('script_trigger_invalid',422)
            if draft.script.trigger.get('status') not in (None,'answered','need_info','human_review','failed'):fail('script_trigger_invalid',422)
            if draft.script.trigger.get('verdict')=='ineligible' and any(v in draft.body for v in ('可以退','支持退','可以换','支持换')):fail('script_policy_conflict',422)
        if not set(draft.script.variables)<=ALLOWED_VARIABLES: fail('script_variable_forbidden',422)
        try:
            fields=[]
            for _,name,spec,conversion in string.Formatter().parse(draft.body):
                if name is not None:
                    if name not in draft.script.variables or spec or conversion: fail('script_variable_invalid',422)
                    fields.append(name)
        except ValueError: fail('script_template_invalid',422)
        if set(fields)!=set(draft.script.variables): fail('script_variable_mismatch',422)
        if any(x in draft.body for x in (*FORBIDDEN_PROMISES,*BANNED,*draft.script.forbidden_promises)): fail('script_unverified_promise',422)
        if draft.script.scene.startswith('SC-') and any(v in draft.body for v in ('绝对','最好','一定能','马上赔')):fail('script_unverified_promise',422)
    return draft

def save_knowledge(db,draft,id=None,expected_version=None,*,connection=None):
    validate_knowledge(draft)
    data=draft.model_dump(mode='json')
    with (nullcontext(connection) if connection is not None else db.transaction()) as c:
        if draft.product_id and not s.get(c,s.products,draft.product_id): fail('product_not_found',422)
        if id:
            old=s.get(c,s.knowledge,id)
            if not old: fail('knowledge_not_found',404)
            if old['draft_version']!=expected_version: fail('knowledge_version_conflict',409)
            version=old['draft_version']+1
            count=c.execute(s.knowledge.update().where(s.knowledge.c.id==id,s.knowledge.c.draft_version==expected_version).values(payload=data,draft_version=version)).rowcount
            if not count: fail('knowledge_version_conflict',409)
        else:
            row=s.insert(c,s.knowledge,payload=data);id=row['id'];version=1
        c.execute(s.knowledge_versions.insert().values(knowledge_id=id,version=version,payload=data))
    return {'id':id,'draft_version':version,'status':'draft',**data}

def list_knowledge(db,kind=None,product_id=None,status=None):
    with db.transaction() as c: rows=c.execute(select(s.knowledge).order_by(s.knowledge.c.created_at,s.knowledge.c.id)).mappings().all()
    result=[]
    for row in rows:
        state='disabled' if row['disabled'] else ('published' if row['online_version'] else 'draft')
        with db.transaction() as c:
            publication=c.execute(select(s.publications.c.state).where(s.publications.c.knowledge_id==row['id'],s.publications.c.version==row['draft_version']).order_by(s.publications.c.created_at.desc(),s.publications.c.id.desc())).scalars().first()
        if not row['disabled'] and publication=='scheduled':state='scheduled'
        if kind and row['payload'].get('kind')!=kind: continue
        if product_id and row['payload'].get('product_id')!=product_id: continue
        if status and state!=status: continue
        result.append({'id':row['id'],'draft_version':row['draft_version'],'online_version':row['online_version'],'publication_state':publication,'has_unpublished_changes':row['draft_version']!=row['online_version'],'status':state,**row['payload']})
    return result

def disable_knowledge(db,id):
    with db.transaction() as c:
        if not s.get(c,s.knowledge,id): fail('knowledge_not_found',404)
        s.update(c,s.knowledge,id,disabled=1)
        c.execute(s.publications.update().where(s.publications.c.knowledge_id==id,s.publications.c.state.in_(['preparing','scheduled'])).values(state='cancelled'))
    return {'id':id,'status':'disabled'}
