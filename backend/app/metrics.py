"""Deterministic metric definitions; no model, database writes or fabricated labels."""
from datetime import datetime,timedelta,timezone
import math
import re

VERSION='sdd-metrics-v2'
SHANGHAI=timezone(timedelta(hours=8))
DEFINITIONS=[
 ('M-01','会话响应率','有首次有效回复的会话数 ÷ 有效会话数','至少一条买家消息；同买家30分钟归并；排除测试/机器人/系统'),
 ('M-02','消息响应率（仅辅助导出）','已回复的买家消息数 ÷ 买家消息数','每条回复只配对此前最近未回复消息；不进主卡'),
 ('M-03','5分钟人工响应率','等待人工后300秒内首次人工回复会话 ÷ 需人工会话','仅进入等待人工的会话；AI回复不计'),
 ('M-04','首响时长','首条有效回复 − 买家首条消息','AI/人工分列P50/P95；单位秒'),
 ('M-05','平均响应时长','回复间隔总秒数 ÷ 被回复消息数','跨日只计回复当日部分；可按坐席筛选'),
 ('M-06','超时未响应会话数','超过AI60秒或人工180秒仍无回复的会话数','已结束排除；有效业务回复才解除等待'),
 ('M-07','无人接待总时长','等待人工至接管或统计截止的总秒数','多次等待分段；结束会话截断'),
 ('M-08','AI独立解决率','明确已解决、无接管/转接/差评的AI会话 ÷ 有效会话','未转人工不等于解决；必须已结束且原因已解决'),
 ('M-09','转人工率','至少一次等待人工的会话 ÷ 有效会话','主动申请与系统触发分列'),
 ('M-10','一次解决率','7天内未再次咨询同问题的会话 ÷ 已解决会话','同买家+商品+归一化问题；观察不足7天返回待观察'),
 ('M-11','满意度','有帮助数 ÷ 反馈数','展示样本数；小于30标注样本不足'),
 ('M-12','知识引用支持率','有可核查引用的事实回答 ÷ 事实回答','结构来源支持检查；不替代人工语义判分'),
 ('M-13','政策判定准确率','与人工标签一致的判定 ÷ 已标注判定','退/换分列；无人工标签返回空'),
 ('M-14','识图检出率','正确检出缺陷图 ÷ 有缺陷标注图','破损/污渍分列；只用人工标注实际观察'),
 ('M-15','识图误报率','误判为缺陷的正常图 ÷ 正常标注图','印花/阴影等正常；未知标签排除'),
 ('M-16','尺码推荐准确率','人工确认接受推荐的样本 ÷ 已评价推荐样本','未反馈不推定接受；需真实结果或明确人工评价'),
 ('M-17','退换咨询会话数','至少一条买家消息为售后意图的有效会话数；30分钟会话归并与M01一致','排除测试、机器人、仅售前；含通用售后流程咨询'),
 ('M-18','退换判定分布','每个会话/咨询项/动作的最后一次已完成判定，按eligible/ineligible/need_info/human_review计数；退换分列','排除未完成请求；同项退与换是两个独立判定，不合成资格结论'),
 ('M-19','政策不满足原因 Top5','最终ineligible判定中decisive_fields对应且check=not_met的字段次数，降序前5','未知条件不计；同一最终判定同一字段只计一次'),
 ('M-20','敏感词拦截率','含BLOCK请求的有效会话数 ÷ 有效会话数；30分钟会话归并与M01一致','PASS/WARN不入分子；排除测试、机器人'),
]

def dt(value):
    value=datetime.fromisoformat(value) if isinstance(value,str) else value
    return value.replace(tzinfo=timezone.utc) if value.tzinfo is None else value

def ratio(n,d):return dict(value=n/d if d else None,numerator=n,denominator=d)

def quantile(values,p):
    if not values:return None
    values=sorted(values);pos=(len(values)-1)*p;lo=math.floor(pos);hi=math.ceil(pos)
    return values[lo]+(values[hi]-values[lo])*(pos-lo)

