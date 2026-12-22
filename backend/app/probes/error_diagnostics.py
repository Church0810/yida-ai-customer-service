"""Fixed diagnostic hints from untrusted errors; never return upstream prose."""
import re

ERROR_CODES = frozenset({
    'server_error', 'internal_server_error', 'upstream_error',
    'rate_limit_exceeded', 'rate_limit_error', 'insufficient_quota',
    'invalid_request_error', 'invalid_request', 'unsupported_parameter',
    'model_not_found', 'authentication_error', 'invalid_api_key',
    'permission_denied', 'timeout', 'request_timeout',
    'no_available_channel', 'no_available_account',
})


def category_hint(text):
    text = text.lower()
    for category, terms in (
        ('no_available_channel', ('no available account', 'no available channel', 'no healthy upstream', 'no_available_account', 'no_available_channel', '没有可用渠道', '无可用账号')),
        ('upstream_auth', ('invalid api key', 'invalid_api_key', 'token expired', 'authentication_error', 'unauthorized')),
        ('quota_or_rate_limit', ('insufficient_quota', 'rate_limit', 'rate limit', 'quota exceeded')),
        ('unsupported_request', ('unsupported', 'invalid_request', 'invalid parameter', 'not supported', 'model_not_found')),
        ('upstream_connection', ('connection refused', 'dial tcp', 'tls handshake', 'upstream connect error')),
        ('upstream_timeout', ('timed out', 'timeout', 'deadline exceeded')),
        ('upstream_failure', ('upstream_error', 'upstream error', 'bad gateway', 'server_error')),
    ):
        if any(term in text for term in terms):
            return category
    return 'unspecified'


def safe_trace(value, secrets=()):
    return (isinstance(value, str) and re.fullmatch(r'[A-Za-z0-9_.:-]{1,120}', value)
            and not value.lower().startswith('sk-') and not any(s and s in value for s in secrets))


def header_diagnostics(response, diagnostics, secrets=()):
    if diagnostics is None:
        return
    diagnostics.update(http_status=response.status_code, category_is_upstream_hint=True)
    for header in ('x-request-id', 'request-id', 'x-trace-id', 'cf-ray'):
        value = response.headers.get(header, '')
        if safe_trace(value, secrets):
            diagnostics.setdefault('trace_ids', {})[header] = value


def stream_failure_diagnostics(event, diagnostics, secrets=()):
    if diagnostics is None:
        return
    # Only inspect selected bounded fields, never serialize the response/output.
    response = event.get('response')
    nodes = [event]
    if isinstance(response, dict):
        nodes.append(response)
    nodes += [node['error'] for node in list(nodes) if isinstance(node.get('error'), dict)]
    hints = []
    codes = []
    for node in nodes:
        for name in ('code', 'type', 'message'):
            value = node.get(name)
            if isinstance(value, str):
                hints.append(value[:16384])
                if name in ('code', 'type') and value in ERROR_CODES:
                    codes.append(value)
        for name in ('request_id', 'trace_id'):
            value = node.get(name)
            if safe_trace(value, secrets):
                diagnostics.setdefault('trace_ids', {})['event_' + name] = value
    diagnostics.update(response_kind='sse', terminal_event=event['type'],
                       upstream_category=category_hint('\n'.join(hints)), category_is_upstream_hint=True)
    if codes:
        diagnostics['upstream_error_code'] = codes[0]
    if event['type'] == 'response.incomplete' and isinstance(response, dict):
        details = response.get('incomplete_details')
        reason = details.get('reason') if isinstance(details, dict) else None
        if reason in ('max_output_tokens', 'content_filter'):
            diagnostics['incomplete_reason'] = reason
