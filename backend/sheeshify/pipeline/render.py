"""Clip rendering: one ffmpeg pass per clip (layout + captions + hook + audio) on NVENC when available."""
from __future__ import annotations

from pathlib import Path
from typing import Callable, Optional

from .. import config, media
from ..schemas import CaptionCfg, ExtrasCfg, HookCfg, LayoutCfg, Setup
from . import captions, layout, overlays

RENDER_DIR = config.WORK / "render"
CW, CH = layout.CW, layout.CH


def _color(hexv: str) -> str:
    return "0x" + hexv.lstrip("#")[:6]


def build_filter(plan: dict, duration: float, fps: float, extras: ExtrasCfg,
                 ass_name: Optional[str], zoom: bool, pngs: Optional[list[dict]] = None) -> str:
    """filter_complex string. Input 0 is the source video, inputs 1.. are the overlay PNGs in `pngs`
    (see overlays.specs); output label is [vout]."""
    panels = plan["panels"]
    bg = plan.get("background")
    need = len(panels) + (1 if bg and bg["kind"] == "blur" else 0)
    parts: list[str] = []
    labels = [f"s{i}" for i in range(need)]
    parts.append(f"[0:v]split={need}" + "".join(f"[{l}]" for l in labels) if need > 1 else f"[0:v]null[{labels[0]}]")
    li = 0

    # ---- background
    if bg and bg["kind"] == "blur":
        x, y, w, h = bg["src"]
        parts.append(
            f"[{labels[li]}]crop={w}:{h}:{x}:{y},scale=270:480:force_original_aspect_ratio=increase,crop=270:480,"
            f"gblur=sigma=9,scale={CW}:{CH}:flags=bilinear,eq=brightness=-0.12:saturation=1.15,setsar=1[bg]")
        li += 1
    else:
        color = bg["color"] if bg else "#0b0b12"
        parts.append(f"color=c={_color(color)}:s={CW}x{CH}:r={fps:g}[bg]")

    # ---- panels
    last = "bg"
    for i, p in enumerate(panels):
        sx, sy, sw, sh = p["src"]
        dx, dy, dw, dh = p["dst"]
        lab = labels[li]
        li += 1
        chain = f"[{lab}]crop={sw}:{sh}:{sx}:{sy}"
        if zoom and p.get("zoomable"):
            # slow push-in on the gameplay panel (scale per frame, then centre-crop)
            grow = 0.07
            chain += (f",scale=w='trunc({dw}*(1+{grow}*min(t/{max(duration, 1):.3f},1))/2)*2':"
                      f"h='trunc({dh}*(1+{grow}*min(t/{max(duration, 1):.3f},1))/2)*2':eval=frame:flags=bilinear,"
                      f"crop={dw}:{dh}")
        else:
            chain += f",scale={dw}:{dh}:flags=lanczos"
        if p.get("border"):
            b = int(p["border"])
            chain += f",pad={dw + 2 * b}:{dh + 2 * b}:{b}:{b}:color=white"
            dx, dy = dx - b, dy - b
        chain += f"[p{i}]"
        parts.append(chain)
        out_lab = f"o{i}"
        parts.append(f"[{last}][p{i}]overlay={dx}:{dy}:shortest=1:format=auto[{out_lab}]")
        last = out_lab

    cur = last

    def draw_pngs(above: bool) -> None:
        nonlocal cur
        for i, o in enumerate(pngs or []):
            if o["above"] != above:
                continue
            # a single-frame PNG input is repeated by overlay for the whole clip
            parts.append(f"[{i + 1}:v]format=rgba,scale={o['w']}:{o['h']}:flags=lanczos,"
                         f"colorchannelmixer=aa={o['opacity']:.3f}[png{i}]")
            parts.append(f"[{cur}][png{i}]overlay={o['x']}:{o['y']}:format=auto[ov{i}]")
            cur = f"ov{i}"

    draw_pngs(above=False)
    if ass_name:
        parts.append(f"[{cur}]ass={ass_name}:fontsdir=fonts[cap]")
        cur = "cap"
    draw_pngs(above=True)
    if extras.progress_bar and duration > 2:
        parts.append(f"color=c=0xFFFFFF@0.9:s={CW}x10:r={fps:g}[bar]")
        parts.append(f"[{cur}][bar]overlay=x='-W+W*t/{duration:.3f}':y=H-26:shortest=1[pb]")
        cur = "pb"
    parts.append(f"[{cur}]format=yuv420p[vout]")
    return ";".join(parts)


def _png_inputs(pngs: list[dict]) -> list[str]:
    return [arg for o in pngs for arg in ("-i", str(o["path"]))]


def _audio_filter(extras: ExtrasCfg, duration: float) -> str:
    if extras.audio == "mute":
        return "volume=0"                      # a silent track keeps platforms happy; the sound is added when posting
    chain = []
    if extras.audio == "low":
        chain.append("volume=0.2")
    elif extras.loudnorm:
        chain.append("loudnorm=I=-14:TP=-1.5:LRA=11")
    chain.append(f"afade=t=in:st=0:d=0.04,afade=t=out:st={max(0.0, duration - 0.12):.3f}:d=0.12")
    return ",".join(chain)


