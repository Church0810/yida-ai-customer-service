"""Staff-scoped, persisted request snapshots; no provider calls or model transcripts."""
import hashlib
import json
from datetime import datetime, timezone

from fastapi import APIRouter, Request
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select

from app import storage as s
from app.security import fail


def model_summary(text):
    return {'summary': text[:500], 'sha256': hashlib.sha256(text.encode()).hexdigest()}


def visible(cv, identity):
    if cv['payload'].get('admin_test'):
        return cv['visitor_id'] == 'admin_' + identity.get('session_id', '')
    return identity['role'] != 'agent' or cv['payload'].get('assigned_actor') == identity['account_id']


def require_scope(db, conversation_id, identity):
    with db.transaction() as c:
        cv = s.get(c, s.conversations, conversation_id)
    if not cv or not visible(cv, identity):
        fail('conversation_not_found', 404)
    return cv


def completion_nodes(batch):
    """Capture stages at completion; timestamps describe capture, not invented durations."""
    stamp = s.now()
    nodes = []
    for item_id, trace in batch.traces.items():
        for key in ('retrieval', 'policy_retrieval'):
            if key in trace:
                nodes.append({'kind': 'retrieval', 'timestamp': stamp,
                    'data': {'item_id': item_id, 'stage': key, 'result': trace[key]}})
        if trace.get('source') == 'demo_records':
            nodes.append({'kind': 'business_query', 'timestamp': stamp,
                'data': {'item_id': item_id, **trace}})
    for item in batch.items:
        nodes.append({'kind': 'decision', 'timestamp': stamp, 'data': {
            'item_id': item.item_id, 'status': item.status,
            **{action: getattr(item, action).model_dump(mode='json') for action in
                ('exchange', 'return_goods') if getattr(item, action) is not None}}})
    nodes.append({'kind': 'final', 'timestamp': stamp, 'data': {
        'statuses': [i.status for i in ([batch.general] if batch.general is not None else batch.items)]}})
    return nodes


def aggregate(db, request_id, identity):
    with db.transaction() as c:
        row = s.get(c, s.requests, request_id)
    if not row:
        fail('request_not_found', 404)
    require_scope(db, row['conversation_id'], identity)
    nodes = list(row['payload'].get('trace_nodes', []))
    if not any(n['kind'] == 'intent' for n in nodes):
        nodes.append({'kind': 'intent', 'timestamp': row['created_at'],
            'data': row['payload'].get('intent', {})})
    with db.transaction() as c:
        calls = c.execute(select(s.model_calls).where(s.model_calls.c.request_id == request_id)).mappings().all()
    for call in calls:
        p = call['payload']
        # A whitelist prevents future additions of provider payloads leaking through this API.
        nodes.append({'kind': 'model', 'timestamp': call['created_at'], 'data': {
            k: p[k] for k in ('mode', 'model_requested', 'seconds', 'tokens', 'http_status',
                'error_code', 'summary', 'sha256') if k in p}})
    return sorted(nodes, key=lambda n: datetime.fromisoformat(n['timestamp']))


