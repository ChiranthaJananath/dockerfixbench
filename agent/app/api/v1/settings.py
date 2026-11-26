"""
Runtime settings — lets the operator adjust the log-capture windowing
without restarting the service.

  GET   /settings   -> current windowing + gate config
  PATCH /settings   -> update any subset of the fields

These map directly onto the EpisodeBuilder knobs, so e.g. switching
EPISODE_WINDOW_SECONDS from 30 to 10 takes effect on the next window.
"""
from __future__ import annotations

from pydantic import BaseModel, Field
from fastapi import APIRouter, HTTPException

from app.core.config import settings

router = APIRouter(prefix="/settings", tags=["settings"])


class WindowSettings(BaseModel):
    EPISODE_WINDOW_MODE: str | None = Field(None, description="time | lines | hybrid")
    EPISODE_WINDOW_SECONDS: int | None = Field(None, ge=2, le=600)
    EPISODE_WINDOW_LINES: int | None = Field(None, ge=2, le=2000)
    EPISODE_POST_ERROR_LINES: int | None = Field(None, ge=0, le=200)
    EPISODE_COOLDOWN_SECONDS: int | None = Field(None, ge=0, le=3600)
    APPROVAL_MIN_CONFIDENCE: float | None = Field(None, ge=0.0, le=1.0)
    AUTO_EXECUTE_FIXES: bool | None = None
    VERIFIER_WAIT_SECONDS: int | None = Field(None, ge=5, le=600)


_EDITABLE = set(WindowSettings.model_fields.keys())
_VALID_MODES = {"time", "lines", "hybrid"}


@router.get("/")
def get_settings():
    return {k: getattr(settings, k) for k in sorted(_EDITABLE)}


@router.patch("/")
def update_settings(payload: WindowSettings):
    changes = payload.model_dump(exclude_none=True)

    if "EPISODE_WINDOW_MODE" in changes:
        mode = changes["EPISODE_WINDOW_MODE"].lower()
        if mode not in _VALID_MODES:
            raise HTTPException(400, f"mode must be one of {sorted(_VALID_MODES)}")
        changes["EPISODE_WINDOW_MODE"] = mode

    for key, value in changes.items():
        setattr(settings, key, value)

    return {
        "message": "Settings updated.",
        "applied": changes,
        "current": {k: getattr(settings, k) for k in sorted(_EDITABLE)},
    }