def clip_words(transcript: dict, start: float, end: float, override: Optional[list[dict]] = None) -> list[dict]:
    if override is not None:
        return override
    words = []
    for seg in transcript.get("segments", []):
        if seg["end"] < start or seg["start"] > end:
            continue
        for w in seg["words"]:
            if w["end"] > start and w["start"] < end:
                words.append(w)
    return words


def render_clip(source: Path, src_info: dict, clip: dict, setup: Setup, transcript: dict,
                out_path: Path, encoder: str = "auto",
                on_progress: Optional[Callable[[float], None]] = None,
                cancel: Optional[media.CancelToken] = None) -> None:
    """Render one clip to out_path (1080x1920 H.264/AAC)."""
    start, end = float(clip["start"]), float(clip["end"])
    duration = max(1.0, end - start)
    lay = LayoutCfg.model_validate(clip.get("layout") or setup.layout.model_dump())
    cap = CaptionCfg.model_validate(clip.get("caption") or setup.caption.model_dump())
    plan = layout.build_plan(lay, src_info["width"], src_info["height"])
    fps = min(src_info["fps"], 60.0) if setup.fps == "source" else min(float(setup.fps), src_info["fps"])
    fps = max(24.0, fps)

    RENDER_DIR.mkdir(parents=True, exist_ok=True)
    captions.stage_fonts(RENDER_DIR / "fonts")
    ass_name = f"{clip['id']}.ass"
    words = clip_words(transcript, start, end, clip.get("words"))
    ass = captions.build_ass(words, start, end, cap, clip.get("hook"), setup.hook)
    (RENDER_DIR / ass_name).write_text(ass, encoding="utf-8")

    pngs = overlays.specs(setup.overlays)
    graph = build_filter(plan, duration, fps, setup.extras, ass_name, setup.extras.punch_zoom, pngs)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    tmp = out_path.with_name(out_path.stem + ".part.mp4")
    cmd = [media.ffmpeg_bin(), "-y", "-v", "error", "-ss", f"{start:.3f}", "-t", f"{duration:.3f}",
           "-i", str(source), *_png_inputs(pngs), "-filter_complex", graph, "-map", "[vout]", "-map", "0:a:0?",
           "-af", _audio_filter(setup.extras, duration), "-r", f"{fps:g}",
           *media.video_encoder_args(encoder), "-c:a", "aac", "-b:a", "192k", "-ar", "48000",
           "-movflags", "+faststart", "-f", "mp4", str(tmp)]
    try:
        media.run(cmd, cancel, cwd=RENDER_DIR, on_progress=on_progress, total=duration)
        tmp.replace(out_path)
    finally:
        tmp.unlink(missing_ok=True)          # never leave a half-written file in the export folder
        (RENDER_DIR / ass_name).unlink(missing_ok=True)


def preview_frame(source: Path, src_info: dict, t: float, lay: LayoutCfg, cap: CaptionCfg, setup: Setup,
                  out_path: Path, sample_text: Optional[str] = "CAPTION PREVIEW HERE",
                  hook_text: Optional[str] = None) -> Path:
    """Exact single-frame render of the final composition at source time t (WYSIWYG check)."""
    plan = layout.build_plan(lay, src_info["width"], src_info["height"])
    RENDER_DIR.mkdir(parents=True, exist_ok=True)
    captions.stage_fonts(RENDER_DIR / "fonts")
    # place the sample line so that its active word is shown at the frame time (0.5 s in)
    ass = captions.build_ass([], 0, 6, cap, hook_text, setup.hook, sample_text=sample_text)
    name = f"preview_{out_path.stem}.ass"
    (RENDER_DIR / name).write_text(ass, encoding="utf-8")
    extras = setup.extras.model_copy(update={"progress_bar": False})
    pngs = overlays.specs(setup.overlays)
    graph = build_filter(plan, 6.0, min(30.0, src_info["fps"]), extras, name, False, pngs)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    cmd = [media.ffmpeg_bin(), "-y", "-v", "error", "-ss", f"{max(0.0, t):.3f}", "-i", str(source),
           *_png_inputs(pngs), "-filter_complex", graph, "-map", "[vout]", "-frames:v", "1", "-q:v", "3", str(out_path)]
    # the sample caption is timed 0..; skip to its second word by seeking the output instead
    cmd[cmd.index("-frames:v"):cmd.index("-frames:v")] = ["-ss", "0.6"]
    try:
        media.run(cmd, cwd=RENDER_DIR)
    finally:
        (RENDER_DIR / name).unlink(missing_ok=True)
    return out_path


def thumbnail(clip_file: Path, out: Path, at: float) -> None:
    media.run([media.ffmpeg_bin(), "-y", "-v", "error", "-ss", f"{at:.2f}", "-i", str(clip_file),
               "-frames:v", "1", "-q:v", "2", str(out)])
