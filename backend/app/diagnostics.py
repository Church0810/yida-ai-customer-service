"""Read-only request diagnostics. Never echo unknown upstream strings or traces."""
from collections import Counter

GROUPS={
    'timeout':('请求或模型处理超时；没有自动重试。',{'request_timeout','cloud_timeout'}),
    'rate_limit':('模型服务限流；没有自动重试。',{'cloud_rate_limited','inference_busy'}),
    'response_validation':('模型响应不完整或校验失败；未作为可信模型结果。',{'response_invalid','response_blank','response_incomplete','response_too_large','response_image_mismatch','response_item_mismatch','response_model_label_mismatch'}),
    'upstream':('模型服务拒绝或处理失败；具体上游原因尚不能确认。',{'cloud_service_error','cloud_stream_failed','cloud_request_rejected','cloud_vision_unsupported','response_refused'}),
    'network':('连接模型服务失败；未自动重试。',{'cloud_network_error','cloud_redirect_blocked'}),
    'configuration':('服务配置或本地模型未就绪。',{'cloud_auth_failed','cloud_permission_denied','cloud_key_missing','cloud_key_invalid','cloud_model_missing','cloud_model_invalid','cloud_model_unavailable','cloud_endpoint_not_allowed','local_model_missing','local_model_not_warmed','local_model_not_ready','local_model_corrupt','local_inference_failed','local_vector_invalid','local_input_too_long','local_chunk_failed','index_rebuild_required'}),
    'budget':('云端未获准、费用未核清或本批已停止；没有继续调用。',{'cloud_calls_disabled','cloud_budget_not_approved','cloud_budget_exhausted','cloud_balance_insufficient','cloud_batch_stopped','evaluation_budget_stopped','evaluation_billing_unreconciled'}),
    'context':('会话、知识或上下文变化，本次旧结果已取消或失效。',{'knowledge_changed','context_version_conflict','cancelled','interrupted'}),
    'processing':('本次处理异常；可按请求编号排查，未显示内部错误。',{'processing_failed'}),
}


def safe_error(code):
    for category,(message,codes) in GROUPS.items():
        if code in codes:return {'code':code,'category':category,'message':message}
    return {'code':'other','category':'other','message':'本次处理出现未分类异常，请按请求编号核查。'}


def request_diagnostic(row):
    payload=row.get('payload') or {}
    errors=[]
    if payload.get('error') not in (None,'human_only'):errors.append(payload['error'])
    if row['state'] in ('cancelled','interrupted'):errors.append(row['state'])
    for trace in (payload.get('trace') or {}).values():
        if not isinstance(trace,dict):continue
        if trace.get('wording_error'):errors.append(trace['wording_error'])
        for field in ('policy_retrieval','retrieval'):
            if isinstance(trace.get(field),dict) and trace[field].get('error'):errors.append(trace[field]['error'])
    for item in (payload.get('answer') or {}).get('items',[]):
        if item.get('error_code'):errors.append(item['error_code'])
    unique={}
    for error in errors:
        entry=safe_error(error if isinstance(error,str) else 'other')
        unique.setdefault(entry['code'],entry)
    return list(unique.values())


def category_counts(requests):
    counts=Counter()
    for row in requests:
        counts.update({entry['category'] for entry in request_diagnostic(row)})
    return dict(sorted(counts.items()))


def safe_trace(value):
    if isinstance(value,dict):
        return {key:(safe_error(item if isinstance(item,str) else 'other')['code'] if key in ('error','error_code','wording_error') else safe_trace(item)) for key,item in value.items()}
    if isinstance(value,list):return [safe_trace(item) for item in value]
    return value
