import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import numpy as np  # noqa: E402

from sheeshify import media  # noqa: E402
from sheeshify.pipeline import captions, highlights, hinglish, layout  # noqa: E402
from sheeshify.schemas import CaptionCfg, HookCfg, LayoutCfg, Region, Setup  # noqa: E402


def words(text, t0=0.0, step=0.4):
    out, t = [], t0
    for w in text.split():
        out.append({"w": w, "start": round(t, 3), "end": round(t + step * 0.9, 3)})
        t += step
    return out


# ---------------------------------------------------------------- layout

def test_facecam_top_plan_covers_canvas_exactly():
    cfg = LayoutCfg(kind="facecam_top", facecam=Region(x=0, y=0.43, w=0.2, h=0.22))
    plan = layout.build_plan(cfg, 1920, 1080)
    assert plan["kind"] == "facecam_top"
    fc, gp = plan["panels"]
    assert fc["id"] == "facecam" and gp["id"] == "gameplay"
    # panels stack with no gap and fill 1080x1920
    assert fc["dst"][0] == 0 and fc["dst"][2] == 1080
    assert fc["dst"][1] + fc["dst"][3] == gp["dst"][1]
    assert gp["dst"][1] + gp["dst"][3] == 1920
    for p in plan["panels"]:
        sx, sy, sw, sh = p["src"]
        assert sx >= 0 and sy >= 0 and sx + sw <= 1920 and sy + sh <= 1080
        # cover crop keeps the destination aspect ratio
        assert abs(sw / sh - p["dst"][2] / p["dst"][3]) < 0.02
        assert all(v % 2 == 0 for v in p["src"] + p["dst"])


def test_facecam_layout_without_region_falls_back():
    plan = layout.build_plan(LayoutCfg(kind="facecam_top", facecam=None), 1920, 1080)
    assert plan["kind"] == "gameplay_only" and len(plan["panels"]) == 1


def test_blur_fit_has_background_and_centered_panel():
    plan = layout.build_plan(LayoutCfg(kind="blur_fit"), 1920, 1080)
    assert plan["background"]["kind"] == "blur"
    dx, dy, dw, dh = plan["panels"][0]["dst"]
    assert dw == 1080 and abs(dy + dh / 2 - 960) <= 2


def test_gameplay_zoom_shrinks_crop():
    a = layout.build_plan(LayoutCfg(kind="fill", gameplay_zoom=1.0), 1920, 1080)["panels"][0]["src"]
    b = layout.build_plan(LayoutCfg(kind="fill", gameplay_zoom=2.0), 1920, 1080)["panels"][0]["src"]
    assert b[2] < a[2] and b[3] < a[3]


# ---------------------------------------------------------------- captions

def test_group_words_respects_count_and_pauses():
    seq = words("one two three four five six") + words("after pause", t0=10)
    lines = captions.group_words(seq, 3)
    assert [len(l) for l in lines] == [3, 3, 2]


def test_ass_contains_karaoke_events_and_hook():
    seq = words("yo bro what is that", t0=5)
    ass = captions.build_ass(seq, 5.0, 12.0, CaptionCfg(style="hormozi"), "Crazy moment", HookCfg())
    assert "[Events]" in ass and "Style: Cap" in ass and "Style: Hook" in ass
    assert ass.count("Dialogue:") >= len(seq) + 1   # one event per word + hook
    assert "CRAZY MOMENT" in ass
    # events are relative to clip start
    assert "Dialogue: 1,0:00:00.00" in ass


def test_emoji_and_override_braces_are_stripped():
    cleaned = captions.clean_text("hi {\\an8} 😂🔥 bro")
    assert "{" not in cleaned and "}" not in cleaned and "\\" not in cleaned and "🔥" not in cleaned
    assert "😂" not in captions.clean_text("lol 😂")
    assert "{" not in captions.clean_text("{x}")


def test_srt_format():
    srt = captions.build_srt(words("hello world again", t0=2), 2.0, 6.0)
    assert srt.startswith("1\n00:00:00,000 --> ")


# ---------------------------------------------------------------- hinglish

def test_hinglish_common_and_rules():
    assert hinglish.to_hinglish_word("भाई") == "bhai"
    assert hinglish.to_hinglish_word("क्या") == "kya"
    assert hinglish.to_hinglish_word("मतलब") == "matlab"
    assert hinglish.to_hinglish_word("game") == "game"          # latin passes through
    assert hinglish.to_hinglish_word("सुनो।") == "suno."
    assert not hinglish.has_devanagari(hinglish.to_hinglish_text("ये बहुत मस्त है भाई"))


