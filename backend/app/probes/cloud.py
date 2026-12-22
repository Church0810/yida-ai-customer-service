"""Independent GPT Responses and DeepSeek vision probes for the authorized proxy."""

import base64
import io
import json
import re
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Literal

import httpx
from pydantic import BaseModel, ConfigDict, Field, SecretStr, ValidationError, model_validator

from app.config import Settings
from .errors import ProbeError
from .error_diagnostics import category_hint, header_diagnostics
from .response_stream import bounded_chunks, read_json_body, read_response_stream

AUTHORIZED_ORIGIN = "https://www.api.example.com"
Mode = Literal["text", "vision"]


@dataclass(frozen=True)
class CloudRoute:
    endpoint: str
    model: str
    protocol: Literal["responses", "chat_completions"]
    key: SecretStr = field(repr=False)


def request_headers(mode: Mode, route: CloudRoute) -> dict:
    return {"Authorization": "Bearer " + route.key.get_secret_value(),
            "Accept": "text/event-stream" if mode == "text" else "application/json"}


def _key(mode: Mode, settings: Settings) -> SecretStr:
    if mode not in {"text", "vision"}:
        raise ProbeError("invalid_mode")
    key = settings.text_api_key if mode == "text" else settings.deepseek_api_key
    if not key or not key.get_secret_value().strip():
        raise ProbeError("cloud_key_missing")
    raw = key.get_secret_value()
    if not raw.isascii() or any(char.isspace() or ord(char) < 33 or ord(char) > 126 for char in raw):
        raise ProbeError("cloud_key_invalid")
    return key


def _safe_model(value: object, settings: Settings) -> bool:
    if not isinstance(value, str) or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_./:+-]{0,119}", value):
        return False
    secrets = (settings.text_api_key, settings.deepseek_api_key)
    return not value.lower().startswith("sk-") and not any(
        key and key.get_secret_value() and key.get_secret_value() in value for key in secrets)


def resolve_route(mode: Mode, settings: Settings) -> CloudRoute:
    key = _key(mode, settings)
    base = settings.text_base_url if mode == "text" else settings.deepseek_base_url
    # Only the human-authorized origin; reject credentials, redirects, alternate ports and paths.
    if base.rstrip("/") not in {AUTHORIZED_ORIGIN, AUTHORIZED_ORIGIN + "/v1"}:
        raise ProbeError("cloud_endpoint_not_allowed")
    model = settings.text_model if mode == "text" else settings.deepseek_vision_model
    if model is None or not model.strip():
        raise ProbeError("cloud_model_missing")
    if not _safe_model(model, settings):
        raise ProbeError("cloud_model_invalid")
    path = "/responses" if mode == "text" else "/chat/completions"
    return CloudRoute(AUTHORIZED_ORIGIN + "/v1" + path, model,
                      "responses" if mode == "text" else "chat_completions", key)


def check_cloud_config(mode: Mode, settings: Settings) -> dict:
    route = resolve_route(mode, settings)
    return {"status": "configured", "validation": "local_configuration_only", "mode": mode,
            "endpoint": route.endpoint, "model": route.model, "protocol": route.protocol,
            "key_present": True, "paid_probe_enabled": settings.deepseek_probe_approved,
            "budget_configured": settings.deepseek_probe_budget_cny is not None,
            "requires_explicit_real": True, "calls": 0, "underlying_model_identity_verified": False}