def valid_reply(message):
    p=message['payload']
    if p.get('welcome') or p.get('robot') or p.get('technical_error'):return False
    if message['role'] in ('human','staff'):return bool(p.get('text','').strip())
    if message['role']!='assistant':return False
    general=p.get('answer',{}).get('general')
    if general and general.get('status')!='failed' and not general.get('error_code') and general.get('body','').strip():return True
    return any(i.get('status')!='failed' and not i.get('error_code') and i.get('body','').strip() for i in p.get('answer',{}).get('items',[]))

def problem_key(cv,messages):
    if cv['payload'].get('problem_key'):return cv['payload']['problem_key']
    text=next((m['payload'].get('text','') for m in messages if m['role']=='user'),'')
    products=sorted({i['product_id'] for m in messages for i in m['payload'].get('items',[])})
    return '|'.join(products)+':'+re.sub(r'[\W_]+','',text.lower())

def groups_for(conversations,messages,end):
    messages=[m for m in messages if dt(m['created_at'])<end]
    groups=[]
    by_visitor={}
    for cv in conversations:
        if cv['payload'].get('admin_test') or cv['payload'].get('robot'):continue
        ms=sorted([m for m in messages if m['conversation_id']==cv['id']],key=lambda m:(dt(m['created_at']),m['id']))
        users=[m for m in ms if m['role']=='user' and not m['payload'].get('robot')]
        if not users:continue
        row=dict(cv=cv,messages=ms,users=users,first=dt(users[0]['created_at']),last=dt(users[-1]['created_at']))
        by_visitor.setdefault(cv['visitor_id'],[]).append(row)
    for visitor,rows in by_visitor.items():
        current=None
        for row in sorted(rows,key=lambda r:r['first']):
            if current is None or (row['first']-current['last']).total_seconds()>1800:
                current=dict(visitor=visitor,rows=[],first=row['first'],last=row['last']);groups.append(current)
            current['rows'].append(row);current['last']=max(current['last'],row['last'])
    return groups

def waiting_intervals(events,end,start=None):
    total=0.;waiting=None
    for e in sorted(events,key=lambda e:(dt(e['created_at']),e['id'])):
        at=dt(e['created_at'])
        if at>end:continue
        if e['action'] in ('review','auto_review') and waiting is None:waiting=at
        elif e['action'] in ('takeover','resume','end') and waiting is not None:
            total+=max(0,(at-max(waiting,start or waiting)).total_seconds());waiting=None
    if waiting:total+=max(0,(end-max(waiting,start or waiting)).total_seconds())
    return total

def state_at(cv,events,at):
    history=sorted([e for e in events if e['conversation_id']==cv['id'] and e['action']!='reply'],key=lambda e:(dt(e['created_at']),e['id']))
    before=[e for e in history if dt(e['created_at'])<=at]
    if before:return before[-1]['payload'].get('to') or {'review':'waiting_human','auto_review':'waiting_human','takeover':'human','resume':'ai','end':'ended'}.get(before[-1]['action'],'ai')
    # A reply event does not imply a transition. Replay transition events only.
    return 'ai' if history else cv['state']

def timeout_for(cv,messages,events,at,ai_seconds=60,human_seconds=180):
    ms=sorted([m for m in messages if m['conversation_id']==cv['id'] and dt(m['created_at'])<=at],key=lambda m:(dt(m['created_at']),m['id']))
    users=[m for m in ms if m['role']=='user']
    state=state_at(cv,[e for e in events if e['action']!='reply'],at)
    if state=='ended' or not users:return None
    last=users[-1];stamp=dt(last['created_at'])
    if any(valid_reply(m) and dt(m['created_at'])>=stamp for m in ms):return None
    manual=state in ('human','waiting_human')
    if manual:
        waits=[dt(e['created_at']) for e in events if e['conversation_id']==cv['id'] and e['action'] in ('review','auto_review') and dt(e['created_at'])<=at]
        if waits:stamp=max(stamp,max(waits))
    elapsed=max(0,(at-stamp).total_seconds());threshold=human_seconds if manual else ai_seconds
    return dict(seconds=elapsed,threshold=threshold,kind='human' if manual else 'ai') if elapsed>threshold else None

