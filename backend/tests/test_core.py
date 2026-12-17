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

def test_extract_audio_preserves_a_gap_in_source_timestamps(tmp_path):
    import wave

    import pytest

    try:
        ffmpeg = media.ffmpeg_bin()
    except FileNotFoundError:
        pytest.skip("FFmpeg is required to verify audio timing")
    source = tmp_path / "audio_with_gap.mka"
    media.run([ffmpeg, "-v", "error", "-f", "lavfi", "-i", "sine=frequency=440:duration=3",
               "-af", "aselect=not(between(t\\,1\\,2))", "-c:a", "pcm_s16le", str(source)])
    result = media.extract_audio(source, tmp_path / media.AUDIO_CACHE_NAME)
    with wave.open(str(result), "rb") as audio:
        samples = np.frombuffer(audio.readframes(audio.getnframes()), dtype=np.int16)
    assert 47900 <= len(samples) <= 48100
    assert np.max(np.abs(samples[20000:28000])) == 0
    assert np.max(np.abs(samples[36000:44000])) > 300


def test_gta_tags_from_full_name_or_video_title():
    c = {"start": 0, "end": 30, "peak": 10}
    for ctx, title in (("Grand Theft Auto 6 gameplay stream", ""), ("gameplay", "MY GIRLFRIEND IS BACK | GTA 6 #3"), ("GTAVI night", "")):
        assert "#gta6" in highlights._fallback_meta(c, [], ctx, None, True, title)["hashtags"], (ctx, title)
    assert "#gta6" not in highlights._fallback_meta(c, [], "Minecraft survival", None, True, "day 1")["hashtags"]
    assert "#gta" not in highlights._fallback_meta(c, [], "RobRun gameplay", None, True, "GTA 6 comparison")["hashtags"]
    gta5 = highlights._fallback_meta(c, [], "GTA 5 gameplay", None)["hashtags"]
    assert "#gta" in gta5 and "#gta6" not in gta5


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


# ---------------------------------------------------------------- PNG overlays

def _png(w, h):
    import io
    from PIL import Image
    buf = io.BytesIO()
    Image.new("RGBA", (w, h), (255, 0, 0, 180)).save(buf, "PNG")
    return buf.getvalue()


def test_overlay_upload_validation_and_placement(tmp_path, monkeypatch):
    import pytest
    from sheeshify import config
    from sheeshify.pipeline import overlays
    from sheeshify.schemas import Overlay
    monkeypatch.setattr(config, "DATA", tmp_path)
    info = overlays.save(_png(400, 200), r"..\..\logo.png")
    assert info["name"] == "logo.png" and (info["width"], info["height"]) == (400, 200)
    assert overlays.path(info["file"]) and overlays.path("../settings.json") is None
    with pytest.raises(ValueError):
        overlays.save(b"not an image", "x.png")
    o = Overlay(file=info["file"], x=0.5, y=0.25, width=0.5)
    assert overlays.place(o, 400, 200) == (270, 345, 540, 270)
    assert [s["w"] for s in overlays.specs([o, o.model_copy(update={"enabled": False})])] == [540]
    assert overlays.missing([Overlay(file="0" * 16 + ".png", name="gone.png")]) == ["gone.png"]


def test_overlay_schema_rejects_paths():
    import pytest
    from sheeshify.schemas import Overlay
    for bad in ("../../x.png", "C:/x.png", "logo.png"):
        with pytest.raises(Exception):
            Overlay(file=bad)


def test_overlay_layers_around_captions():
    from sheeshify.pipeline import render
    from sheeshify.schemas import ExtrasCfg
    plan = layout.build_plan(LayoutCfg(kind="fill"), 1920, 1080)
    pngs = [{"path": "a", "x": 0, "y": 0, "w": 100, "h": 50, "opacity": 0.5, "above": False},
            {"path": "b", "x": 5, "y": 6, "w": 10, "h": 10, "opacity": 1.0, "above": True}]
    g = render.build_filter(plan, 10, 60, ExtrasCfg(), "c.ass", False, pngs)
    assert g.index("[1:v]") < g.index("ass=c.ass") < g.index("[2:v]") < g.index("[bar]")
    assert "colorchannelmixer=aa=0.500" in g and render._png_inputs(pngs) == ["-i", "a", "-i", "b"]


# ---------------------------------------------------------------- long audio: parts, offsets, resume

