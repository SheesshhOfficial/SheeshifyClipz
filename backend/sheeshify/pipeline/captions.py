"""Caption + hook rendering as ASS subtitles (word-by-word karaoke, pop, pill, glow) and SRT export."""
from __future__ import annotations

import re
from functools import lru_cache
from pathlib import Path
from typing import Optional

from PIL import ImageFont

from .. import config
from ..schemas import CaptionCfg, HookCfg

# size is in ASS px on a 1080x1920 canvas
STYLES: dict[str, dict] = {
    "hormozi": {"label": "Hormozi", "font": "THEBOLDFONT", "size": 84, "color": "#FFFFFF", "highlight": "#00FF66",
                "stroke": 7, "uppercase": True, "words": 3, "pos_y": 0.74, "pop": True, "box": True,
                "box_color": "#00B84A", "shadow": 3},
    "mrbeast": {"label": "MrBeast", "font": "Anton-Regular", "size": 96, "color": "#FFE600", "highlight": "#FFFFFF",
                "stroke": 8, "uppercase": True, "words": 3, "pos_y": 0.72, "pop": True, "box": False,
                "box_color": "#FF1F1F", "shadow": 4, "outline_color": "#000000"},
    "gta6": {"label": "GTA 6 Sunset", "font": "BebasNeue-Regular", "size": 112, "color": "#FFFFFF", "highlight": "#FF4FA3",
             "stroke": 7, "uppercase": True, "words": 3, "pos_y": 0.74, "pop": True, "box": False,
             "box_color": "#FF4FA3", "shadow": 5, "outline_color": "#2A0B3B", "emphasis": "#FFB347"},
    "tiktok": {"label": "TikTok", "font": "TikTokSans-Bold", "size": 78, "color": "#FFFFFF", "highlight": "#FE2C55",
               "stroke": 6, "uppercase": False, "words": 4, "pos_y": 0.76, "pop": True, "box": False,
               "box_color": "#FE2C55", "shadow": 2},
    "clean": {"label": "Clean", "font": "Poppins-ExtraBold", "size": 72, "color": "#FFFFFF", "highlight": "#FFD60A",
              "stroke": 5, "uppercase": False, "words": 4, "pos_y": 0.77, "pop": False, "box": False,
              "box_color": "#FFD60A", "shadow": 3},
    "neon": {"label": "Neon", "font": "Poppins-ExtraBold", "size": 76, "color": "#E8FFFF", "highlight": "#00F0FF",
             "stroke": 5, "uppercase": True, "words": 3, "pos_y": 0.74, "pop": True, "box": False,
             "box_color": "#00F0FF", "shadow": 0, "outline_color": "#003B4A", "glow": True},
    "boxed": {"label": "Boxed", "font": "TikTokSans-Bold", "size": 70, "color": "#FFFFFF", "highlight": "#FFD60A",
              "stroke": 0, "uppercase": False, "words": 5, "pos_y": 0.78, "pop": False, "box": False,
              "box_color": "#000000", "shadow": 0, "bg_box": True},
    "minimal": {"label": "Minimal", "font": "TikTokSans-Regular", "size": 62, "color": "#FFFFFF", "highlight": "#FFFFFF",
                "stroke": 3, "uppercase": False, "words": 6, "pos_y": 0.8, "pop": False, "box": False,
                "box_color": "#FFFFFF", "shadow": 2},
}


# ------------------------------------------------------------------ fonts

@lru_cache(maxsize=1)
def font_registry() -> dict[str, dict]:
    """key (file stem) -> {family, file, bold}. Family names are read from the font files themselves."""
    reg: dict[str, dict] = {}
    if not config.FONTS.exists():
        return reg
    for f in sorted(config.FONTS.glob("*.[to]tf")):
        try:
            family, style = ImageFont.truetype(str(f), 40).getname()
        except OSError:
            continue
        reg[f.stem] = {"family": family, "style": style, "file": f.name,
                       "bold": style.lower() in ("bold", "black", "heavy")}
    return reg


def _family(key: Optional[str], fallback: str) -> tuple[str, bool]:
    reg = font_registry()
    for k in (key, fallback):
        if k and k in reg:
            return reg[k]["family"], reg[k]["bold"]
    if reg:
        v = next(iter(reg.values()))
        return v["family"], v["bold"]
    return "Arial", True


def stage_fonts(dest: Path) -> None:
    """Copy fonts next to the ASS files so libass finds them with a relative fontsdir."""
    dest.mkdir(parents=True, exist_ok=True)
    for f in config.FONTS.glob("*.[to]tf"):
        t = dest / f.name
        if not t.exists():
            t.write_bytes(f.read_bytes())


# ------------------------------------------------------------------ helpers

