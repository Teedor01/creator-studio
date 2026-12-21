from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, Field, field_validator, model_validator


class MediaRef(BaseModel):
    """Points at an uploaded file or at an earlier generation's output."""

    upload_id: str | None = None
    generation_id: str | None = None
    index: int = Field(0, ge=0)

    @model_validator(mode="after")
    def _has_target(self):
        if not (self.upload_id or self.generation_id):
            raise ValueError("A media reference needs an upload_id or a generation_id.")
        return self


class _Common(BaseModel):
    client_request_id: str | None = Field(None, max_length=64)
    negative_prompt: str | None = None
    model: str = Field(min_length=1, max_length=255)
    min_vram: int | None = Field(None, ge=1, le=512)
    seed: int | None = Field(None, ge=0, le=2147483647)
    guidance_scale: float | None = Field(None, ge=0)
    queue_timeout: int | None = Field(None, ge=1)
    prompt_id: str | None = None
    social_preset: str | None = None

    @field_validator("model")
    @classmethod
    def _strip_model(cls, v: str) -> str:
        return v.strip()


class ImageGenRequest(_Common):
    prompt: str = Field(min_length=1, max_length=32000)
    width: int = Field(1024, ge=64, le=3840)
    height: int = Field(1024, ge=64, le=3840)
    steps: int | None = Field(None, ge=1, le=100)
    num_images: int = Field(1, ge=1, le=10)
    strength: float | None = Field(None, ge=0, le=1)
    references: list[MediaRef] = Field(default_factory=list, max_length=16)
    lora: dict[str, Any] | None = None


class KeyframeIn(BaseModel):
    image: MediaRef
    frame_index: int = Field(0, ge=-1)
    strength: float | None = Field(None, ge=0, le=1)


class ReferenceIn(BaseModel):
    type: Literal["image", "video", "audio"]
    media: MediaRef


class AnimateIn(BaseModel):
    mode: Literal["animate", "replace"] = "animate"
    pose_video: MediaRef | None = None
    face_video: MediaRef | None = None
    background_video: MediaRef | None = None
    prev_segment_conditioning_frames: int | None = Field(None, ge=1, le=16)


class VideoGenRequest(_Common):
    prompt: str = Field("", max_length=32000)
    width: int = Field(832, ge=64, le=4096)
    height: int = Field(480, ge=64, le=4096)
    duration_seconds: float | None = Field(None, gt=0, le=60)
    num_frames: int | None = Field(None, ge=1, le=1025)
    fps: float | None = Field(None, gt=0, le=120)
    steps: int | None = Field(None, ge=1, le=100)
    image: MediaRef | None = None
    last_image: MediaRef | None = None
    keyframes: list[KeyframeIn] = Field(default_factory=list)
    references: list[ReferenceIn] = Field(default_factory=list)
    video: MediaRef | None = None
    mask_video: MediaRef | None = None
    audio: MediaRef | None = None
    animate: AnimateIn | None = None
    strength: float | None = Field(None, ge=0, le=1)
    conditioning_scale: float | None = Field(None, ge=0, le=2)
    pipeline_args: dict[str, Any] | None = None
    loras: list[dict[str, Any]] | None = None


class RegenerateRequest(BaseModel):
    same_seed: bool = False
    client_request_id: str | None = Field(None, max_length=64)


class PromptIn(BaseModel):
    title: str = Field(min_length=1, max_length=200)
    category: str = Field("Social media content", min_length=1, max_length=80)
    kind: Literal["image", "video", "any"] = "any"
    text: str = Field(min_length=1, max_length=32000)
    negative_text: str | None = None
    notes: str | None = None


class ExperimentIn(BaseModel):
    hypothesis: str = ""
    observations: str = ""
    worked: str = ""
    failed: str = ""


class SettingsIn(BaseModel):
    image_model: str | None = None
    video_model: str | None = None
    queue_timeout: int | None = Field(None, ge=1, le=172800)
    experimental_modes: bool | None = None
    telegram_notifications: bool | None = None


class CredentialIn(BaseModel):
    """Deliberately unconstrained: the service validates the values and its messages never echo them back."""

    api_key: str = ""
    base_url: str = ""
