"""Local usage estimates. Never queries a provider or alters the evaluation ledger."""
from datetime import datetime,timedelta,timezone
from decimal import Decimal
from sqlalchemy import select
from app import storage as s
from app.metrics import SHANGHAI,dt

def record(db,entry):
    allowed=('mode','execution','tokens','seconds','image_count','http_status','error_code','model_requested','model_returned','proxy_alias_accepted','summary','sha256')
    with db.transaction() as c:s.insert(c,s.model_calls,request_id=entry.get('request_id'),created_at=entry['created_at'],payload={k:entry[k] for k in allowed if k in entry})

def report(db,settings,at=None):
    at=at or datetime.now(timezone.utc);local=at.astimezone(SHANGHAI);day=local.replace(hour=0,minute=0,second=0,microsecond=0);month=day.replace(day=1)
    with db.transaction() as c:
        rows=[dict(r) for r in c.execute(select(s.model_calls)).mappings().all()]
        cvs={r['id']:r['payload'] for r in c.execute(select(s.conversations)).mappings().all()}
        requests={r['id']:r['conversation_id'] for r in c.execute(select(s.requests)).mappings().all()}
    def summary(start):
        sample=[r for r in rows if start<=dt(r['created_at'])<=at];cloud=[];mock=demo=0
        for r in sample:
            if r['payload'].get('execution')!='cloud':mock+=1;continue
            p=cvs.get(requests.get(r['request_id']),{})
            if p.get('admin_test') or p.get('demo'):demo+=1;continue
            cloud.append(r)
        total=Decimal(0);unknown=0;tokens=0;breakdown={}
        for r in cloud:
            p=r['payload'];mode=p['mode'];t=p.get('tokens',{});input_tokens=t.get('input_tokens',t.get('prompt_tokens'));output_tokens=t.get('output_tokens',t.get('completion_tokens'))
            rates=[getattr(settings,mode+'_'+k+'_cny_per_million',None) for k in ('input','output')]
            breakdown[mode]=breakdown.get(mode,0)+1
            if any(type(n)is not int or n<0 for n in (input_tokens,output_tokens)) or any(rate is None for rate in rates):unknown+=1;continue
            tokens+=input_tokens+output_tokens;total+=(Decimal(input_tokens)*rates[0]+Decimal(output_tokens)*rates[1])/Decimal(1_000_000)
        return {'calls':len(cloud),'by_mode':breakdown,'mock_calls_excluded':mock,'demo_calls_excluded':demo,'estimate_cny':str(total) if not unknown else None,'known_estimate_cny':str(total),'unknown_cost_calls':unknown,'priced_tokens':tokens}
    conversations={}
    for row in rows:
        if not month<=dt(row['created_at'])<=at:continue
        cid=requests.get(row['request_id'])
        if not cid:continue
        entry=conversations.setdefault(cid,{'conversation_id':cid,'calls':0,'seconds':0.,'image_count':0,'tokens':0,'models':{},'entries':[]})
        payload=row['payload'];entry['calls']+=1;entry['seconds']+=payload.get('seconds',0)
        entry['image_count']+=payload.get('image_count',0)
        tokens=payload.get('tokens',{});entry['tokens']+=tokens.get('total_tokens',tokens.get('input_tokens',tokens.get('prompt_tokens',0))+tokens.get('output_tokens',tokens.get('completion_tokens',0)))
        model=payload.get('model_requested','unknown');entry['models'][model]=entry['models'].get(model,0)+1
        entry['entries'].append({'request_id':row['request_id'],'created_at':row['created_at'],**payload})
    return {'conversations':list(conversations.values()),'timezone':'Asia/Shanghai','today':summary(day),'month':summary(month),'billing_status':'not_reconciled','notice':'仅本库已记录调用；未知用量/单价不计零费用，估算不等于供应商结算。历史评测账本未改动；演示与替身排除。','rates_configured':{mode:all(getattr(settings,mode+'_'+k+'_cny_per_million') is not None for k in ('input','output')) for mode in ('text','vision')}}