def _ass_color(hex_color: str, alpha: int = 0) -> str:
    h = hex_color.lstrip("#")
    if len(h) == 8:  # RRGGBBAA (css) -> alpha
        alpha = 255 - int(h[6:8], 16)
        h = h[:6]
    r, g, b = h[0:2], h[2:4], h[4:6]
    return f"&H{alpha:02X}{b}{g}{r}".upper()


def _ts(t: float) -> str:
    t = max(0.0, t)
    cs = int(round(t * 100))
    h, rem = divmod(cs, 360000)
    m, rem = divmod(rem, 6000)
    s, c = divmod(rem, 100)
    return f"{h:d}:{m:02d}:{s:02d}.{c:02d}"


_EMOJI = re.compile("[\U0001F000-\U0001FAFF☀-➿⬀-⯿️‍]+")


def clean_text(text: str) -> str:
    text = _EMOJI.sub("", text).replace("\ufffd", "")
    text = text.replace("{", "(").replace("}", ")").replace("\\", "/")
    return text.strip()


def resolve_style(cfg: CaptionCfg) -> dict:
    base = dict(STYLES.get(cfg.style, STYLES["hormozi"]))
    if cfg.font:
        base["font"] = cfg.font
    if cfg.size:
        base["size"] = cfg.size
    if cfg.pos_y is not None:
        base["pos_y"] = cfg.pos_y
    if cfg.color:
        base["color"] = cfg.color
    if cfg.highlight:
        base["highlight"] = cfg.highlight
        if base.get("box"):
            base["box_color"] = cfg.highlight
    if cfg.stroke is not None:
        base["stroke"] = cfg.stroke
    if cfg.uppercase is not None:
        base["uppercase"] = cfg.uppercase
    if cfg.words_per_line:
        base["words"] = cfg.words_per_line
    if cfg.word_pop is not None:
        base["pop"] = cfg.word_pop
    if cfg.box is not None:
        base["box"] = cfg.box
    return base


def group_words(words: list[dict], per_line: int, max_chars: int = 22) -> list[list[dict]]:
    """Split a word list into on-screen lines: by count, length, sentence ends and long pauses."""
    lines: list[list[dict]] = []
    cur: list[dict] = []
    chars = 0
    for i, w in enumerate(words):
        txt = clean_text(w["w"])
        if not txt:
            continue
        w = {**w, "w": txt}
        gap = w["start"] - cur[-1]["end"] if cur else 0
        if cur and (len(cur) >= per_line or chars + len(txt) + 1 > max_chars or gap > 0.8):
            lines.append(cur)
            cur, chars = [], 0
        cur.append(w)
        chars += len(txt) + 1
        if re.search(r"[.!?…]$", txt) and len(cur) >= 2:
            lines.append(cur)
            cur, chars = [], 0
    if cur:
        lines.append(cur)
    return lines


# ------------------------------------------------------------------ ASS

def _header(styles: list[str]) -> str:
    return (
        "[Script Info]\nScriptType: v4.00+\nPlayResX: 1080\nPlayResY: 1920\nWrapStyle: 2\n"
        "ScaledBorderAndShadow: yes\nYCbCr Matrix: TV.709\n\n[V4+ Styles]\n"
        "Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, "
        "Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, "
        "MarginR, MarginV, Encoding\n" + "\n".join(styles) + "\n\n[Events]\n"
        "Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text\n"
    )


