"""Shared data models: per-video setup, layouts, captions, clips."""
from __future__ import annotations

from typing import Literal, Optional

from pydantic import BaseModel, ConfigDict, Field


class Region(BaseModel):
    """Rectangle in normalized (0..1) source-frame coordinates."""
    x: float = Field(0.0, ge=0, le=1)
    y: float = Field(0.0, ge=0, le=1)
    w: float = Field(1.0, gt=0, le=1)
    h: float = Field(1.0, gt=0, le=1)


LayoutKind = Literal["facecam_top", "facecam_bottom", "pip", "blur_fit", "fill", "gameplay_only"]


class LayoutCfg(BaseModel):
    model_config = ConfigDict(extra="ignore")
    kind: LayoutKind = "facecam_top"
    facecam: Optional[Region] = None          # None -> no facecam
    gameplay: Optional[Region] = None         # None -> whole frame
    facecam_share: float = Field(0.32, ge=0.12, le=0.55)   # canvas height share of the facecam panel
    facecam_focus_x: float = Field(0.5, ge=0, le=1)
    facecam_focus_y: float = Field(0.4, ge=0, le=1)
    gameplay_fit: Literal["cover", "contain"] = "cover"
    gameplay_focus_x: float = Field(0.5, ge=0, le=1)
    gameplay_focus_y: float = Field(0.5, ge=0, le=1)
    gameplay_zoom: float = Field(1.0, ge=1.0, le=3.0)
    gap: int = Field(0, ge=0, le=60)
    pip_corner: Literal["top_right", "top_left", "bottom_right", "bottom_left"] = "top_right"
    pip_scale: float = Field(0.38, ge=0.15, le=0.7)
    background: Literal["blur", "black", "dark"] = "blur"


class CaptionCfg(BaseModel):
    model_config = ConfigDict(extra="ignore")
    enabled: bool = True
    style: str = "hormozi"
    font: Optional[str] = None
    size: Optional[float] = None
    pos_y: Optional[float] = Field(None, ge=0.05, le=0.95)
    color: Optional[str] = None
    highlight: Optional[str] = None
    stroke: Optional[float] = None
    uppercase: Optional[bool] = None
    words_per_line: Optional[int] = Field(None, ge=1, le=8)
    word_pop: Optional[bool] = None
    box: Optional[bool] = None


class HookCfg(BaseModel):
    model_config = ConfigDict(extra="ignore")
    enabled: bool = True
    seconds: float = Field(3.0, ge=1, le=8)
    pos_y: float = Field(0.1, ge=0.04, le=0.9)
    size: float = Field(74, ge=30, le=140)
    color: str = "#FFFFFF"
    box_color: str = "#E11D48"
    font: Optional[str] = None


class ExtrasCfg(BaseModel):
    model_config = ConfigDict(extra="ignore")
    loudnorm: bool = True
    punch_zoom: bool = False
    progress_bar: bool = True
    thumbnail: bool = True


class AICfg(BaseModel):
    model_config = ConfigDict(extra="ignore")
    provider: str = "default"      # "default" -> use app settings, "none" -> heuristics only
    model: str = ""
    use_visual: bool = True        # include motion signal
    context: str = "GTA 6 gameplay stream"
    instructions: str = ""         # free-text steer ("only funny moments", ...)
    title_style: Literal["viral", "clean"] = "viral"   # viral: CAPS word + emojis + #tags like top Shorts


class Setup(BaseModel):
    """Everything configured once per video. Editable at any time, then re-run."""
    model_config = ConfigDict(extra="ignore")
    language: Literal["en", "hinglish", "auto"] = "en"
    layout: LayoutCfg = LayoutCfg()
    caption: CaptionCfg = CaptionCfg()
    hook: HookCfg = HookCfg()
    extras: ExtrasCfg = ExtrasCfg()
    ai: AICfg = AICfg()
    clip_count: int = Field(5, ge=0, le=30)   # 0 = automatic (about one per 6 minutes)
    min_len: float = Field(20, ge=8, le=120)
    max_len: float = Field(55, ge=10, le=180)
    fps: Literal["source", "30", "60"] = "source"
    range_start: Optional[float] = None       # only analyse part of the video (seconds)
    range_end: Optional[float] = None
    auto_detect_facecam: bool = True
    review_setup: bool = True                 # pause for setup before ranking


class ClipPatch(BaseModel):
    model_config = ConfigDict(extra="ignore")
    start: Optional[float] = None
    end: Optional[float] = None
    title: Optional[str] = None
    hook: Optional[str] = None
    description: Optional[str] = None
    hashtags: Optional[list[str]] = None
    layout: Optional[LayoutCfg] = None
    caption: Optional[CaptionCfg] = None
    words: Optional[list[dict]] = None
    keep: Optional[bool] = None
