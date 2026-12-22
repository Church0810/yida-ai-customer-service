"""SQLite unit-of-work storage. JSON payloads preserve validated contract snapshots."""
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from uuid import uuid4

from sqlalchemy import (JSON, CheckConstraint, Column, ForeignKey, ForeignKeyConstraint, Integer,
                        MetaData, Numeric, String, Table, UniqueConstraint, create_engine,
                        event, select, text)
from sqlalchemy.pool import StaticPool

metadata = MetaData()

def now():
    return datetime.now(timezone.utc).isoformat()

def new_id():
    return uuid4().hex

def table(name, *columns):
    return Table(name,metadata,Column('id',String,primary_key=True),*columns,
                 Column('payload',JSON,nullable=False,default=dict),
                 Column('created_at',String,nullable=False,default=now))

admins = table('admins',Column('password_hash',String,nullable=False))
sessions = table('sessions',Column('role',String,nullable=False),Column('expires_at',String,nullable=False))
products = table('products',Column('sku',String,unique=True,nullable=False),Column('version',Integer,nullable=False,default=1),Column('price',Numeric(12,2)),CheckConstraint('price IS NULL OR price >= 0'))
product_versions = Table('product_versions',metadata,Column('product_id',ForeignKey('products.id'),primary_key=True),Column('version',Integer,primary_key=True),Column('payload',JSON,nullable=False),Column('created_at',String,nullable=False,default=now))
knowledge = table('knowledge',Column('draft_version',Integer,nullable=False,default=1),Column('online_version',Integer),Column('disabled',Integer,nullable=False,default=0))
knowledge_versions = Table('knowledge_versions',metadata,Column('knowledge_id',ForeignKey('knowledge.id'),primary_key=True),Column('version',Integer,primary_key=True),Column('payload',JSON,nullable=False),Column('created_at',String,nullable=False,default=now))
publications = table('publications',Column('knowledge_id',ForeignKey('knowledge.id'),nullable=False),Column('version',Integer,nullable=False),Column('state',String,nullable=False),Column('fingerprint',String))
conversations = table('conversations',Column('visitor_id',String,nullable=False),Column('state',String,nullable=False,default='ai'),Column('context_version',Integer,nullable=False,default=1))
subjects = table('subjects',Column('conversation_id',ForeignKey('conversations.id'),nullable=False),Column('subject_key',String,nullable=False),UniqueConstraint('conversation_id','subject_key'))
items = table('items',Column('conversation_id',ForeignKey('conversations.id'),nullable=False),Column('item_key',String,nullable=False),Column('product_id',ForeignKey('products.id'),nullable=False),Column('subject_id',ForeignKey('subjects.id'),nullable=False),UniqueConstraint('conversation_id','item_key'))
messages = table('messages',Column('conversation_id',ForeignKey('conversations.id'),nullable=False),Column('role',String,nullable=False))
requests = table('requests',Column('conversation_id',ForeignKey('conversations.id'),nullable=False),Column('state',String,nullable=False),Column('context_version',Integer,nullable=False),Column('sequence',Integer,nullable=False),UniqueConstraint('conversation_id','sequence'))
item_results = table('item_results',Column('request_id',ForeignKey('requests.id'),nullable=False),Column('item_id',ForeignKey('items.id'),nullable=False),UniqueConstraint('request_id','item_id'))
attachments = table('attachments',Column('conversation_id',ForeignKey('conversations.id'),nullable=False),Column('item_id',ForeignKey('items.id')))
observations = table('observations',Column('attachment_id',ForeignKey('attachments.id'),nullable=False),Column('request_id',ForeignKey('requests.id'),nullable=False))
decisions = table('decisions',Column('result_id',ForeignKey('item_results.id'),nullable=False))
imports = table('imports',Column('state',String,nullable=False))
feedback = table('feedback',Column('conversation_id',ForeignKey('conversations.id'),nullable=False),Column('message_id',ForeignKey('messages.id'),nullable=False),UniqueConstraint('conversation_id','message_id'))
human_events = table('human_events',Column('conversation_id',ForeignKey('conversations.id'),nullable=False),Column('action',String,nullable=False))
embedding_cache = table('embedding_cache')
staff_accounts = table('staff_accounts',Column('username',String,nullable=False,unique=True),Column('role',String,nullable=False),Column('password_hash',String,nullable=False),Column('active',Integer,nullable=False,default=1))
shops = table('shops')
audit_events = table('audit_events',Column('actor',String,nullable=False),Column('action',String,nullable=False),Column('object_id',String,nullable=False))
review_requests = table('review_requests',Column('conversation_id',ForeignKey('conversations.id'),nullable=False))
qc_records = table('qc_records',Column('conversation_id',ForeignKey('conversations.id'),nullable=False))
metric_snapshots = table('metric_snapshots',Column('metric_version',String,nullable=False),Column('period_start',String,nullable=False),UniqueConstraint('metric_version','period_start'))
ingest_batches = table('ingest_batches',Column('state',String,nullable=False),Column('fingerprint',String,nullable=False))
ingest_items = table('ingest_items',Column('batch_id',ForeignKey('ingest_batches.id'),nullable=False),Column('row_no',Integer,nullable=False),UniqueConstraint('batch_id','row_no'))
staff_reads = table('staff_reads',Column('conversation_id',ForeignKey('conversations.id'),nullable=False),Column('actor',String,nullable=False),UniqueConstraint('conversation_id','actor'))
notifications = table('notifications',Column('conversation_id',ForeignKey('conversations.id')),Column('kind',String,nullable=False))
staff_preferences = table('staff_preferences')
model_calls = table('model_calls',Column('request_id',String))
moderation_terms = table('moderation_terms',Column('term',String,nullable=False,unique=True),Column('level',String,nullable=False),Column('category',String,nullable=False))
def demo_column():
    return Column('demo',Integer,nullable=False,default=1,server_default='1')


