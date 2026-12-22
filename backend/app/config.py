"""Local settings; developer probes never run during application startup."""

from pathlib import Path
from decimal import Decimal
from typing import Literal

from pydantic import Field, SecretStr,field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

PROJECT_ROOT = Path(__file__).resolve().parents[2]


def _bundled_ffmpeg() -> str:
    """Prefer the project-local wheel binary over a system-wide install."""
    try:
        import imageio_ffmpeg

        return imageio_ffmpeg.get_ffmpeg_exe()
    except Exception:
        return "ffmpeg"


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=PROJECT_ROOT / ".env",
        env_file_encoding="utf-8",
        env_ignore_empty=True,
        extra="ignore",
    )

    app_name: str = "yida-api"
    app_host: str = "127.0.0.1"
    app_port: int = Field(default=8010, ge=1, le=65535)
    frontend_dist: Path = PROJECT_ROOT / 'frontend' / 'dist'
    text_api_key: SecretStr | None = None
    text_base_url: str = "https://api.example.com/v1"
    text_model: str | None = None
    deepseek_api_key: SecretStr | None = None
    deepseek_base_url: str = "https://api.example.com/v1"
    deepseek_vision_model: str | None = None
    # Local bounded decoding; frames reuse the existing owned image pipeline.
    # Extracted frames must reuse DEEPSEEK_*; no video or GPT credential fallback.
    video_provider: Literal["deepseek"] = "deepseek"
    video_input_mode: Literal["keyframes"] = "keyframes"
    video_container: Literal["mp4"] = "mp4"
    video_max_bytes: int = Field(default=20_000_000, gt=0, le=20_000_000)
    video_max_duration_seconds: int = Field(default=30, gt=0, le=30)
    video_max_frames: int = Field(default=5, gt=0, le=5)
    video_frame_max_side: int = Field(default=800, ge=64, le=800)
    ffmpeg_path: str = Field(default_factory=_bundled_ffmpeg)
    ffprobe_path: str = 'ffprobe'
    video_extract_timeout_seconds: int = Field(default=20, gt=0, le=20)
    video_retention_days: int = Field(default=7,ge=1,le=365)

    @field_validator('video_max_frames',mode='before')
    @classmethod
    def legacy_frame_cap(cls,value):
        # Old .env files declare the previous three-frame implementation cap.
        # Upgrade that cap while duration<=10 still samples only three frames.
        return 5 if str(value)=='3' else value

    @field_validator('video_frame_max_side',mode='before')
    @classmethod
    def legacy_frame_side(cls,value):
        return 800 if str(value)=='1280' else value
    # Retained names: these gates apply to both independent cloud probes.
    deepseek_probe_approved: bool = False
    deepseek_probe_budget_cny: Decimal | None = Field(default=None, gt=0)
    database_path: Path = PROJECT_ROOT / 'data' / 'yida.sqlite3'
    cookie_secure: bool = False
    cloud_calls_enabled: bool = False
    staff_max_concurrent: int = Field(default=5, ge=1, le=100)
    # Explicit per-request reservations only; these do not cap provider billing.
    cloud_request_max_calls: int = Field(default=0, ge=0)
    cloud_request_budget_cny: Decimal = Field(default=Decimal('0'), ge=0)
    cloud_call_reservation_cny: Decimal = Field(default=Decimal('0'), ge=0)
    text_input_cny_per_million: Decimal | None = Field(default=None,ge=0)
    text_output_cny_per_million: Decimal | None = Field(default=None,ge=0)
    vision_input_cny_per_million: Decimal | None = Field(default=None,ge=0)
    vision_output_cny_per_million: Decimal | None = Field(default=None,ge=0)
    text_timeout_seconds: int = Field(default=20,ge=1,le=20)
    image_timeout_seconds: int = Field(default=40,ge=1,le=40)
    max_images_per_message: int = Field(default=3,ge=1,le=3)
    max_image_bytes: int = Field(default=10_000_000,ge=1,le=10_000_000)
    embedding_model_path: Path = PROJECT_ROOT / 'data' / 'models' / 'bge-small-zh-v1.5'
    attachments_dir: Path = PROJECT_ROOT / 'data' / 'attachments'
    allowed_origins: list[str] = ['http://127.0.0.1:8010','http://localhost:8010','http://127.0.0.1:5173','http://localhost:5173']
