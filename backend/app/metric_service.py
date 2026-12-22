"""Read-only aggregation and immutable, versioned hourly snapshots."""
from datetime import datetime,timedelta,timezone
import csv
import io
import json
import threading
from sqlalchemy import select
from app import storage as s
from app.metrics import VERSION,SHANGHAI,calculate,dt
from app.workbench import load
from app.security import fail

def source_data(db,demo=False):
    data=load(db)
    # Explicit demo cohort is isolated from operational figures.
    data['conversations']=[cv for cv in data['conversations'] if bool(cv['payload'].get('demo'))==demo]
    ids={cv['id'] for cv in data['conversations']}
    for key in ('messages','events','feedback','qc','requests'):data[key]=[r for r in data[key] if r['conversation_id'] in ids]
    routes={}
    for r in data['requests']:
        for id,trace in r['payload'].get('trace',{}).items():
            if isinstance(trace,dict):routes[(r['id'],id)]=trace.get('route')
    data['routes']=routes
    with db.transaction() as c:
        knowledge={(r['knowledge_id'],r['version']):r['payload'] for r in c.execute(select(s.knowledge_versions)).mappings().all()}
        products={(r['product_id'],r['version']):r['payload'] for r in c.execute(select(s.product_versions)).mappings().all()}
    def valid(citation):
        key=(citation.get('knowledge_id'),citation.get('version'))
        if citation.get('source_type')=='product':
            from app.products import size_citation
            product=products.get(key)
            if not product:return False
            expected=size_citation(db,*key).model_dump(mode='json')
            return all(citation.get(k)==expected[k] for k in ('title','excerpt','source'))
        k=knowledge.get(key)
        return bool(k and citation.get('excerpt') and citation['excerpt'] in k['body'] and citation.get('title')==k['title'])
    data['valid_citation']=valid
    return data

def interval(start=None,end=None,days=1,at=None):
    at=at or datetime.now(timezone.utc)
    if days not in (1,7,30):fail('metric_period_invalid',422)
    try:
        end=dt(end) if end else at
        start=dt(start) if start else end.astimezone(SHANGHAI).replace(hour=0,minute=0,second=0,microsecond=0)-timedelta(days=days-1)
    except (ValueError,TypeError):fail('metric_date_invalid',422)
    if start>=end or (end-start).total_seconds()>366*86400:fail('metric_period_invalid',422)
    return start,end

def report(db,start=None,end=None,days=1,demo=False,at=None,actor=None):
    at=at or datetime.now(timezone.utc);start,end=interval(start,end,days,at)
    data=source_data(db,demo);result=calculate(data,start,end,at,actor)
    result['demo']=demo
    # Trends recompute numerators and denominators from raw data, never average ratios.
    result['period_days']=days
    previous=calculate(data,start-(end-start),start,at,actor)
    result['comparison']={'period_start':previous['period_start'],'period_end':previous['period_end'],'method':'前一等长时段；比率差按百分点，不除以零基线','cards':{}}
    result['cards']={key:result['metrics'][key] for key in ('M-01','M-08','M-09')}
    result['cards']['after_sales_share']=result['after_sales_share']
    for key,current in result['cards'].items():
        prior=previous['after_sales_share'] if key=='after_sales_share' else previous['metrics'][key]
        result['comparison']['cards'][key]={'previous':prior,'delta_pp':100*(current['value']-prior['value']) if current['value'] is not None and prior['value'] is not None else None}
    result['empty_reason']='当前统计时段没有有效买家会话；测试、机器人与所选数据分组以外的会话被排除。' if not result['effective_sessions'] else None
    result['trend_min_samples']=2
    trend=[];cursor=start
    while cursor<min(end,at):
        boundary=min(end,at,cursor.astimezone(SHANGHAI).replace(hour=0,minute=0,second=0,microsecond=0)+timedelta(days=1))
        day=calculate(data,cursor,boundary,at,actor)
        trend.append({'date':cursor.astimezone(SHANGHAI).date().isoformat(),'effective_sessions':day['effective_sessions'],'sample_insufficient':day['effective_sessions']<result['trend_min_samples'],'metrics':{k:day['metrics'][k] for k in ('M-01','M-03','M-05','M-08','M-09')}})
        cursor=boundary
    result['trend']=trend
    return result

def snapshot(db,hour=None,at=None,demo=False):
    at=at or datetime.now(timezone.utc)
    try:hour=dt(hour) if hour else at.astimezone(SHANGHAI).replace(minute=0,second=0,microsecond=0)-timedelta(hours=1)
    except (ValueError,TypeError):fail('metric_date_invalid',422)
    hour=hour.astimezone(SHANGHAI).replace(minute=0,second=0,microsecond=0)
    end=hour+timedelta(hours=1)
    if end>at:fail('snapshot_hour_incomplete',409)
    version=VERSION+('-demo' if demo else '')
    key=hour.isoformat()
    with db.transaction() as c:
        old=c.execute(select(s.metric_snapshots).where(s.metric_snapshots.c.metric_version==version,s.metric_snapshots.c.period_start==key)).mappings().first()
    if old:return dict(id=old['id'],metric_version=version,period_start=key,payload=old['payload'],reused=True)
    result=report(db,hour,end,demo=demo,at=end)
    with db.transaction() as c:
        c.exec_driver_sql('BEGIN IMMEDIATE')
        old=c.execute(select(s.metric_snapshots).where(s.metric_snapshots.c.metric_version==version,s.metric_snapshots.c.period_start==key)).mappings().first()
        if old:return dict(id=old['id'],metric_version=version,period_start=key,payload=old['payload'],reused=True)
        row=s.insert(c,s.metric_snapshots,metric_version=version,period_start=key,payload=result)
    return dict(id=row['id'],metric_version=version,period_start=key,payload=result,reused=False)

def snapshots(db):
    with db.transaction() as c:rows=c.execute(select(s.metric_snapshots).order_by(s.metric_snapshots.c.period_start.desc()).limit(1000)).mappings().all()
    return [dict(r) for r in rows]

def csv_bytes(result):
    output=io.StringIO(newline='');writer=csv.writer(output)
    writer.writerow(['metric_version','demo','period_start','period_end','metric_id','name','value','definition','exclusions'])
    for definition in result['definitions']:
        key=definition['id'];value=result['metrics'][key]
        writer.writerow([result['metric_version'],result['demo'],result['period_start'],result['period_end'],key,definition['name'],json.dumps(value,ensure_ascii=False),definition['formula'],definition['exclusions']])
    return ('\ufeff'+output.getvalue()).encode('utf-8')

class SnapshotClock:
    def __init__(self,db,settings=None):self.db=db;self.settings=settings;self.stop=threading.Event();self.thread=None;self.last_error=None
    def tick(self,at=None):
        try:
            from app.human import dispatch_waiting
            dispatch_waiting(self.db,self.settings.staff_max_concurrent if self.settings else 5,at)
            from app.publication import activate_due
            activate_due(self.db,at)
            snapshot(self.db,at=at)
            if self.settings:
                from app.video import purge_expired_frames
                purge_expired_frames(self.db,self.settings)
            self.last_error=None
        except Exception as exc:self.last_error=type(exc).__name__
    def start(self):
        self.thread=threading.Thread(target=self.run,daemon=True,name='yida-hourly-metrics');self.thread.start()
    def run(self):
        while not self.stop.wait(60):self.tick()
    def close(self):
        self.stop.set()
        if self.thread:self.thread.join(timeout=5)
