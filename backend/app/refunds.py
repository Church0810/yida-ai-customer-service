"""Demo-only refund requests. No payment side effects or order status writes."""
import sqlite3
from decimal import Decimal
from typing import Annotated

from fastapi import APIRouter, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from fastapi.routing import APIRoute
from pydantic import Field
from sqlalchemy import func, select
from sqlalchemy.exc import SQLAlchemyError
from starlette.exceptions import HTTPException

from app import storage as s
from app.contracts import DTO, Identifier, ShortText
from app.security import fail


class RefundCreate(DTO):
    order_id: Identifier
    item_id: Identifier
    amount: Annotated[Decimal, Field(gt=0, max_digits=12, decimal_places=2)]
    reason: ShortText


class RefundReject(DTO):
    reason: ShortText


TRANSITIONS = {
    'draft': frozenset({'submitted'}),
    'submitted': frozenset({'confirmed', 'rejected', 'closed'}),
    'confirmed': frozenset({'closed'}),
    'rejected': frozenset({'closed'}),
    'closed': frozenset(),
}
MESSAGES = {
    'draft': '当前状态：草稿，待确认提交',
    'submitted': '当前状态：已提交，待人工处理',
    'confirmed': '当前状态：已确认，待人工处理',
    'rejected': '当前状态：已驳回，可联系人工核实',
    'closed': '当前状态：已关闭',
}


def _admin(actor):
    # Also enforce the role for internal callers, not just HTTP routes.
    if actor.get('role') != 'admin' or not actor.get('account_id'):
        fail('administrator_required', 403)


def _audit(c, actor, row, previous):
    s.insert(c, s.audit_events, actor=actor['account_id'],
        action='refund_draft_created' if previous is None else 'refund_' + row['state'],
        object_id=row['id'], payload={
            'from_state': previous, 'to_state': row['state'], 'order_id': row['order_id'],
            'item_id': row['item_id'], 'amount': str(row['amount']), 'demo': 1,
            'role': actor['role'], 'username': actor.get('username', actor['account_id'])})


def _timeline(c, row):
    """Actual lifecycle audit events; imported snapshots do not invent transitions."""
    actions = {'refund_draft_created', *(f'refund_{state}' for state in TRANSITIONS)}
    events = c.execute(select(s.audit_events).where(
        s.audit_events.c.object_id == row['id'], s.audit_events.c.action.in_(actions))
        .order_by(s.audit_events.c.created_at, s.audit_events.c.id)).mappings().all()
    timeline = [{'event': 'state_changed', 'state': event['payload']['to_state'],
        'at': event['created_at'], 'source': 'audit'} for event in events
        if event['payload'].get('to_state') in TRANSITIONS]
    if not timeline or timeline[0]['state'] != 'draft':
        timeline.insert(0, {'event': 'requested', 'state': None,
            'at': row['requested_at'], 'source': 'record'})
    if not timeline or timeline[-1]['state'] != row['state']:
        timeline.append({'event': 'status_snapshot', 'state': row['state'],
            'at': None, 'source': 'record', 'note': '历史状态转换时间未记录'})
    return timeline


def _view(c, row):
    order = s.get(c, s.orders, row['order_id'])
    item = s.get(c, s.order_items, row['item_id'])
    # Keep money exact across JSON clients; never serialize a Decimal as a float.
    amount = format(row['amount'], '.2f')
    return {key: row[key] for key in ('id', 'order_id', 'item_id', 'state', 'amount',
        'reason', 'requested_at', 'confirmed_by', 'demo')} | {
        'amount': amount,
        'message': MESSAGES[row['state']],
        'confirmation_card': {
            'order_no': order['order_no'],
            'product': {key: item[key] for key in ('product_id', 'sku', 'product_name', 'size', 'qty')},
            'amount': amount, 'reason': row['reason'], 'demo': 1},
        'rejection_reason':row['payload'].get('rejection_reason'),
        'timeline': _timeline(c, row)}


def create(db, data: RefundCreate, actor):
    _admin(actor)
    with db.transaction() as c:
        # Acquire the SQLite write lock BEFORE checking for another open refund.
        # This transaction contains only local validation, insert and audit.
        c.exec_driver_sql('BEGIN IMMEDIATE')
        order = s.get(c, s.orders, data.order_id)
        item = s.get(c, s.order_items, data.item_id)
        if not order or not item or item['order_id'] != data.order_id:
            fail('order_not_found', 404)
        if data.amount > order['paid_amount']:
            fail('refund_amount_exceeds_paid', 422)
        opened = c.execute(select(s.refund_requests.c.id).where(
            s.refund_requests.c.order_id == data.order_id,
            s.refund_requests.c.state != 'closed')).first()
        if opened:
            fail('refund_already_open', 409)
        row = s.insert(c, s.refund_requests, order_id=data.order_id, item_id=data.item_id,
            amount=data.amount, reason=data.reason, state='draft', requested_at=s.now(),
            confirmed_by=None, demo=1)
        _audit(c, actor, row, None)
        return _view(c, row)