def calculate(data,start,end,at=None,actor=None):
    start,end=dt(start),dt(end);at=dt(at or end);end=min(end,at)
    conversations=data['conversations'];messages=data['messages'];events=[e for e in data['events'] if dt(e['created_at'])<end]
    all_groups=groups_for(conversations,messages,end)
    groups=[g for g in all_groups if start<=g['first']<end]
    responded=human_needed=human_fast=ai_solved=transferred=active_transfer=auto_transfer=0
    ai_frt=[];human_frt=[];art=[];reply_count=user_count=0;waiting_total=0.;fact_count=supported_count=0;zero_queries=[];retrieval_hits=retrieval_total=0
    resolved=[]
    for g in groups:
        rows=g['rows'];ids={r['cv']['id'] for r in rows}
        ms=sorted([m for r in rows for m in r['messages']],key=lambda m:(dt(m['created_at']),m['id']))
        users=[m for m in ms if m['role']=='user' and not m['payload'].get('robot')]
        replies=[m for m in ms if valid_reply(m)]
        responded+=bool(replies);user_count+=len(users)
        ge=[e for e in events if e['conversation_id'] in ids]
        waits=[e for e in ge if e['action'] in ('review','auto_review')]
        human_needed+=bool(waits);transferred+=bool(waits)
        active_transfer+=any(e['action']=='review' for e in waits);auto_transfer+=any(e['action']=='auto_review' for e in waits)
        for role,values in [('assistant',ai_frt),('human',human_frt)]:
            first=next((m for m in replies if m['role'] in (('human','staff') if role=='human' else (role,))),None)
            if first:values.append(max(0,(dt(first['created_at'])-g['first']).total_seconds()))
        if waits:
            wait=min(dt(e['created_at']) for e in waits)
            hr=next((m for m in replies if m['role'] in ('human','staff') and dt(m['created_at'])>=wait),None)
            human_fast+=bool(hr and (dt(hr['created_at'])-wait).total_seconds()<=300)
        for row in rows:
            pending=[]
            for m in row['messages']:
                if m['role']=='user' and not m['payload'].get('robot'):pending.append(m)
                elif valid_reply(m) and pending:
                    pending=[];reply_count+=1
        feedback=[f for f in data['feedback'] if f['conversation_id'] in ids and dt(f['created_at'])<=end]
        ended=[e for e in ge if e['action']=='end']
        latest_end=max(ended,key=lambda e:dt(e['created_at'])) if ended else None
        solved=bool(latest_end and all(state_at(r['cv'],data['events'],end)=='ended' for r in rows) and all(e['payload'].get('reason')=='resolved' for e in ended))
        if solved:
            resolved.append((g,dt(latest_end['created_at'])))
            ai_solved+=bool(any(m['role']=='assistant' for m in replies) and not waits and not any(e['action']=='takeover' for e in ge) and not any(m['role'] in ('human','staff') for m in replies) and not any(f['payload'].get('helpful') is False for f in feedback))
        for m in replies:
            for result in m['payload'].get('answer',{}).get('items',[]):
                if result.get('status')!='answered':continue
                route=data.get('routes',{}).get((m['payload']['answer'].get('request_id'),result['item_id']))
                if route in ('style','boundary') and not result.get('citations'):continue
                fact_count+=1
                supported_count+=bool(result.get('citations') and all(data.get('valid_citation',lambda c:False)(c) for c in result['citations']))
        for m in ms:
            for result in m['payload'].get('answer',{}).get('items',[]):
                route=data.get('routes',{}).get((m['payload']['answer'].get('request_id'),result['item_id']))
                if route in ('faq','rag','no_match'):
                    retrieval_total+=1;retrieval_hits+=bool(result.get('citations'))
                if route=='no_match':zero_queries.append(next((u['payload'].get('text','') for u in users if u['payload'].get('request_id')==m['payload']['answer'].get('request_id')),''))
    # Current unresolved service work includes old conversations still waiting.
    eligible_cv=[r['cv'] for g in all_groups for r in g['rows']]
    timeouts=[{'conversation_id':cv['id'],**t} for cv in eligible_cv if (t:=timeout_for(cv,messages,data['events'],end))]
    # Duration metrics belong to the response/wait interval, even for an older session.
    for cv in eligible_cv:
        waiting_total+=waiting_intervals([e for e in events if e['conversation_id']==cv['id']],end,start)
        pending=[]
        for m in sorted([m for m in messages if m['conversation_id']==cv['id'] and dt(m['created_at'])<end],key=lambda m:(dt(m['created_at']),m['id'])):
            if m['role']=='user' and not m['payload'].get('robot'):pending.append(m)
            elif valid_reply(m) and pending:
                last=pending[-1];pending=[]
                if dt(m['created_at'])<start or (actor and m['payload'].get('actor')!=actor):continue
                day_start=dt(m['created_at']).astimezone(SHANGHAI).replace(hour=0,minute=0,second=0,microsecond=0)
                art.append(max(0,(dt(m['created_at'])-max(dt(last['created_at']),day_start,start)).total_seconds()))
    n=len(groups);cohort_ids={r['cv']['id'] for g in groups for r in g['rows']}
    # Reuse the production intent classifier; no independent keyword verdicts.
    from app.replies import after_sales_intent
    after_count=blocked_count=0;final={}
    requests={r['id']:r for r in data.get('requests',[])}
    for group in groups:
        users=[m for r in group['rows'] for m in r['users']]
        def after_message(m):
            intent=after_sales_intent(m['payload'].get('text',''))
            rid=m['payload'].get('request_id')
            trace_after=any(req==rid and route=='after_sales' for (req,_),route in data.get('routes',{}).items())
            return bool(intent.actions or intent.general or intent.progress or trace_after)
        after_count+=any(after_message(m) for m in users)
        blocked_count+=any(requests.get(m['payload'].get('request_id'),{}).get('payload',{}).get('screening',{}).get('outcome')=='BLOCK' for m in users)
        replies=sorted([m for r in group['rows'] for m in r['messages'] if m['role']=='assistant'],key=lambda m:(dt(m['created_at']),m['id']))
        for message in replies:
            answer=message['payload'].get('answer',{});request=requests.get(answer.get('request_id'))
            if not request or request['state']!='completed':continue
            for item in answer.get('items',[]):
                for action in ('exchange','return_goods'):
                    decision=item.get(action)
                    if decision and decision.get('status') in ('eligible','ineligible','need_info','human_review'):
                        final[(message['conversation_id'],item['item_id'],action)]=decision
    from collections import Counter
    distribution=Counter(d['status'] for d in final.values());reasons=Counter()
    by_action={action:dict(Counter(d['status'] for (_,_,a),d in final.items() if a==action)) for action in ('exchange','return_goods')}
    for decision in final.values():
        if decision['status']!='ineligible':continue
        decisive=set(decision.get('decisive_fields',[]))
        reasons.update({c['field'] for c in decision.get('checks',[]) if c['field'] in decisive and c.get('result')=='not_met'})
    fs=[f for f in data['feedback'] if f['conversation_id'] in cohort_ids and dt(f['created_at'])<=end]
    qcs=[q for q in data.get('qc',[]) if q['conversation_id'] in cohort_ids and dt(q['created_at'])<=end]
    # Only the latest annotation per actual message/item/image/category counts.
    latest={}
    for q in sorted(qcs,key=lambda q:(dt(q['created_at']),q['id'])):
        p=q['payload'];latest[(p.get('message_id'),p.get('item_id'),p.get('image_id'),p.get('kind'),p.get('action'))]=p
    general_messages={m['id'] for m in messages if m['payload'].get('answer',{}).get('general_only')}
    qc=[p for p in latest.values() if not (p.get('kind')=='policy' and p.get('message_id') in general_messages)];policies={};images={}
    for action in ('exchange','return_goods'):
        rows=[q for q in qc if q.get('kind')=='policy' and q.get('action')==action]
        policies[action]=ratio(sum(q['actual']==q['expected'] for q in rows),len(rows))
    for defect in ('damage','stain'):
        rows=[q for q in qc if q.get('kind')=='image' and defect in q.get('expected_findings',[])]
        images[defect]=ratio(sum(defect in q.get('actual_findings',[]) for q in rows),len(rows))
    normal=[q for q in qc if q.get('kind')=='image' and q.get('expected_findings')==['no_clear_defect']]
    sizes=[q for q in qc if q.get('kind')=='size']
    once=0;pending_observation=0
    future_groups=groups_for(conversations,messages,at)
    for g,finished in resolved:
        if finished+timedelta(days=7)>at:pending_observation+=1;continue
        keys={problem_key(r['cv'],r['messages']) for r in g['rows']}
        repeat=any(other['visitor']==g['visitor'] and finished<other['first']<=finished+timedelta(days=7) and keys & {problem_key(r['cv'],r['messages']) for r in other['rows']} for other in future_groups)
        once+=not repeat
    m10=ratio(once,len(resolved))
    if pending_observation:m10['value']=None
    m10['pending_observation']=pending_observation
    metrics={
        'M-01':ratio(responded,n),'M-02':ratio(reply_count,user_count),'M-03':ratio(human_fast,human_needed),
        'M-04':{'ai':dict(p50=quantile(ai_frt,.5),p95=quantile(ai_frt,.95),samples=len(ai_frt)),'human':dict(p50=quantile(human_frt,.5),p95=quantile(human_frt,.95),samples=len(human_frt)),'unit':'seconds'},
        'M-05':dict(value=sum(art)/len(art) if art else None,total_seconds=sum(art),samples=len(art),unit='seconds'),
        'M-06':dict(value=len(timeouts),conversations=timeouts),'M-07':dict(value=waiting_total,unit='seconds'),
        'M-08':ratio(ai_solved,n),'M-09':{**ratio(transferred,n),'buyer_requested':active_transfer,'automatic':auto_transfer},
        'M-10':m10,'M-11':{**ratio(sum(f['payload'].get('helpful') is True for f in fs),len(fs)),'sample_insufficient':len(fs)<30},
        'M-12':ratio(supported_count,fact_count),'M-13':policies,'M-14':images,
        'M-15':ratio(sum(bool({'damage','stain'} & set(q.get('actual_findings',[]))) for q in normal),len(normal)),
        'M-16':ratio(sum(q.get('accepted') is True for q in sizes),len(sizes)),
        'M-17':dict(value=after_count if n else None,samples=n),
        'M-18':dict(counts={k:distribution[k] for k in ('eligible','ineligible','need_info','human_review')},by_action=by_action,samples=len(final)),
        'M-19':dict(rows=[dict(field=k,count=v) for k,v in sorted(reasons.items(),key=lambda x:(-x[1],x[0]))[:5]],samples=sum(reasons.values())),
        'M-20':ratio(blocked_count,n),
    }
    counts=CounterLike(zero_queries)
    return dict(metric_version=VERSION,period_start=start.isoformat(),period_end=end.isoformat(),timezone='Asia/Shanghai',metrics=metrics,
                definitions=[dict(id=id,name=name,formula=formula,exclusions=note) for id,name,formula,note in DEFINITIONS],
                effective_sessions=n,general_only_sessions=sum(all(u['payload'].get('general_only',False) for r in g['rows'] for u in r['users']) for g in groups),waiting_human=sum(state_at(cv,data['events'],end)=='waiting_human' for cv in eligible_cv),zero_results=counts,
                knowledge_hit_rate=ratio(retrieval_hits,retrieval_total),
                after_sales_share=ratio(after_count,n),
                limitation='M12为结构来源核查；M13–16无人工/结果样本时为空，不证明真实模型准确率。')

def CounterLike(values):
    from collections import Counter
    return [{'query':q,'count':n} for q,n in Counter(q for q in values if q).most_common(20)]
