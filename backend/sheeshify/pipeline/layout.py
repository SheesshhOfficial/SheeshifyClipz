"""Layout engine: turns a LayoutCfg + source size into a *plan* (panels with source/dest rectangles).

The same plan drives the ffmpeg render and the live canvas preview in the UI, so what you see while
adjusting the layout is what gets exported.
"""
from __future__ import annotations

from ..schemas import LayoutCfg, Region

CW, CH = 1080, 1920


def _even(v: float) -> int:
    return max(2, int(round(v / 2.0)) * 2)


def _px(r: Region | None, sw: int, sh: int) -> tuple[int, int, int, int]:
    if r is None:
        return 0, 0, sw, sh
    x = min(max(0, int(round(r.x * sw))), sw - 2)
    y = min(max(0, int(round(r.y * sh))), sh - 2)
    w = max(2, min(sw - x, int(round(r.w * sw))))
    h = max(2, min(sh - y, int(round(r.h * sh))))
    return x, y, w, h


def _cover(src: tuple[int, int, int, int], dw: int, dh: int, fx: float, fy: float,
           zoom: float = 1.0) -> list[int]:
    """Crop of `src` with the aspect of (dw, dh), covering it. fx/fy pick where the crop sits (0..1)."""
    sx, sy, sw, sh = src
    target = dw / dh
    if sw / sh > target:           # source wider than panel -> crop width
        ch = sh / zoom
        cw = ch * target
    else:                           # source taller -> crop height
        cw = sw / zoom
        ch = cw / target
    cw, ch = min(cw, sw), min(ch, sh)
    cx = sx + fx * sw
    cy = sy + fy * sh
    x = min(max(sx, cx - cw / 2), sx + sw - cw)
    y = min(max(sy, cy - ch / 2), sy + sh - ch)
    return [int(x) // 2 * 2, int(y) // 2 * 2, _even(cw), _even(ch)]


def _contain(src: tuple[int, int, int, int], dw: int, dh: int) -> tuple[list[int], list[int]]:
    """Whole `src` scaled to fit inside (dw, dh), centred. Returns (src_rect, dst_rect relative to panel)."""
    sx, sy, sw, sh = src
    scale = min(dw / sw, dh / sh)
    w, h = _even(sw * scale), _even(sh * scale)
    return [sx, sy, sw, sh], [(dw - w) // 2 // 2 * 2, (dh - h) // 2 // 2 * 2, w, h]


def build_plan(cfg: LayoutCfg, sw: int, sh: int) -> dict:
    gp = _px(cfg.gameplay, sw, sh)
    fc_ok = cfg.facecam is not None and cfg.kind in ("facecam_top", "facecam_bottom", "pip")
    fc = _px(cfg.facecam, sw, sh) if fc_ok else None
    kind = cfg.kind
    if kind in ("facecam_top", "facecam_bottom", "pip") and fc is None:
        kind = "gameplay_only"

    plan: dict = {"canvas": [CW, CH], "kind": kind, "background": None, "panels": [], "source": [sw, sh]}

    def blur_bg(src_rect):
        if cfg.background == "black":
            return {"kind": "solid", "color": "#000000"}
        if cfg.background == "dark":
            return {"kind": "solid", "color": "#0b0b12"}
        return {"kind": "blur", "src": list(src_rect)}

    if kind in ("facecam_top", "facecam_bottom"):
        top_h = _even(CH * cfg.facecam_share)
        gap = cfg.gap
        bot_h = CH - top_h - gap
        fc_h_y = 0 if kind == "facecam_top" else bot_h + gap
        gp_y = top_h + gap if kind == "facecam_top" else 0
        plan["panels"].append({
            "id": "facecam", "src": _cover(fc, CW, top_h, cfg.facecam_focus_x, cfg.facecam_focus_y),
            "dst": [0, fc_h_y, CW, top_h]})
        gp_dst = [0, gp_y, CW, bot_h]
        if cfg.gameplay_fit == "cover":
            plan["panels"].append({
                "id": "gameplay",
                "src": _cover(gp, CW, bot_h, cfg.gameplay_focus_x, cfg.gameplay_focus_y, cfg.gameplay_zoom),
                "dst": gp_dst, "zoomable": True})
        else:
            src_r, rel = _contain(gp, CW, bot_h)
            plan["background"] = blur_bg(gp)
            plan["background_rect"] = gp_dst
            plan["panels"].append({"id": "gameplay", "src": src_r,
                                   "dst": [rel[0], gp_y + rel[1], rel[2], rel[3]], "zoomable": False})
    elif kind == "pip":
        plan["panels"].append({
            "id": "gameplay", "src": _cover(gp, CW, CH, cfg.gameplay_focus_x, cfg.gameplay_focus_y, cfg.gameplay_zoom),
            "dst": [0, 0, CW, CH], "zoomable": True})
        pw = _even(CW * cfg.pip_scale)
        ph = _even(pw * fc[3] / fc[2])
        m = 36
        x = m if "left" in cfg.pip_corner else CW - pw - m
        y = 150 if "top" in cfg.pip_corner else CH - ph - 360
        plan["panels"].append({"id": "facecam", "src": list(fc), "dst": [x, y, pw, ph], "border": 5})
    elif kind == "blur_fit":
        src_r, rel = _contain((0, 0, sw, sh), CW, CH)
        plan["background"] = blur_bg((0, 0, sw, sh))
        plan["panels"].append({"id": "gameplay", "src": src_r, "dst": rel, "zoomable": False})
    else:  # fill / gameplay_only
        region = (0, 0, sw, sh) if kind == "fill" else gp
        plan["panels"].append({
            "id": "gameplay", "src": _cover(region, CW, CH, cfg.gameplay_focus_x, cfg.gameplay_focus_y, cfg.gameplay_zoom),
            "dst": [0, 0, CW, CH], "zoomable": True})
    return plan
