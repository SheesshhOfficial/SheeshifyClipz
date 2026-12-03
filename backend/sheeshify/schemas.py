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
    seconds: float = Field(3.0, ge=1, le=600)
    box: bool = True                # filled box behind the text (off: outlined text)
    uppercase: bool = True
    pos_y: float = Field(0.1, ge=0.04, le=0.9)
    size: float = Field(74, ge=30, le=140)
    color: str = "#FFFFFF"
    box_color: str = "#E11D48"
    font: Optional[str] = None


class ExtrasCfg(BaseModel):
    model_config = ConfigDict(extra="ignore")
    loudnorm: bool = True
    audio: Literal["keep", "low", "mute"] = "keep"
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


class Overlay(BaseModel):
    """A user PNG drawn on every clip. x/y = centre as a share of the 9:16 canvas, width = share of its width."""
    model_config = ConfigDict(extra="ignore")
    file: str = Field(pattern=r"^[0-9a-f]{16}\.png$")
    name: str = Field("", max_length=120)
    x: float = Field(0.5, ge=-0.5, le=1.5)
    y: float = Field(0.5, ge=-0.5, le=1.5)
    width: float = Field(0.35, ge=0.03, le=2.0)
    opacity: float = Field(1.0, ge=0.05, le=1.0)
    above_captions: bool = False
    enabled: bool = True


class CustomCfg(BaseModel):
    """Text appended to every clip's title and description when publishing."""
    model_config = ConfigDict(extra="ignore")
    title_suffix: str = Field("", max_length=80)
    description_suffix: str = Field("", max_length=3000)
    for_new_videos: bool = True


class Setup(BaseModel):
    """Everything configured once per video. Editable at any time, then re-run."""
    model_config = ConfigDict(extra="ignore")
    language: Literal["en", "hinglish", "auto"] = "en"
    layout: LayoutCfg = LayoutCfg()
    caption: CaptionCfg = CaptionCfg()
    hook: HookCfg = HookCfg()
    extras: ExtrasCfg = ExtrasCfg()
    overlays: list[Overlay] = Field(default_factory=list, max_length=8)
    custom: CustomCfg = CustomCfg()
    ai: AICfg = AICfg()
    footage: Literal["gameplay", "any"] = "gameplay"   # gameplay: only moments with the game on screen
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