def build_ass(words: list[dict], clip_start: float, clip_end: float, caption: CaptionCfg,
              hook_text: Optional[str], hook: HookCfg, sample_text: Optional[str] = None) -> str:
    """ASS for one clip. `words` are in source time; output events are relative to clip_start."""
    st = resolve_style(caption)
    family, bold = _family(st["font"], "THEBOLDFONT")
    size = int(st["size"])
    outline_hex = st.get("outline_color", "#000000")
    shadow = st.get("shadow", 2)
    bg_box = bool(st.get("bg_box"))
    border_style = 3 if bg_box else 1
    back = _ass_color("#000000", alpha=110 if bg_box else 160)
    outline_w = 14 if bg_box else st["stroke"]
    outline_col = _ass_color("#000000", alpha=110) if bg_box else _ass_color(outline_hex)
    styles = [
        f"Style: Cap,{family},{size},{_ass_color(st['color'])},{_ass_color(st['highlight'])},{outline_col},{back},"
        f"{-1 if bold else 0},0,0,0,100,100,1,0,{border_style},{outline_w},{shadow},5,60,60,60,1"
    ]
    hook_family, hook_bold = _family(hook.font or st["font"], "THEBOLDFONT")
    styles.append(
        f"Style: Hook,{hook_family},{int(hook.size)},{_ass_color(hook.color)},&H000000FF,{_ass_color(hook.box_color)},"
        f"{_ass_color('#000000', alpha=140)},{-1 if hook_bold else 0},0,0,0,100,100,1,0,3,18,0,5,70,70,60,1"
        if hook.box else
        f"Style: Hook,{hook_family},{int(hook.size)},{_ass_color(hook.color)},&H000000FF,{_ass_color('#000000')},"
        f"{_ass_color('#000000', alpha=120)},{-1 if hook_bold else 0},0,0,0,100,100,0,0,1,5,2,5,70,70,60,1")
    out = [_header(styles)]
    y = int(1920 * st["pos_y"])
    events: list[str] = []

    seq: list[dict] = []
    if sample_text:
        t0 = 0.0
        for i, tok in enumerate(sample_text.split()):
            seq.append({"w": tok, "start": t0 + i * 0.4, "end": t0 + i * 0.4 + 0.38})
        clip_start = 0.0
    else:
        seq = [w for w in words if w["end"] > clip_start and w["start"] < clip_end]

    if caption.enabled and seq:
        upper = bool(st["uppercase"])
        pop = bool(st["pop"])
        hi = _ass_color(st["highlight"])
        base = _ass_color(st["color"])
        box_col = _ass_color(st.get("box_color", st["highlight"]))
        glow = bool(st.get("glow"))
        for line_i, line in enumerate(group_words(seq, int(st["words"]))):
            line_end_abs = line[-1]["end"]
            nxt = None
            # hold the line a little, but never overlap the next one
            for later in group_words(seq, int(st["words"]))[line_i + 1: line_i + 2]:
                nxt = later[0]["start"]
            hold_to = min(line_end_abs + 0.25, nxt if nxt is not None else line_end_abs + 0.25)
            for wi, w in enumerate(line):
                a = max(0.0, w["start"] - clip_start)
                b_abs = line[wi + 1]["start"] if wi + 1 < len(line) else hold_to
                b = max(a + 0.05, b_abs - clip_start)
                parts = []
                for wj, x in enumerate(line):
                    txt = x["w"].upper() if upper else x["w"]
                    if wj == wi:
                        tag = f"\\1c{hi}"
                        if st.get("box"):
                            tag += f"\\3c{box_col}\\bord{max(int(outline_w), 10)}\\shad0"
                        if glow:
                            tag += f"\\3c{hi}\\blur6\\bord9"
                        if pop:
                            tag += "\\fscx100\\fscy100\\t(0,70,\\fscx116\\fscy116)\\t(70,150,\\fscx108\\fscy108)"
                        parts.append("{" + tag + "}" + txt + "{\\r}")
                    else:
                        parts.append(txt)
                text = " ".join(parts)
                events.append(
                    f"Dialogue: 1,{_ts(a)},{_ts(b)},Cap,,0,0,0,,{{\\an5\\pos(540,{y})}}{text}")

    if hook_text and hook.enabled:
        ht = clean_text(hook_text)
        wrapped = _wrap(ht.upper() if hook.uppercase else ht, 18 if hook.uppercase else 24)
        end = min(hook.seconds, max(1.0, clip_end - clip_start - 0.2))
        hy = int(1920 * hook.pos_y)
        events.append(
            f"Dialogue: 2,{_ts(0.15)},{_ts(end)},Hook,,0,0,0,,"
            f"{{\\an5\\pos(540,{hy})\\fad(160,220)\\fscx88\\fscy88\\t(0,200,\\fscx100\\fscy100)}}{wrapped}")

    out.extend(e + "\n" for e in events)
    return "".join(out)


def _wrap(text: str, width: int) -> str:
    words, lines, cur = text.split(), [], ""
    for w in words:
        if cur and len(cur) + 1 + len(w) > width:
            lines.append(cur)
            cur = w
        else:
            cur = f"{cur} {w}".strip()
    if cur:
        lines.append(cur)
    return "\\N".join(lines)


# ------------------------------------------------------------------ SRT

def _srt_ts(t: float) -> str:
    ms = int(round(max(0, t) * 1000))
    h, ms = divmod(ms, 3_600_000)
    m, ms = divmod(ms, 60_000)
    s, ms = divmod(ms, 1000)
    return f"{h:02d}:{m:02d}:{s:02d},{ms:03d}"


def build_srt(words: list[dict], clip_start: float, clip_end: float, per_line: int = 6) -> str:
    seq = [w for w in words if w["end"] > clip_start and w["start"] < clip_end]
    out = []
    for i, line in enumerate(group_words(seq, per_line, max_chars=42), 1):
        a, b = line[0]["start"] - clip_start, line[-1]["end"] - clip_start
        out.append(f"{i}\n{_srt_ts(a)} --> {_srt_ts(b)}\n{' '.join(w['w'] for w in line)}\n")
    return "\n".join(out)
