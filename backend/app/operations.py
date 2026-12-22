"""Audited, role-scoped demo operations. Never contacts commerce providers."""
import csv
import io
import re

from fastapi import APIRouter, Request, Query
from fastapi.responses import Response
from pydantic import Field, StrictInt
from sqlalchemy import select

from app import storage as s
from app.contracts import DTO
from app.orders import DemoQueryRoute, admin_orders, _order, ORDER_STATES
from app.refunds import _view, transition
from app.security import fail


def csv_cell(value):
    text=str(value)
    return "'"+text if text.lstrip().startswith(('=','+','-','@')) else text


def export_orders(db,status=None):
    if status is not None and status not in ORDER_STATES:fail('invalid_order_status',422)
    with db.transaction() as c:
        query=select(s.orders).order_by(s.orders.c.created_at.desc())
        if status:query=query.where(s.orders.c.status==status)
        rows=c.execute(query).mappings().all()
    stream=io.StringIO(newline='');writer=csv.writer(stream)
    fields=('order_no','status','paid_amount','freight','created_at','demo')
    writer.writerow(fields)
    for row in rows:writer.writerow([csv_cell(row[k]) for k in fields])
    return ('\ufeff'+stream.getvalue()).encode('utf-8')


class InventoryUpdate(DTO):
    qty: StrictInt=Field(ge=0,le=1_000_000)
    expected_updated_at: str=Field(min_length=1,max_length=64)


class Rejection(DTO):
    reason: str=Field(min_length=1,max_length=500)


def adjust_inventory(db,id,body,actor):
    with db.transaction() as c:
        c.exec_driver_sql('BEGIN IMMEDIATE')
        old=s.get(c,s.inventory,id)
        if not old:fail('inventory_not_found',404)
        if old['demo']!=1:fail('demo_data_required',409)
        if old['updated_at']!=body.expected_updated_at:fail('inventory_version_conflict',409)
        stamp=s.now()
        s.update(c,s.inventory,id,qty=body.qty,updated_at=stamp)
        s.insert(c,s.audit_events,actor=actor,action='inventory_adjust',object_id=id,
            payload={'from':old['qty'],'to':body.qty,'demo':1})
    return {'id':id,'qty':body.qty,'updated_at':stamp,'demo':1}


def customers(db):
    with db.transaction() as c:
        rows=c.execute(select(s.customers).order_by(s.customers.c.created_at.desc())).mappings().all()
        cvs=c.execute(select(s.conversations)).mappings().all()
    return {'customers':[{'id':r['id'],'nickname_masked':r['nickname_masked'][:1]+'***',
        'phone_masked':('***'+r['phone_masked'][-4:]) if r['phone_masked'] else '', 'demo':r['demo'],
        'conversation_ids':[cv['id'] for cv in cvs if cv['visitor_id']==r['visitor_id'] and not cv['payload'].get('admin_test')]}
        for r in rows],'demo':True}


def router(db,security):
    api=APIRouter(route_class=DemoQueryRoute)

    @api.get('/admin/orders/export')
    def export(request:Request,status:str|None=None):
        security.admin(request)
        return Response(export_orders(db,status),media_type='text/csv; charset=utf-8',
            headers={'Content-Disposition':'attachment; filename=demo-orders.csv'})

    @api.get('/admin/customers')
    def get_customers(request:Request):
        security.admin(request)
        return customers(db)

    @api.get('/admin/refunds')
    def get_refunds(request:Request):
        security.admin(request)
        with db.transaction() as c:
            rows=c.execute(select(s.refund_requests).order_by(s.refund_requests.c.requested_at.desc())).mappings().all()
            return {'refunds':[_view(c,row) for row in rows],'demo':True}

    @api.post('/admin/refunds/{id}/confirm')
    def confirm(id:str,request:Request):
        actor=security.identity(security.admin(request))
        return transition(db,id,'confirmed',actor)

    @api.post('/admin/refunds/{id}/reject')
    def reject(id:str,body:Rejection,request:Request):
        actor=security.identity(security.admin(request))
        if not body.reason.strip():fail('refund_rejection_reason_required',422)
        return transition(db,id,'rejected',actor,rejection_reason=body.reason.strip())

    @api.put('/admin/inventory/{id}')
    def update_inventory(id:str,body:InventoryUpdate,request:Request):
        actor=security.identity(security.admin(request))['account_id']
        return adjust_inventory(db,id,body,actor)

    return api
