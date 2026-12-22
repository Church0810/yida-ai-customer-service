"""Read-only demo commerce queries, scoped to the existing opaque visitor session."""
import sqlite3
from datetime import datetime

from fastapi import APIRouter, Query, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from fastapi.routing import APIRoute
from sqlalchemy import func, select
from sqlalchemy.exc import SQLAlchemyError
from starlette.exceptions import HTTPException

from app import storage as s
from app.security import fail

ORDER_STATES = ('paid', 'shipped', 'delivered', 'closed')


class DemoQueryRoute(APIRoute):
    def get_route_handler(self):
        original = super().get_route_handler()

        async def handler(request):
            try:
                response = await original(request)
            except HTTPException as error:
                response = await request.app.exception_handlers[HTTPException](request, error)
            except RequestValidationError as error:
                # Preserve the app's redacted error contract, then add the demo header.
                response = await request.app.exception_handlers[RequestValidationError](request, error)
            except (sqlite3.Error, SQLAlchemyError, OSError):
                # A storage failure is not evidence that the order does not exist.
                noun = '库存' if request.url.path.endswith('/inventory') else '订单'
                response = JSONResponse(status_code=503, content={
                    'error': 'order_query_unavailable',
                    'detail': f'暂时查不到{noun}，请稍后再试'})
            response.headers['X-Demo-Data'] = 'true'
            return response

        return handler


def _shipment(c, order_id):
    candidates = c.execute(select(s.shipments).where(s.shipments.c.order_id == order_id)).mappings().all()
    if not candidates:
        return None
    # Offset-aware timestamps compare as instants; return the original timezone.
    def time_of(event):
        return datetime.fromisoformat(event['at'])
    row = max(candidates, key=lambda r: (max((time_of(e) for e in r['events']),
        default=datetime.fromisoformat(r['created_at'])), r['id']))
    events = sorted(row['events'], key=time_of, reverse=True)
    return {'id': row['id'], 'order_id': row['order_id'], 'carrier': row['carrier'],
        'tracking_no': row['tracking_no'], 'status': row['status'],
        'latest_event': events[0] if events else None, 'recent_events': events[:3], 'demo': row['demo']}


def _order(c, row):
    items = c.execute(select(s.order_items).where(s.order_items.c.order_id == row['id'])
        .order_by(s.order_items.c.line)).mappings().all()
    return {key: row[key] for key in ('id', 'order_no', 'status', 'paid_amount', 'freight', 'created_at', 'demo')} | {
        'items': [{key: item[key] for key in ('id', 'product_id', 'sku', 'size', 'product_name',
            'qty', 'unit_price', 'line', 'demo')} for item in items], 'shipment': _shipment(c, row['id'])}


def visitor_orders(db, visitor_id, order_no=None):
    with db.transaction() as c:
        owned = select(s.orders).join(s.customers).where(s.customers.c.visitor_id == visitor_id)
        if order_no is not None:
            row = c.execute(owned.where(s.orders.c.order_no == order_no)).mappings().first()
            if not row:
                fail('order_not_found', 404)
            return {'orders': [_order(c, row)], 'total': 1, 'has_more': False, 'demo': True}
        total = c.execute(select(func.count()).select_from(owned.subquery())).scalar_one()
        rows = c.execute(owned.order_by(func.julianday(s.orders.c.created_at).desc(), s.orders.c.id.desc())
            .limit(3)).mappings().all()
        return {'orders': [_order(c, row) for row in rows], 'total': total, 'has_more': total > 3,
            'note': '仅展示最近3单' if total > 3 else '', 'demo': True}


def visitor_shipment(db, visitor_id, order_id):
    with db.transaction() as c:
        row = c.execute(select(s.orders.c.id).join(s.customers).where(s.orders.c.id == order_id,
            s.customers.c.visitor_id == visitor_id)).first()
        if not row:
            fail('order_not_found', 404)
        return {'order_id': order_id, 'shipment': _shipment(c, order_id), 'demo': True}


def admin_orders(db, page=1, page_size=20, status=None):
    if status is not None and status not in ORDER_STATES:
        fail('invalid_order_status', 422)
    with db.transaction() as c:
        query = select(s.orders)
        if status is not None:
            query = query.where(s.orders.c.status == status)
        total = c.execute(select(func.count()).select_from(query.subquery())).scalar_one()
        rows = c.execute(query.order_by(func.julianday(s.orders.c.created_at).desc(), s.orders.c.id.desc())
            .limit(page_size).offset((page-1)*page_size)).mappings().all()
        return {'orders': [_order(c, row) for row in rows], 'total': total,
            'page': page, 'page_size': page_size, 'demo': True}


def inventory(db, product=None, *, precise=False):
    with db.transaction() as c:
        query = select(s.inventory, s.products.c.sku).join(s.products)
        if product is not None:
            query = query.where((s.products.c.sku == product) | (s.products.c.id == product))
        if not precise:
            # Disabled products are not a public inventory catalogue.
            query = query.where(s.products.c.payload['active'].as_boolean() == True)  # noqa: E712
        rows = c.execute(query.order_by(s.products.c.sku, s.inventory.c.size)).mappings().all()
    return {'inventory': [{
        'product_id': row['product_id'], 'sku': row['sku'], 'size': row['size'], 'demo': row['demo'],
        **({'id':row['id'],'qty': row['qty'], 'updated_at': row['updated_at']} if precise else {
            'availability': '暂时缺货' if row['qty'] == 0 else '仅剩个位数' if row['qty'] < 10 else '有货'})
    } for row in rows], 'demo': True}


def router(db, security):
    api = APIRouter(route_class=DemoQueryRoute)

    def visitor(request):
        identity = security.session(request, 'visitor', required=False)
        if identity is None:
            fail('order_not_found', 404)
        return identity

    @api.get('/orders')
    def get_orders(request: Request, order_no: str | None = Query(default=None, min_length=1, max_length=100)):
        return visitor_orders(db, visitor(request), order_no)

    @api.get('/orders/{id}/shipment')
    def get_shipment(id: str, request: Request):
        return visitor_shipment(db, visitor(request), id)

    @api.get('/inventory')
    def get_inventory(request: Request, product: str = Query(min_length=1, max_length=100)):
        visitor(request)
        return inventory(db, product)

    @api.get('/admin/orders')
    def get_admin_orders(request: Request, page: int = Query(default=1, ge=1),
            page_size: int = Query(default=20, ge=1, le=100), status: str | None = None):
        security.admin(request)
        return admin_orders(db, page, page_size, status)

    @api.get('/admin/inventory')
    def get_admin_inventory(request: Request, product: str | None = Query(default=None, max_length=100)):
        security.admin(request)
        return inventory(db, product, precise=True)

    return api