customers = table('customers',Column('visitor_id',String,nullable=False,unique=True),
    Column('nickname_masked',String,nullable=False),Column('phone_masked',String,nullable=False),
    demo_column(),CheckConstraint('demo = 1'))
orders = table('orders',Column('order_no',String,nullable=False,unique=True),
    Column('customer_id',ForeignKey('customers.id'),nullable=False,index=True),
    Column('status',String,nullable=False),Column('paid_amount',Numeric(12,2),nullable=False),
    Column('freight',Numeric(12,2),nullable=False,default=0),demo_column(),
    CheckConstraint("status IN ('paid','shipped','delivered','closed')"),
    CheckConstraint('paid_amount >= 0 AND freight >= 0'),CheckConstraint('demo = 1'))
order_items = table('order_items',Column('order_id',ForeignKey('orders.id'),nullable=False,index=True),
    Column('product_id',ForeignKey('products.id'),nullable=False),Column('sku',String,nullable=False),
    Column('line',Integer,nullable=False),Column('size',String,nullable=False),
    Column('product_name',String,nullable=False),Column('qty',Integer,nullable=False),
    Column('unit_price',Numeric(12,2),nullable=False),demo_column(),
    UniqueConstraint('order_id','line'),UniqueConstraint('order_id','id'),
    CheckConstraint('qty > 0 AND unit_price >= 0 AND line > 0'),CheckConstraint('demo = 1'))
shipments = table('shipments',Column('order_id',ForeignKey('orders.id'),nullable=False,index=True),
    Column('carrier',String,nullable=False),Column('tracking_no',String,nullable=False,unique=True),
    Column('status',String,nullable=False),Column('events',JSON,nullable=False),demo_column(),
    CheckConstraint('demo = 1'))
refund_requests = table('refund_requests',Column('order_id',ForeignKey('orders.id'),nullable=False,index=True),
    Column('item_id',String,nullable=False),Column('reason',String,nullable=False),
    Column('state',String,nullable=False),Column('amount',Numeric(12,2),nullable=False),
    Column('requested_at',String,nullable=False),Column('confirmed_by',String),demo_column(),
    ForeignKeyConstraint(['order_id','item_id'],['order_items.order_id','order_items.id']),
    CheckConstraint("state IN ('draft','submitted','confirmed','rejected','closed')"),
    CheckConstraint('amount >= 0'),CheckConstraint('demo = 1'))
inventory = table('inventory',Column('product_id',ForeignKey('products.id'),nullable=False),
    Column('size',String,nullable=False),Column('qty',Integer,nullable=False),
    Column('updated_at',String,nullable=False,default=now),demo_column(),
    UniqueConstraint('product_id','size'),CheckConstraint('qty >= 0'),CheckConstraint('demo = 1'))