def _wav(path, seconds, quiet_at=()):
    import wave
    rng = np.random.default_rng(1)
    a = (rng.normal(0, 3000, int(seconds * 16000))).astype(np.int16)
    for q in quiet_at:
        a[int(q * 16000): int((q + 0.5) * 16000)] = 0
    with wave.open(str(path), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(16000)
        w.writeframes(a.tobytes())


class _FakeModel:
    """Says one word 1 s into whatever it is given; optionally dies on a chosen call."""

    def __init__(self, die_on=None):
        self.calls, self.die_on, self.lengths = 0, die_on, []

    def transcribe(self, audio, **kw):
        from types import SimpleNamespace as NS
        self.calls += 1
        if self.calls == self.die_on:
            raise RuntimeError("gpu died")
        self.lengths.append(len(audio) / 16000)
        w = NS(word=f"part{self.calls}", start=1.0, end=1.4, probability=0.9)
        return iter([NS(start=1.0, end=1.4, words=[w])]), NS(language="en")


def test_long_audio_is_split_at_quiet_points(tmp_path):
    from sheeshify.pipeline import transcribe as T
    f = tmp_path / "audio.wav"
    _wav(f, 100, quiet_at=(32.0, 58.0))
    bounds = T._chunk_bounds(f, chunk_s=30)
    cuts = [b / 16000 for _, b in bounds[:-1]]
    assert abs(cuts[0] - 32.2) < 0.5 and abs(cuts[1] - 58.2) < 0.5
    assert bounds[0][0] == 0 and bounds[-1][1] == 100 * 16000
    assert all(a[1] == b[0] for a, b in zip(bounds, bounds[1:]))      # no gaps, no overlap


def test_parts_get_absolute_times_and_resume_after_a_crash(tmp_path, monkeypatch):
    import pytest
    from sheeshify.pipeline import transcribe as T
    monkeypatch.setattr(T, "CHUNK_S", 30)
    real_bounds = T._chunk_bounds
    monkeypatch.setattr(T, "_chunk_bounds", lambda p: real_bounds(p, 30))
    f = tmp_path / "audio.wav"
    _wav(f, 100, quiet_at=(30.0, 60.0))
    monkeypatch.setattr(T, "_load", lambda *a: _FakeModel(die_on=3))
    with pytest.raises(RuntimeError):
        T.transcribe_inprocess(f, "en", "m", "cpu")
    assert list(tmp_path.glob("*.partial.json"))                     # two finished parts are on disk

    second = _FakeModel()
    monkeypatch.setattr(T, "_load", lambda *a: second)
    out = T.transcribe_inprocess(f, "en", "m", "cpu")
    starts = [s["start"] for s in out["segments"]]
    assert second.calls == len(real_bounds(f, 30)) - 2               # finished parts were not redone
    assert len(starts) == len(real_bounds(f, 30)) and starts == sorted(starts) and starts[1] > 30
    assert [s["id"] for s in out["segments"]] == list(range(len(starts)))
    assert out["duration"] == 100 and not list(tmp_path.glob("*.partial.json"))


def test_loudness_curve_streams_the_whole_file(tmp_path):
    from sheeshify.pipeline import signals
    f = tmp_path / "audio.wav"
    _wav(f, 150, quiet_at=(75.0,))
    a = signals.audio_energy(f, 150)
    assert len(a["db"]) == len(a["z"]) == len(a["peak"]) == 300
    assert a["db"][150] < a["db"][100] - 20


# ---------------------------------------------------------------- clip history

def _export(root, name):
    (root / "clips").mkdir(parents=True, exist_ok=True)
    (root / "subtitles").mkdir(exist_ok=True)
    for ext, folder in ((".mp4", "clips"), (".jpg", "clips"), (".srt", "subtitles")):
        (root / folder / (name + ext)).write_text(name)
    return {"id": name, "title": name, "file": str(root / "clips" / (name + ".mp4")), "thumb": str(root / "clips" / (name + ".jpg"))}


def test_history_moves_old_clips_and_keeps_every_batch(tmp_path):
    from pathlib import Path
    from sheeshify import history
    (tmp_path / "PUBLISH_KIT.md").write_text("kit one")
    first = history.archive(tmp_path, [_export(tmp_path, "01_a"), {"id": "never-rendered", "file": None}])
    folder = Path(first["folder"])
    assert folder.parent.name == "clipshistory" and len(first["clips"]) == 1
    for n in ("01_a.mp4", "01_a.jpg", "01_a.srt", "PUBLISH_KIT.md"):
        assert (folder / n).exists(), n
    assert not (tmp_path / "clips" / "01_a.mp4").exists() and not (tmp_path / "subtitles" / "01_a.srt").exists()
    assert Path(first["clips"][0]["file"]) == folder / "01_a.mp4"

    second = history.archive(tmp_path, [_export(tmp_path, "01_a")])      # same file name, same second
    assert second["folder"] != first["folder"] and (folder / "01_a.mp4").exists()
    assert history.archive(tmp_path, [{"id": "x", "file": None}]) is None


def test_finding_nothing_keeps_the_current_clips(tmp_path, monkeypatch):
    from sheeshify import config, engine, store
    from sheeshify.pipeline import highlights
    monkeypatch.setattr(config, "PROJECTS", tmp_path / "projects")
    (tmp_path / "projects").mkdir()
    clip = _export(tmp_path / "export", "01_keep")
    store.save({"id": "p1", "title": "t", "clips": [clip], "log": [], "setup": {}, "status": "done",
                "export_folder": str(tmp_path / "export"), "source": {"duration": 10}})
    me = engine.Engine.__new__(engine.Engine)            # no worker thread needed
    me._last_write = {}
    from sheeshify.media import CancelToken
    monkeypatch.setattr(highlights, "pick", lambda *a, **k: [])
    me._rank("p1", store.load("p1"), Setup(), {"segments": []}, None, None, CancelToken())
    assert [c["id"] for c in store.load("p1")["clips"]] == ["01_keep"] and Path(clip["file"]).exists()

    monkeypatch.setattr(highlights, "pick", lambda *a, **k: [{"id": "new", "file": None}])
    me._rank("p1", store.load("p1"), Setup(), {"segments": []}, None, None, CancelToken())
    p = store.load("p1")
    assert [c["id"] for c in p["clips"]] == ["new"] and [c["id"] for c in p["history"][0]["clips"]] == ["01_keep"]
    assert not Path(clip["file"]).exists() and Path(p["history"][0]["clips"][0]["file"]).exists()


def test_rerender_keeps_the_previous_version(tmp_path, monkeypatch):
    from pathlib import Path
    from sheeshify import config, engine, store
    from sheeshify.media import CancelToken
    from sheeshify.pipeline import render
    monkeypatch.setattr(config, "PROJECTS", tmp_path / "projects")
    (tmp_path / "projects").mkdir()
    root = tmp_path / "export"
    clip = _export(root, "01_Old_title")
    clip.update(rank=1, title="Old title", status="pending", start=0.0, end=5.0, keep=True,
                rendered_as={"title": "Old title"})
    Path(clip["file"]).write_text("old video")
    clip["title"] = "New title"                           # edited before re-rendering
    store.save({"id": "p2", "title": "t", "clips": [clip], "log": [], "setup": {}, "status": "done",
                "export_folder": str(root), "source": {"path": "x", "duration": 10}})
    me = engine.Engine.__new__(engine.Engine)
    me._last_write = {}
    monkeypatch.setattr(render, "render_clip", lambda src, info, c, setup, tr, out, *a: Path(out).write_text("new video"))
    monkeypatch.setattr(render, "thumbnail", lambda f, o, at: Path(o).write_text("thumb"))
    me._render_pending("p2", store.load("p2"), CancelToken(), None, force=True)

    p = store.load("p2")
    now, batch = p["clips"][0], p["history"][0]
    assert Path(now["file"]).read_text() == "new video" and "New_title" in now["file"] and now["status"] == "done"
    assert batch["reason"] == "re-render" and batch["clips"][0]["title"] == "Old title"     # labelled as it was
    assert Path(batch["clips"][0]["file"]).read_text() == "old video" and not Path(clip["file"]).exists()
    assert not list((root / "clips").glob("*.new.*"))

    # a second re-render of the same file name keeps that version too, in its own batch
    me._render_pending("p2", store.load("p2"), CancelToken(), None, force=True)
    assert len(store.load("p2")["history"]) == 2

    # a failed render must leave the current version where it is
    def boom(*a):
        raise ValueError("encoder exploded")
    monkeypatch.setattr(render, "render_clip", boom)
    me._render_pending("p2", store.load("p2"), CancelToken(), None, force=True)
    p = store.load("p2")
    assert len(p["history"]) == 2 and p["clips"][0]["status"] == "error"
    assert Path(p["clips"][0]["file"]).read_text() == "new video"


def test_new_render_never_overwrites_a_file_that_is_still_there(tmp_path):
    from sheeshify import history
    (tmp_path / "a.mp4").write_text("stuck old")
    (tmp_path / "a.new.mp4").write_text("new")
    got = history.place(tmp_path / "a.new.mp4", tmp_path / "a.mp4")
    assert got.name == "a (2).mp4" and got.read_text() == "new" and (tmp_path / "a.mp4").read_text() == "stuck old"


# ---------------------------------------------------------------- custom title / description endings

def test_custom_endings_are_appended_and_title_stays_within_youtube_limit():
    from sheeshify import publish
    custom = {"title_suffix": "  |  SheeshhClipz  ", "description_suffix": "Follow for more\nCredit: x\n"}
    assert publish.final_title("Big crash", custom) == "Big crash | SheeshhClipz"
    long = publish.final_title("word " * 40, custom)
    assert len(long) <= 100 and long.endswith("| SheeshhClipz") and "wor |" not in long     # cut at a word
    assert publish.final_description("What a crash", custom) == "What a crash\n\nFollow for more\nCredit: x"
    assert publish.final_title("Plain", None) == "Plain" and publish.final_description("d", {}) == "d"


def test_saving_custom_details_updates_kit_and_new_video_defaults(tmp_path, monkeypatch):
    import json
    from sheeshify import config, server, store
    monkeypatch.setattr(config, "PROJECTS", tmp_path / "projects")
    monkeypatch.setattr(config, "SETTINGS_FILE", tmp_path / "settings.json")
    (tmp_path / "projects").mkdir()
    root = tmp_path / "export"
    clip = _export(root, "01_a")
    clip.update(rank=1, title="Crash", description="Boom", hook="h", hashtags=["#gta6"], score=9, start=0, end=5,
                reason="", status="done", keep=True)
    for pid, title in (("a", "first"), ("b", "second")):
        store.save({"id": pid, "title": title, "url": "u", "clips": [clip], "log": [], "status": "done",
                    "setup": {}, "export_folder": str(root)})

    def remembered():
        return (config.load_settings().get("setup_defaults") or {}).get("custom") or {}

    server.put_setup("a", {"clip_count": 7})                                  # unrelated edit: nothing remembered
    assert not remembered() and not (root / "PUBLISH_KIT.md").exists()
    server.put_setup("a", {"custom": {"title_suffix": "#sheesh", "description_suffix": "bye"}})
    assert remembered()["title_suffix"] == "#sheesh"
    kit = json.loads((root / "publish_kit.json").read_text(encoding="utf-8"))
    assert kit[0]["title"] == "Crash #sheesh" and kit[0]["description"] == "Boom\n\nbye"
    assert store.load("a")["clips"][0]["title"] == "Crash"                    # the clip itself is untouched

    server.put_setup("b", {"custom": {"title_suffix": "only here", "for_new_videos": False}})
    assert remembered()["title_suffix"] == "#sheesh"                          # another video's text survives
    server.put_setup("a", {"custom": {"for_new_videos": False}})
    assert remembered()["title_suffix"] == ""                                 # switched off -> no longer carried
    got = server.get_project("a")["clips"][0]
    assert got["published_title"] == "Crash #sheesh" and got["title"] == "Crash"


# ---------------------------------------------------------------- separate download / processing lanes

def _projects(tmp_path, monkeypatch, **projects):
    from sheeshify import config, store
    monkeypatch.setattr(config, "PROJECTS", tmp_path / "projects")
    monkeypatch.setattr(config, "DATA", tmp_path)
    (tmp_path / "projects").mkdir()
    video = tmp_path / "source.mp4"
    video.write_text("x")
    for i, (pid, extra) in enumerate(projects.items()):
        has = extra.pop("has_source", False)
        store.save({"id": pid, "title": pid, "created_at": i, "status": "done", "log": [], "clips": [], "setup": {},
                    "source": {"path": str(video)} if has else None, **extra})
    return store


def _wait(cond, seconds=5.0):
    import time
    end = time.time() + seconds
    while time.time() < end:
        if cond():
            return True
        time.sleep(0.02)
    return False


def test_processing_does_not_wait_for_a_download(tmp_path, monkeypatch):
    import threading
    from sheeshify import engine
    store = _projects(tmp_path, monkeypatch, slow={}, second={}, ready={"has_source": True},
                      stream={"live_status": "is_live"})
    release, done = threading.Event(), []

    def fetch(self, pid, tok):
        if pid == "slow":
            release.wait(10)

    def execute(self, pid, action, kw, tok):
        done.append(pid)
        self._finish(pid, status="done")
    monkeypatch.setattr(engine.Engine, "_fetch", fetch)
    monkeypatch.setattr(engine.Engine, "_execute", execute)
    e = engine.Engine()
    for pid in ("slow", "second", "ready", "stream"):
        e.submit(pid)

    # while "slow" is still downloading: the ready project is processed and the live stream starts at once
    assert _wait(lambda: "ready" in done and "stream" in done), done
    assert "slow" not in done and "second" not in done and e.is_busy("slow") and e.is_busy("second")
    assert e.queue_info("second") == {"lane": "download", "position": 1, "next": "download"}

    release.set()
    assert _wait(lambda: "slow" in done and "second" in done), done        # handed over after downloading
    assert _wait(lambda: not any(e.is_busy(p) for p in done))
    assert store.load("slow")["job"] is None


def test_waiting_jobs_can_be_cancelled_and_describe_their_next_step(tmp_path, monkeypatch):
    from sheeshify import engine
    store = _projects(tmp_path, monkeypatch, a={"has_source": True}, b={"has_source": True, "clips": [{"id": "c"}]},
                      c={})
    e = engine.Engine(start=False)
    e.submit("a")
    e.submit("b", "render", force=True)
    e.submit("c")
    assert e.queue_info("a") == {"lane": "process", "position": 1, "next": "transcribe"}
    assert e.queue_info("b") == {"lane": "process", "position": 2, "next": "render"}
    assert store.load("b")["job"] == {"action": "render", "kw": {"force": True}}
    (store.project_dir("a") / "transcript.json").write_text("{}")
    assert e.queue_info("a")["next"] == "find clips"

    e.cancel("c")
    assert not e.is_busy("c") and store.load("c")["status"] == "cancelled" and store.load("c")["job"] is None


def test_restart_resumes_the_same_job_with_the_running_one_first(tmp_path, monkeypatch):
    from sheeshify import engine
    _projects(tmp_path, monkeypatch,
              older={"status": "queued"},
              running={"status": "downloading"},
              redo={"status": "queued", "has_source": True, "job": {"action": "render", "kw": {"force": True}}},
              finished={"status": "done"})
    e = engine.Engine(start=False)
    e.resume_pending()
    assert [j[0] for j in e.pending["download"]] == ["running", "older"]   # the half-done download goes first
    assert e.pending["process"] == [("redo", "render", {"force": True})]    # not turned into a fresh "run"
    assert not e.is_busy("finished")


# ---------------------------------------------------------------- unindexed recordings and facecam detection

def test_fragmented_recordings_are_detected_and_indexed(tmp_path):
    video = ["-f", "lavfi", "-i", "testsrc2=s=320x180:r=30:d=6", "-f", "lavfi", "-i", "sine=d=6",
             "-c:v", "libx264", "-g", "30", "-c:a", "aac", "-shortest"]
    normal, frag, ts = tmp_path / "normal.mp4", tmp_path / "frag.mp4", tmp_path / "ts.mp4"
    media.run([media.ffmpeg_bin(), "-y", "-v", "error", *video, str(normal)])
    media.run([media.ffmpeg_bin(), "-y", "-v", "error", *video, "-movflags", "frag_keyframe+empty_moov", str(frag)])
    media.run([media.ffmpeg_bin(), "-y", "-v", "error", *video, "-f", "mpegts", str(ts)])
    assert not media.needs_index(normal) and media.needs_index(frag) and media.needs_index(ts)
    for f in (frag, ts):
        got = media.make_seekable(f, duration=6.0)
        assert got == f and not media.needs_index(f) and abs(media.probe(f)["duration"] - 6.0) < 0.3
    assert not list(tmp_path.glob("*.indexing.mp4"))


def test_facecam_found_when_faces_split_inside_one_overlay(monkeypatch, tmp_path):
    """A small overlay (top-left) with two face-like things in it, plus full-screen camera shots elsewhere."""
    import cv2
    from sheeshify.pipeline import facecam
    rng = np.random.default_rng(3)
    frames, truth = [], {}
    for i in range(40):
        bg = cv2.resize(rng.integers(0, 255, (9, 16, 3), dtype=np.uint8), (1280, 720))
        boxes = []
        if i < 28:                                             # gameplay with the overlay
            bg[97:282, 0:280] = 20
            boxes = [(60, 150, 70, 70)] if i % 2 else [(140, 140, 70, 70)]
            if i % 3 == 0:
                boxes = []                                     # the detector often misses small faces
        else:                                                  # "just chatting": one huge face
            boxes = [(500, 200, 260, 260)]
        frames.append((float(i), bg))
        truth[i] = boxes
    seen = iter(range(40))
    monkeypatch.setattr(facecam, "sample_frames", lambda *a, **k: frames)
    monkeypatch.setattr(facecam, "_detect_faces", lambda gray, cascades: truth[next(seen)])
    det = facecam.detect(tmp_path / "x.mp4", 100.0)
    assert det["found"], det
    r = det["region"]
    assert r["x"] == 0 and abs(r["y"] - 97 / 720) < 0.01 and abs(r["w"] - 280 / 1280) < 0.01 and abs(r["h"] - 185 / 720) < 0.02


# ---------------------------------------------------------------- gameplay only

def test_candidates_stay_inside_gameplay():
    dur = 600.0
    tr = fake_transcript(dur)
    n = int(dur / 0.5) + 1
    z = np.zeros(n)
    for c in (60, 400, 500):                                   # the loudest moment (60 s) is during chatting
        z[int(c / 0.5): int((c + 4) / 0.5)] = 7.0 if c == 60 else 5.0
    setup = Setup(min_len=15, max_len=45)
    units = highlights.make_units(tr)
    curve = highlights.build_curve(dur, {"z": z.tolist()}, None, units, tr)
    allowed = np.zeros(curve["n"], bool)
    allowed[int(300 / 0.5):] = True                            # game on screen from 5:00
    cands = highlights.make_candidates(curve, units, dur, setup, 3, allowed)
    assert cands and all(c["start"] >= 300 and c["end"] <= dur for c in cands), [(c["start"], c["end"]) for c in cands]
    assert any(abs(c["peak"] - 402) < 8 for c in cands)
    assert any(abs(c["peak"] - 62) < 8 for c in highlights.make_candidates(curve, units, dur, setup, 3))


def test_overlay_scan_separates_gameplay_from_camera_screens(tmp_path, monkeypatch):
    from PIL import Image
    from sheeshify.pipeline import gameplay
    rng = np.random.default_rng(5)
    cam = (np.kron(rng.integers(0, 2, (9, 16)), np.ones((10, 10))) * 255).astype(np.uint8)   # fixed blocky overlay
    Image.fromarray(cam).save(tmp_path / "cam.png")
    video = tmp_path / "v.mp4"
    media.run([media.ffmpeg_bin(), "-y", "-v", "error", "-f", "lavfi", "-i", "testsrc2=s=640x360:r=10:d=200",
               "-i", str(tmp_path / "cam.png"), "-filter_complex", "[0:v][1:v]overlay=460:150:enable='lt(t,120)'",
               "-c:v", "libx264", "-g", "20", "-pix_fmt", "yuv420p", str(video)])
    monkeypatch.setattr(gameplay, "_has_face", lambda roi: float(((roi[8:96, 8:166].astype(int) > 128)).mean()) > 0.2
                        and float(np.abs(roi[6:96, 6:166].astype(int) - cam[:90, :160].astype(int)).mean()) < 40)
    box = {"x": 460 / 640, "y": 150 / 360, "w": 160 / 640, "h": 90 / 360}
    info = gameplay.scan(video, 200.0, box, 640, 360)
    assert info["method"] == "overlay", info
    m = gameplay.mask(info, 400, 0.5)
    assert m[: 2 * 110].mean() > 0.95 and m[2 * 130:].mean() < 0.05


def test_unknown_scenes_do_not_filter():
    from sheeshify.pipeline import gameplay
    assert gameplay.mask(None, 10, 0.5) is None
    assert gameplay.mask({"method": "unknown", "gameplay": [], "step": 4}, 10, 0.5) is None
