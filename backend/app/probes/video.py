"""Offline video routing checks; this module does not decode or send video."""

from app.config import Settings
from .cloud import CloudRoute, resolve_route
from .errors import ProbeError


def resolve_video_route(settings: Settings) -> CloudRoute:
    """Reuse the existing DeepSeek image route without any credential fallback."""
    route = resolve_route("vision", settings)
    if not route.model.startswith("deepseek-"):
        raise ProbeError("video_requires_deepseek_model")
    return route


def check_video_config(settings: Settings) -> dict:
    route = resolve_video_route(settings)
    return {
        "status": "configured",
        "validation": "local_configuration_only",
        "mode": "video",
        "provider": settings.video_provider,
        "input_mode": settings.video_input_mode,
        "endpoint": route.endpoint,
        "model": route.model,
        "protocol": route.protocol,
        "credential_source": "DEEPSEEK_API_KEY",
        "key_present": True,
        "limits": {
            "container": settings.video_container,
            "max_bytes": settings.video_max_bytes,
            "max_duration_seconds": settings.video_max_duration_seconds,
            "max_frames": settings.video_max_frames,
            "frame_max_side": settings.video_frame_max_side,
            "extract_timeout_seconds": settings.video_extract_timeout_seconds,
        },
        "limits_enforced_on_upload": True,
        "pipeline_status": "implemented_local_keyframes",
        "video_upload_available": True,
        "native_video_input": False,
        "audio_analysis": False,
        "cloud_calls_enabled": settings.cloud_calls_enabled,
        "real_video_verified": False,
        "underlying_model_identity_verified": False,
        "calls": 0,
    }
