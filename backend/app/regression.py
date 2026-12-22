"""Compare supplied, executed local retrieval reports; never executes a cloud call."""
import hashlib
import json
from app.security import fail
from app import storage as s

def compare(db,before,after,actor):
    def rows(report):
        values=report.get('rows',[])
        if not values or len(values)>1000:fail('regression_rows_invalid',422)
        if any(not isinstance(r,dict) or not all(k in r for k in ('id','query','expected','selected')) for r in values):fail('regression_rows_invalid',422)
        mapped={r['id']:r for r in values}
        if len(mapped)!=len(values):fail('regression_duplicate_case',422)
        return mapped
    b,a=rows(before),rows(after)
    if b.keys()!=a.keys() or not before.get('source_sha256') or before.get('source_sha256')!=after.get('source_sha256'):fail('regression_cohort_mismatch',422)
    result=[]
    for id,old in b.items():
        new=a[id]
        if any(old.get(k)!=new.get(k) for k in ('query','expected','product','category')):fail('regression_cohort_mismatch',422)
        def good(r):return bool(set(r['expected']) & set(r['selected'][:5])) if r['expected'] else not r['selected']
        result.append({'id':id,'query':old['query'],'before':good(old),'after':good(new),'before_selected':old['selected'],'after_selected':new['selected']})
    digests=[hashlib.sha256(json.dumps(r,sort_keys=True,ensure_ascii=False).encode()).hexdigest() for r in (before,after)]
    payload={'source_sha256':before['source_sha256'],'report_sha256':digests,'rows':result,'before_passed':sum(r['before'] for r in result),'after_passed':sum(r['after'] for r in result),'total':len(result),'scope':'同批本地检索回归；不代表真实模型或人工验收'}
    with db.transaction() as c:record=s.insert(c,s.audit_events,actor=actor,action='regression_comparison',object_id=before['source_sha256'],payload=payload)
    return {'id':record['id'],**payload}
