"""Bounded response readers. Never retain SSE deltas or reasoning in probe output."""

import json
import time
from collections.abc import Iterator

import httpx

from .errors import ProbeError
from .error_diagnostics import header_diagnostics, stream_failure_diagnostics

MAX_RESPONSE_BYTES = 1_000_000


def bounded_chunks(response: httpx.Response, *, deadline: float) -> Iterator[bytes]:
    size = 0
    for chunk in response.iter_bytes():
        if time.monotonic() >= deadline:
            raise ProbeError("cloud_timeout")
        size += len(chunk)
        if size > MAX_RESPONSE_BYTES:
            raise ProbeError("response_too_large")
        yield chunk


def read_json_body(response: httpx.Response, *, deadline: float) -> dict:
    try:
        body = json.loads(b"".join(bounded_chunks(response, deadline=deadline)))
    except (ValueError, UnicodeError):
        raise ProbeError("response_invalid") from None
    if not isinstance(body, dict):
        raise ProbeError("response_invalid")
    return body


def _event(data: list[str], diagnostics=None, secrets=()) -> dict | None:
    if not data:
        return None
    text = "\n".join(data)
    if text == "[DONE]":
        raise ProbeError("response_incomplete")
    try:
        event = json.loads(text)
    except ValueError:
        raise ProbeError("response_invalid") from None
    if not isinstance(event, dict):
        raise ProbeError("response_invalid")
    kind = event.get("type")
    if kind in {"response.failed", "error"}:
        stream_failure_diagnostics(event, diagnostics, secrets)
        raise ProbeError("cloud_stream_failed")
    if kind == "response.incomplete":
        stream_failure_diagnostics(event, diagnostics, secrets)
        raise ProbeError("response_incomplete")
    if kind == "response.completed":
        body = event.get("response")
        if not isinstance(body, dict):
            raise ProbeError("response_invalid")
        return body
    # Nonterminal events, including reasoning, cannot become an accepted answer.
    return None


def read_response_stream(response: httpx.Response, *, deadline: float, diagnostics=None, secrets=()) -> dict:
    header_diagnostics(response, diagnostics, secrets)
    pending = b""
    data: list[str] = []
    for chunk in bounded_chunks(response, deadline=deadline):
        pending += chunk
        while b"\n" in pending:
            raw, pending = pending.split(b"\n", 1)
            try:
                line = raw.removesuffix(b"\r").decode("utf-8")
            except UnicodeError:
                raise ProbeError("response_invalid") from None
            if not line:
                completed = _event(data, diagnostics, secrets)
                data = []
                if completed is not None:
                    return completed
            elif line.startswith("data:"):
                value = line[5:]
                data.append(value[1:] if value.startswith(" ") else value)
    # A delta, an unframed final line, or EOF is not a completed response.
    raise ProbeError("response_incomplete")