def transition(db, refund_id, target, actor, *, rejection_reason=None):
    """Internal state machine; HTTP confirm only submits an existing draft."""
    _admin(actor)
    with db.transaction() as c:
        c.exec_driver_sql('BEGIN IMMEDIATE')
        row = s.get(c, s.refund_requests, refund_id)
        if not row:
            fail('refund_not_found', 404)
        previous = row['state']
        if target not in TRANSITIONS[previous]:
            fail('refund_state_conflict', 409)
        fields = {'state': target}
        if target in ('confirmed', 'rejected'):
            fields['confirmed_by'] = actor['account_id']
        if target=='rejected' and rejection_reason is not None:
            if not rejection_reason.strip():fail('refund_rejection_reason_required',422)
            fields['payload']={**row['payload'],'rejection_reason':rejection_reason.strip()}
        s.update(c, s.refund_requests, refund_id, **fields)
        row.update(fields)
        _audit(c, actor, row, previous)
        if rejection_reason is not None:
            s.insert(c,s.audit_events,actor=actor['account_id'],action='refund_rejection_reason',
                object_id=refund_id,payload={'reason':rejection_reason,'demo':1})
        return _view(c, row)


def read(db, refund_id, *, visitor_id=None, admin=False):
    with db.transaction() as c:
        row = s.get(c, s.refund_requests, refund_id)
        if not row:
            fail('refund_not_found', 404)
        if not admin:
            owned = c.execute(select(s.orders.c.id).join(s.customers).where(
                s.orders.c.id == row['order_id'], s.customers.c.visitor_id == visitor_id)).first()
            if visitor_id is None or not owned:
                fail('refund_not_found', 404)
        return _view(c, row)


def visitor_refund(db, visitor_id, order_no):
    """Latest refund for an exact order, with the same visitor ownership boundary."""
    with db.transaction() as c:
        order = c.execute(select(s.orders).join(s.customers).where(
            s.orders.c.order_no == order_no, s.customers.c.visitor_id == visitor_id)).mappings().first()
        if not order or visitor_id is None:
            fail('order_not_found', 404)
        row = c.execute(select(s.refund_requests).where(s.refund_requests.c.order_id == order['id'])
            .order_by(func.julianday(s.refund_requests.c.requested_at).desc(),
                func.julianday(s.refund_requests.c.created_at).desc(), s.refund_requests.c.id.desc())
            .limit(1)).mappings().first()
        return {'order_no': order['order_no'], 'refund': _view(c, row) if row else None, 'demo': True}


class DemoRefundRoute(APIRoute):
    def get_route_handler(self):
        original = super().get_route_handler()

        async def handler(request):
            try:
                response = await original(request)
            except HTTPException as error:
                response = await request.app.exception_handlers[HTTPException](request, error)
            except RequestValidationError as error:
                response = await request.app.exception_handlers[RequestValidationError](request, error)
            except (sqlite3.Error, SQLAlchemyError, OSError):
                response = JSONResponse(status_code=503, content={
                    'error': 'refund_unavailable', 'detail': '退款申请暂时不可用，请稍后再试'})
            response.headers['X-Demo-Data'] = 'true'
            return response

        return handler


def router(db, security):
    api = APIRouter(route_class=DemoRefundRoute)

    @api.post('/refunds', status_code=201)
    def create_refund(data: RefundCreate, request: Request):
        actor = security.identity(security.admin(request))
        return create(db, data, actor)

    @api.post('/refunds/{id}/confirm')
    def confirm_refund(id: str, request: Request):
        actor = security.identity(security.admin(request))
        return transition(db, id, 'submitted', actor)

    @api.post('/refunds/{id}/reject')
    def reject_refund(id: str, data: RefundReject, request: Request):
        actor = security.identity(security.admin(request))
        return transition(db, id, 'rejected', actor, rejection_reason=data.reason)

    @api.get('/refunds/{id}')
    def get_refund(id: str, request: Request):
        if security.session(request, 'admin', required=False):
            security.admin(request)
            return read(db, id, admin=True)
        return read(db, id, visitor_id=security.session(request, 'visitor', required=False))

    return api