def unresolved(db, identity, at=None):
    """未解决池：买家点"未解决"（feedback.helpful=false）优先，其次 AI 自判需人看。

    PRD R-12-4 的口径是 feedback 标记未解决且未转人工；AI 诊断（need_info /
    human_review / no_match）作为补充来源保留，两条都计入，用 source 区分。
    """
    at = at or datetime.now(timezone.utc)
    with db.transaction() as c:
        cvs = c.execute(select(s.conversations)).mappings().all()
        requests = c.execute(select(s.requests).order_by(s.requests.c.sequence)).mappings().all()
        feedbacks = c.execute(select(s.feedback)).mappings().all()
    # 每个会话取最近一条 "未解决" 反馈
    reported = {}
    for row in feedbacks:
        payload = row['payload'] or {}
        if payload.get('helpful') is not False:
            continue
        current = reported.get(row['conversation_id'])
        if current is None or row['created_at'] > current['created_at']:
            reported[row['conversation_id']] = row
    result = []
    for cv in cvs:
        if cv['state'] != 'ai' or cv['payload'].get('admin_test') or not visible(cv, identity):
            continue
        latest = next((r for r in reversed(requests) if r['conversation_id'] == cv['id']), None)
        if not latest:
            continue
        marker = cv['payload'].get('resolution', {})
        p = latest['payload']; answer = p.get('answer') or {}
        values = [answer['general']] if answer.get('general') else answer.get('items', [])
        feedback_row = reported.get(cv['id'])
        if feedback_row is not None and marker.get('request_id') != latest['id']:
            if marker.get('at') and marker['at'] >= feedback_row['created_at']:
                continue
            since = feedback_row['created_at']; source = 'feedback'
        else:
            if latest['state'] not in ('completed', 'failed', 'interrupted'):
                continue
            missing = latest['state'] != 'completed' or any(i.get('status') in
                ('need_info', 'human_review', 'failed') for i in values) or any(
                isinstance(t, dict) and t.get('route') == 'no_match' for t in p.get('trace', {}).values())
            if not missing or marker.get('request_id') == latest['id']:
                continue
            since = latest['created_at']; source = 'diagnosis'
        result.append({'conversation_id': cv['id'], 'request_id': latest['id'],
            'question': p.get('question', {}).get('text', ''), 'source': source,
            'waiting_since': since,
            'waiting_seconds': max(0, int((at-datetime.fromisoformat(since)).total_seconds()))})
    return sorted(result, key=lambda r: (r['waiting_since'], r['conversation_id']))


class Resolution(BaseModel):
    model_config = ConfigDict(extra='forbid')
    knowledge_id: str = Field(min_length=1, max_length=128)


def resolve(db, conversation_id, knowledge_id, identity):
    from app.publication import active_knowledge
    cv = require_scope(db, conversation_id, identity)
    products = {i['product_id'] for i in cv['payload'].get('items', [])}
    available = {r['id'] for p in products | {None} for r in active_knowledge(db, p)}
    if knowledge_id not in available:
        fail('knowledge_not_published_or_out_of_scope', 422)
    with db.transaction() as c:
        c.exec_driver_sql('BEGIN IMMEDIATE')
        cv = s.get(c, s.conversations, conversation_id)
        if not visible(cv, identity):fail('conversation_not_found', 404)
        latest = c.execute(select(s.requests).where(s.requests.c.conversation_id == conversation_id)
            .order_by(s.requests.c.sequence.desc()).limit(1)).mappings().first()
        if not latest:fail('unresolved_not_found', 404)
        marker = {'request_id': latest['id'], 'knowledge_id': knowledge_id, 'at': s.now()}
        s.update(c, s.conversations, conversation_id, payload={**cv['payload'], 'resolution': marker})
        s.insert(c, s.audit_events, actor=identity['account_id'], action='unresolved_resolved',
            object_id=conversation_id, payload=marker)
    return {'resolved': True, **marker}


def router(db, security):
    api = APIRouter()

    def identity(request):
        session = security.staff(request)
        return {**security.identity(session), 'session_id': session}

    @api.get('/admin/trace/{request_id}')
    def get_trace(request_id: str, request: Request):
        return aggregate(db, request_id, identity(request))

    @api.get('/admin/unresolved')
    def get_unresolved(request: Request):
        return unresolved(db, identity(request))

    @api.post('/admin/unresolved/{conversation_id}/to-human')
    def to_human(conversation_id: str, request: Request):
        from app.human import transition
        from app.contracts import ReviewRequest
        actor = identity(request)
        require_scope(db, conversation_id, actor)
        return transition(db, conversation_id, 'review', actor['account_id'],
            ReviewRequest(reason='未解决问题转人工', item_ids=[]),max_concurrent=security.settings.staff_max_concurrent)

    @api.post('/admin/unresolved/{conversation_id}/resolved')
    def mark_resolved(conversation_id: str, body: Resolution, request: Request):
        return resolve(db, conversation_id, body.knowledge_id, identity(request))

    return api