# ---------------------------------------------------------------- highlights

def fake_transcript(duration=300):
    segs = []
    t = 0.0
    while t < duration - 10:
        txt = "so we are just walking around here." if int(t) % 60 else "OH MY GOD NO WAY THAT IS INSANE!"
        w = words(txt, t0=t, step=0.35)
        segs.append({"id": len(segs), "start": t, "end": w[-1]["end"], "text": txt, "words": w})
        t += 6
    return {"segments": segs}


def test_units_split_on_sentences():
    units = highlights.make_units(fake_transcript(60))
    assert len(units) >= 8 and all(u["end"] > u["start"] for u in units)


def test_candidates_respect_length_and_prefer_loud_moments():
    dur = 300.0
    tr = fake_transcript(dur)
    n = int(dur / 0.5) + 1
    z = np.zeros(n)
    z[int(125 / 0.5): int(130 / 0.5)] = 6.0          # shout at ~2:05
    audio = {"z": z.tolist()}
    setup = Setup(min_len=15, max_len=40, clip_count=3)
    units = highlights.make_units(tr)
    curve = highlights.build_curve(dur, audio, None, units, tr)
    cands = highlights.make_candidates(curve, units, dur, setup, 3)
    assert cands, "no candidates"
    best = cands[0]
    assert 110 <= best["peak"] <= 140
    for c in cands:
        assert setup.min_len * 0.6 <= c["end"] - c["start"] <= setup.max_len + 0.5
        assert 0 <= c["start"] < c["end"] <= dur


def test_pick_without_ai_returns_non_overlapping_clips(monkeypatch):
    from sheeshify import llm
    monkeypatch.setattr(llm, "resolve", lambda *a, **k: None)
    dur = 600.0
    tr = fake_transcript(dur)
    n = int(dur / 0.5) + 1
    z = np.zeros(n)
    for c in (100, 250, 420):
        z[int(c / 0.5): int((c + 4) / 0.5)] = 6.0
    setup = Setup(min_len=15, max_len=45, clip_count=3)
    clips = highlights.pick(tr, {"z": z.tolist()}, None, dur, setup, {"title": "t", "uploader": "u"}, lambda m: None, lambda f, m: None)
    assert len(clips) == 3
    spans = sorted((c["start"], c["end"]) for c in clips)
    assert all(a[1] <= b[0] + 2.0 for a, b in zip(spans, spans[1:]))
    assert all(c["title"] and c["hook"] and c["hashtags"] for c in clips)


def test_llm_json_extraction():
    from sheeshify import llm
    assert llm.extract_json('```json\n{"clips": []}\n```') == {"clips": []}
    assert llm.extract_json('Sure! here: [1,2,3] done') == [1, 2, 3]


# ---------------------------------------------------------------- misc

def test_safe_name_is_windows_safe():
    n = media.safe_name('GTA 6: "Day 5" / Part?* <final>.')
    assert not any(c in n for c in '<>:"/\\|?*') and not n.endswith(".")
    assert media.safe_name("???") == "untitled"


# ---------------------------------------------------------------- AI re-rank (mocked model)

def test_llm_rerank_validates_and_merges(monkeypatch):
    from sheeshify import llm
    dur = 600.0
    tr = fake_transcript(dur)
    n = int(dur / 0.5) + 1
    z = np.zeros(n)
    z[int(250 / 0.5): int(254 / 0.5)] = 6.0
    z[int(420 / 0.5): int(424 / 0.5)] = 5.0
    setup = Setup(min_len=15, max_len=45, clip_count=2)
    units = highlights.make_units(tr)
    curve = highlights.build_curve(dur, {"z": z.tolist()}, None, units, tr)
    cands = highlights.make_candidates(curve, units, dur, setup, 2)
    first = cands[0]
    inside = highlights._units_between(units, first["start"], first["end"])

    reply = {"clips": [
        {"cand": first["cand"], "start_unit": inside[0]["id"], "end_unit": inside[-1]["id"], "score": 90,
         "title": "He did WHAT?!", "hook": "no way he did that", "description": "wild", "hashtags": ["gta6", "#shorts"], "reason": "payoff"},
        {"cand": 999, "start_unit": 0, "end_unit": 1, "score": 99, "title": "ghost"},               # unknown candidate -> ignored
        {"cand": first["cand"], "start_unit": 0, "end_unit": 1, "score": 50, "title": "duplicate"},  # duplicate -> ignored
    ]}
    monkeypatch.setattr(llm, "complete_json", lambda *a, **k: reply)
    out = highlights.rerank_with_llm({"name": "x", "kind": "openai"}, cands, units, "vid", setup, 2, dur)
    assert len(out) == 1
    c = out[0]
    assert c["title"] == "He did WHAT?!" and c["hashtags"] == ["#gta6", "#shorts"]
    assert setup.min_len * 0.7 <= c["end"] - c["start"] <= setup.max_len * 1.15
    assert c["final"] == round(0.35 * c["heur"] + 0.65 * 90, 1)