class TextResult(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    answer: str = Field(min_length=1, max_length=2000)

    @model_validator(mode="after")
    def not_blank(self):
        if not self.answer.strip():
            raise ValueError("blank answer")
        return self


class Observation(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    image_id: str
    garment_visible: bool
    findings: list[Literal["damage", "stain", "no_clear_anomaly", "unknown"]] = Field(min_length=1)
    visible_evidence: str = Field(min_length=1, max_length=2000)
    needs_more_images: bool
    missing_reason: str = Field(max_length=1000)

    @model_validator(mode="after")
    def consistent(self):
        findings = set(self.findings)
        if len(findings) != len(self.findings) or not self.visible_evidence.strip():
            raise ValueError("invalid findings")
        if findings & {"unknown", "no_clear_anomaly"} and len(findings) != 1:
            raise ValueError("conflicting findings")
        if not self.garment_visible and findings != {"unknown"}:
            raise ValueError("unseen garment")
        if "unknown" in findings and not self.needs_more_images:
            raise ValueError("unknown requires clarification")
        if self.needs_more_images and not self.missing_reason.strip():
            raise ValueError("missing clarification reason")
        return self


class VisionResult(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    observations: list[Observation] = Field(min_length=1, max_length=1)


def image_data(path: Path) -> str:
    if not path.is_file():
        raise ProbeError("image_missing")
    if path.stat().st_size > 10_000_000:
        raise ProbeError("image_too_large")
    try:
        from PIL import Image
    except ImportError:
        raise ProbeError("image_runtime_missing") from None
    try:
        raw = path.read_bytes()
        with Image.open(io.BytesIO(raw)) as image:
            if image.format not in {"PNG", "JPEG", "WEBP"}:
                raise ProbeError("image_invalid")
            if image.width * image.height > 25_000_000:
                raise ProbeError("image_too_large")
            image.load()
            # Send a clean PNG copy without source metadata.
            buf = io.BytesIO()
            image.convert("RGB").save(buf, format="PNG")
        clean = buf.getvalue()
        if len(clean) > 20 * 1024 * 1024:
            raise ProbeError("image_too_large")
        return "data:image/png;base64," + base64.b64encode(clean).decode("ascii")
    except ProbeError:
        raise
    except Exception:
        raise ProbeError("image_invalid") from None


def build_request(mode: Mode, image: Path | None = None, *, model: str) -> dict:
    if mode == "text":
        system = '这是接口探针。只输出 JSON，例如 {"answer":"请提供商品尺码表"}。不编造尺码。'
        content = "我想选尺码，请问需要什么资料？"
        return {
            "model": model, "instructions": system,
            "input": [{"role": "user", "content": [{"type": "input_text", "text": content}]}],
            "stream": True, "store": False, "max_output_tokens": 512,
            "reasoning": {"effort": "low"}, "text": {"format": {"type": "json_object"}},
        }
    elif mode == "vision":
        if image is None:
            raise ProbeError("image_missing")
        system = (
            '仅描述可见服装，不判断退换资格、责任或购买归属。输出 JSON，例如 '
            '{"observations":[{"image_id":"probe_img_001","garment_visible":true,'
            '"findings":["unknown"],"visible_evidence":"细节不足",'
            '"needs_more_images":true,"missing_reason":"需要近照"}]}。'
            'findings 只允许 damage、stain、no_clear_anomaly、unknown；后两者不得与其他现象混用。'
        )
        content = [
            {"type": "text", "text": "image_id=probe_img_001。描述可见现象；这可能是工程绘图。"},
            {"type": "image_url", "image_url": {"url": image_data(image), "detail": "high"}},
        ]
    else:
        raise ProbeError("invalid_mode")
    return {
        "model": model, "thinking": {"type": "disabled"}, "stream": False,
        "response_format": {"type": "json_object"}, "max_tokens": 1200,
        "messages": [{"role": "system", "content": system}, {"role": "user", "content": content}],
    }


def validate_response(mode: Mode, body: dict) -> TextResult | VisionResult:
    try:
        if not isinstance(body, dict):
            raise ProbeError("response_invalid")
        if mode == "text":
            if body.get("status") != "completed":
                raise ProbeError("response_incomplete")
            parts = []
            for item in body["output"]:
                if not isinstance(item, dict):
                    raise ProbeError("response_invalid")
                if item.get("type") != "message":
                    continue
                if item.get("role") != "assistant":
                    raise ProbeError("response_invalid")
                if item.get("status", "completed") != "completed":
                    raise ProbeError("response_incomplete")
                for part in item["content"]:
                    if not isinstance(part, dict):
                        raise ProbeError("response_invalid")
                    if part.get("type") == "refusal":
                        raise ProbeError("response_refused")
                    if part.get("type") == "output_text":
                        if not isinstance(part.get("text"), str):
                            raise ProbeError("response_invalid")
                        parts.append(part["text"])
            content = "".join(parts)
        elif mode == "vision":
            choice = body["choices"][0]
            if choice["finish_reason"] != "stop":
                raise ProbeError("response_incomplete")
            content = choice["message"]["content"]
        else:
            raise ProbeError("invalid_mode")
        if not isinstance(content, str) or not content.strip():
            raise ProbeError("response_blank")
        parsed = json.loads(content)
        result = TextResult.model_validate(parsed) if mode == "text" else VisionResult.model_validate(parsed)
        if mode == "vision" and result.observations[0].image_id != "probe_img_001":
            raise ProbeError("response_image_mismatch")
        return result
    except ProbeError:
        raise
    except (KeyError, IndexError, TypeError, ValueError, ValidationError):
        raise ProbeError("response_invalid") from None


def check_authorization(mode: Mode, settings: Settings, *, real: bool) -> CloudRoute:
    if not real:
        raise ProbeError("real_call_not_requested")
    _key(mode, settings)
    if not settings.deepseek_probe_approved or not settings.deepseek_probe_budget_cny:
        raise ProbeError("cloud_budget_not_approved")
    return resolve_route(mode, settings)


def _http_failure(mode: Mode, response: httpx.Response, *, deadline: float,
                  diagnostics: dict | None = None, secrets: tuple[str, ...] = ()) -> None:
    status = response.status_code
    # Never expose upstream prose. It can contain credentials, prompts or URLs.
    if diagnostics is not None:
        diagnostics.update(http_status=status, response_kind="unknown", body_read="not_read",
                           upstream_category="unspecified", category_is_upstream_hint=True)
        header_diagnostics(response, diagnostics, secrets)
    raw = bytearray()
    read_state = "complete"
    try:
        for chunk in response.iter_bytes():
            if time.monotonic() >= deadline:
                read_state = "deadline_reached"; break
            remaining = 16384 - len(raw)
            raw.extend(chunk[:remaining])
            if len(chunk) > remaining:
                read_state = "truncated"; break
    except httpx.HTTPError:
        read_state = "read_failed"
    text = raw.decode("utf-8", errors="replace").lower()
    if diagnostics is not None:
        kind = "json" if text.lstrip().startswith(("{", "[")) else "html" if "<html" in text or "<!doctype" in text else "text"
        category = category_hint(text)
        diagnostics.update(response_kind=kind, body_read=read_state, upstream_category=category)
    code = {401: "cloud_auth_failed", 403: "cloud_permission_denied", 402: "cloud_balance_insufficient",
            404: "cloud_model_unavailable", 429: "cloud_rate_limited"}.get(status)
    if 300 <= status < 400:
        code = "cloud_redirect_blocked"
    elif status in {400, 422}:
        unsupported = any(word in text for word in ("not support", "unsupported"))
        code = "cloud_vision_unsupported" if mode == "vision" and unsupported and any(
            word in text for word in ("image", "vision", "multimodal")) else "cloud_request_rejected"
    raise ProbeError(code or "cloud_service_error")


def call_cloud(mode: Mode, settings: Settings, *, real: bool = False,
               image: Path | None = None, transport: httpx.BaseTransport | None = None) -> dict:
    route = check_authorization(mode, settings, real=real)  # Before image IO or HTTP client creation.
    request = build_request(mode, image, model=route.model)
    timeout = 40 if mode == "vision" else 20
    deadline = time.monotonic() + timeout
    try:
        # Authorized proxy only; never fall back to an official host or the other key.
        with httpx.Client(transport=transport, timeout=timeout, verify=True,
                          follow_redirects=False, trust_env=False) as client:
            with client.stream("POST", route.endpoint, json=request, headers=request_headers(mode, route)) as response:
                if response.status_code != 200:
                    _http_failure(mode, response, deadline=deadline)
                body = read_response_stream(response, deadline=deadline) if mode == "text" and (
                    "text/event-stream" in response.headers.get("content-type", "").lower()) else read_json_body(
                        response, deadline=deadline)
                validate_response(mode, body)
    except ProbeError:
        raise
    except httpx.TimeoutException:
        raise ProbeError("cloud_timeout") from None
    except httpx.RequestError:
        raise ProbeError("cloud_network_error") from None
    except (ValueError, TypeError):
        raise ProbeError("response_invalid") from None
    label = body.get("model")
    label = label if _safe_model(label, settings) else None
    matches = label == route.model if label is not None else None
    tokens = body.get("usage")
    tokens = {k: v for k, v in tokens.items() if k in {
        "input_tokens", "output_tokens", "total_tokens", "prompt_tokens", "completion_tokens"
    } and type(v) is int and v >= 0} if isinstance(tokens, dict) else {}
    return {"mode": mode, "status": "passed", "validation": (
            "mock_transport_structure_only" if transport is not None else "real_cloud_structure_only"),
            "endpoint": route.endpoint, "protocol": route.protocol, "model": route.model,
            "response_model_label": label, "response_model_matches_requested": matches,
            "warnings": ["response_model_label_mismatch"] if matches is False else (
                ["response_model_label_unavailable"] if matches is None else []),
            "tokens": tokens, "calls": 1, "accuracy_evaluated": False,
            "underlying_model_identity_verified": False}


def mock_probe(mode: Mode, image: Path | None = None) -> dict:
    build_request(mode, image, model="mock-" + mode + "-model")
    result = {"answer": "请提供商品尺码表与所需人体尺寸。"} if mode == "text" else {"observations": [{
        "image_id": "probe_img_001", "garment_visible": True, "findings": ["stain"],
        "visible_evidence": "绘图正面有棕色斑点；替身固定结果。", "needs_more_images": False, "missing_reason": "",
    }]}
    body = {"status": "completed", "output": [{"type": "message", "role": "assistant", "content": [
        {"type": "output_text", "text": json.dumps(result)}]}]} if mode == "text" else {
            "choices": [{"finish_reason": "stop", "message": {"content": json.dumps(result)}}]}
    validate_response(mode, body)
    return {"mode": mode, "status": "passed", "validation": "mock_format_only", "calls": 0,
            "protocol": "responses" if mode == "text" else "chat_completions", "accuracy_evaluated": False}