V9 = ['customers','orders','order_items','shipments','refund_requests','inventory']
CURRENT_VERSION = 9

V1 = ['admins','sessions','products','product_versions','knowledge','knowledge_versions','publications','conversations','subjects','items','messages']
V2 = ['requests','item_results','attachments','observations','decisions','imports','feedback','human_events']

class Database:
    def __init__(self, path: Path | str):
        self.path=str(path)
        memory=self.path==':memory:'
        if not memory:
            Path(path).parent.mkdir(parents=True,exist_ok=True)
        self.engine=create_engine('sqlite+pysqlite:///'+self.path,connect_args={'check_same_thread':False,'timeout':5},**({'poolclass':StaticPool} if memory else {}))
        @event.listens_for(self.engine,'connect')
        def pragmas(connection, _):
            connection.execute('PRAGMA foreign_keys=ON')
            connection.execute('PRAGMA busy_timeout=5000')
            connection.execute('PRAGMA journal_mode=WAL')

    def migrate(self, target=CURRENT_VERSION):
        with self.engine.begin() as connection:
            connection.exec_driver_sql('CREATE TABLE IF NOT EXISTS schema_migrations (version INTEGER PRIMARY KEY, applied_at TEXT NOT NULL)')
            versions=set(connection.exec_driver_sql('SELECT version FROM schema_migrations').scalars())
            if versions and max(versions)>CURRENT_VERSION:
                raise RuntimeError('database_version_newer_than_application')
            for version,names in [(1,V1),(2,V2),(3,['embedding_cache']),(4,['staff_accounts','shops','audit_events','review_requests','qc_records','metric_snapshots']),(5,['ingest_batches','ingest_items']),(6,['staff_reads','notifications','staff_preferences']),(7,['model_calls']),(8,['moderation_terms']),(9,V9)]:
                if version in versions or version>target:
                    continue
                for name in names:
                    metadata.tables[name].create(connection,checkfirst=True)
                if version==1:
                    for name in ('product_versions','knowledge_versions'):
                        connection.exec_driver_sql(f"CREATE TRIGGER IF NOT EXISTS immutable_{name} BEFORE UPDATE ON {name} BEGIN SELECT RAISE(ABORT, 'immutable_version'); END")
                if version==3:
                    connection.exec_driver_sql('CREATE VIRTUAL TABLE IF NOT EXISTS knowledge_fts USING fts5(publication_id UNINDEXED, knowledge_id UNINDEXED, version UNINDEXED, chunk_index UNINDEXED, tokens)')
                if version==6:
                    for operation in ('UPDATE','DELETE'):
                        connection.exec_driver_sql(f"CREATE TRIGGER IF NOT EXISTS immutable_metric_snapshots_{operation.lower()} BEFORE {operation} ON metric_snapshots BEGIN SELECT RAISE(ABORT, 'immutable_metric_snapshot'); END")
                if version==8:
                    import json
                    defaults=json.loads((Path(__file__).parent/'data/moderation-defaults.json').read_text(encoding='utf-8'))
                    for row in defaults:
                        term=insert(connection,moderation_terms,**row)
                        insert(connection,audit_events,actor='system',action='moderation_term_bootstrap',object_id=term['id'],payload={'level':row['level'],'category':row['category']})
                if version==9:
                    # Existing v8 databases have no price. Missing prices stay NULL;
                    # immutable product versions and historical payloads are untouched.
                    columns={r[1] for r in connection.exec_driver_sql('PRAGMA table_info(products)')}
                    if 'price' not in columns:
                        connection.exec_driver_sql('ALTER TABLE products ADD COLUMN price NUMERIC(12,2) CHECK (price IS NULL OR price >= 0)')
                connection.exec_driver_sql('INSERT INTO schema_migrations VALUES (?,?)',(version,now()))

    @contextmanager
    def transaction(self):
        with self.engine.begin() as connection:
            yield connection

    def close(self):
        self.engine.dispose()

def insert(connection, target, *, id=None, payload=None, **fields):
    row={'id':id or new_id(),'payload':payload or {},'created_at':now(),**fields}
    connection.execute(target.insert().values(**row))
    return row

def get(connection, target, id):
    row=connection.execute(select(target).where(target.c.id==id)).mappings().first()
    return dict(row) if row else None

def update(connection, target, id, **fields):
    return connection.execute(target.update().where(target.c.id==id).values(**fields)).rowcount