def test_llm_rerank_rejects_out_of_range_units(monkeypatch):
    from sheeshify import llm
    dur = 600.0
    tr = fake_transcript(dur)
    setup = Setup(min_len=15, max_len=45, clip_count=2)
    units = highlights.make_units(tr)
    n = int(dur / 0.5) + 1
    z = np.zeros(n)
    z[int(250 / 0.5): int(254 / 0.5)] = 6.0
    curve = highlights.build_curve(dur, {"z": z.tolist()}, None, units, tr)
    cands = highlights.make_candidates(curve, units, dur, setup, 2)
    far = units[-1]["id"]    # a unit nowhere near the candidate: would make a clip that misses the peak
    reply = {"clips": [{"cand": cands[0]["cand"], "start_unit": 0, "end_unit": far, "score": 80, "title": "t", "hook": "h"}]}
    monkeypatch.setattr(llm, "complete_json", lambda *a, **k: reply)
    out = highlights.rerank_with_llm({"name": "x", "kind": "openai"}, cands, units, "vid", setup, 2, dur)
    assert out[0]["start"] == cands[0]["start"] and out[0]["end"] == cands[0]["end"]   # fell back to safe bounds


def test_export_folder_not_shared_between_projects(tmp_path):
    from sheeshify.engine import _taken_by_other
    root = tmp_path / "vid"
    assert not _taken_by_other(root, "a")
    root.mkdir()
    (root / ".sheeshify_project").write_text("a")
    assert not _taken_by_other(root, "a") and _taken_by_other(root, "b")
    plain = tmp_path / "manual"
    plain.mkdir()
    assert not _taken_by_other(plain, "a")            # empty folder is fine
    (plain / "x.txt").write_text("hi")
    assert _taken_by_other(plain, "a")                # someone's files: don't touch


# ---------------------------------------------------------------- GTA tags, broken characters, size limits

def test_gta_tags_from_full_name_or_video_title():
    c = {"start": 0, "end": 30, "peak": 10}
    for ctx, title in (("Grand Theft Auto 6 gameplay stream", ""), ("gameplay", "MY GIRLFRIEND IS BACK | GTA 6 #3"), ("GTAVI night", "")):
        assert "#gta6" in highlights._fallback_meta(c, [], ctx, None, True, title)["hashtags"], (ctx, title)
    assert "#gta6" not in highlights._fallback_meta(c, [], "Minecraft survival", None, True, "day 1")["hashtags"]


def test_clean_transcript_removes_broken_characters():
    from sheeshify.pipeline import transcribe
    tr = {"segments": [{"id": 0, "start": 0, "end": 2, "text": "x", "words": words("wahan va� � chalo")},
                       {"id": 1, "start": 3, "end": 4, "text": "x", "words": words("�", t0=3)}]}
    segs = tr["segments"]
    transcribe.clean_transcript(tr)
    assert tr["segments"] is segs and len(segs) == 1          # edited in place, empty segment dropped
    assert segs[0]["text"] == "wahan va chalo"


def test_big_requests_shrink_to_the_provider_budget():
    dur = 3600.0
    tr = fake_transcript(dur)
    n = int(dur / 0.5) + 1
    z = np.zeros(n)
    for c in range(100, 3500, 90):
        z[int(c / 0.5): int((c + 4) / 0.5)] = 6.0
    setup = Setup(clip_count=5)
    units = highlights.make_units(tr)
    cands = highlights.make_candidates(highlights.build_curve(dur, {"z": z.tolist()}, None, units, tr), units, dur, setup, 5)
    big_pool, big = highlights._fit_prompt(cands, units, "t", setup, 5, 24000)
    small_pool, small = highlights._fit_prompt(cands, units, "t", setup, 5, 3000)
    assert len(small) // 3 <= 3000 < len(big) // 3 + 1 or len(small) < len(big)
    assert 1 <= len(small_pool) <= len(big_pool)


def test_openrouter_key_under_anthropic_variable_is_ignored(monkeypatch):
    from sheeshify import config
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-or-not-an-anthropic-key")
    assert config.env_key("anthropic") == ""
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-ant-example")
    assert config.env_key("anthropic") == "sk-ant-example"
