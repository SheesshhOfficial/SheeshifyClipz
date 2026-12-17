"""Repeat links, project storage and the personalized campaigns."""
import sys
import time
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from sheeshify import config, links, storage, store  # noqa: E402
from sheeshify.campaigns import specs  # noqa: E402


@pytest.fixture
def home(tmp_path, monkeypatch):
    """A throwaway data folder: nothing here touches the real projects or exports."""
    for name in ("DATA", "PROJECTS", "CACHE"):
        d = tmp_path / name.lower()
        d.mkdir()
        monkeypatch.setattr(config, name, d)
    settings = config.load_settings()
    settings["export_dir"] = str(tmp_path / "Exports")
    monkeypatch.setattr(config, "load_settings", lambda: settings)
    return tmp_path


def project(pid="p1", **extra):
    p = {"id": pid, "title": f"Stream {pid}", "url": "https://youtu.be/abc123", "video_id": "abc123", "status": "done",
         "cache_key": "yt_abc123", "clips": [], "log": [], "setup": {}, "created_at": time.time(), **extra}
    store.save(p)
    return p


# ---------------------------------------------------------------- repeat links

def test_same_video_is_recognised_through_another_link_spelling(home):
    project(export_folder=str(home / "Exports" / "Stream p1 [abc123]"))
    found = links.lookup("https://www.youtube.com/watch?v=abc123", "abc123")
    assert [x["id"] for x in found["projects"]] == ["p1"]
    assert found["projects"][0]["folder_name"] == "Stream p1 [abc123]"
    assert links.lookup("https://youtu.be/other", "other") == {"projects": [], "remembered": None, "key": "other"}


def test_link_and_folder_are_remembered_after_the_project_is_gone(home):
    folder = home / "Exports" / "Old stream [zzz]"
    folder.mkdir(parents=True)
    (folder / "source_link.url").write_text("[InternetShortcut]\nURL=https://youtu.be/zzz\n")
    links.backfill()
    found = links.lookup("https://youtu.be/zzz", "zzz")
    assert not found["projects"] and found["remembered"]["folder_name"] == "Old stream [zzz]"
    assert found["remembered"]["folder_exists"]


# ---------------------------------------------------------------- storage

def test_storage_lists_files_and_deletes_only_what_can_be_rebuilt(home):
    cache = config.CACHE / "yt_abc123"
    cache.mkdir(parents=True)
    video = cache / "source.mp4"
    video.write_bytes(b"v" * 5000)
    (cache / "audio.wav").write_bytes(b"a" * 300)
    (cache / "transcript_en.json").write_text("{}")
    export = home / "Exports" / "x"
    (export / "clips").mkdir(parents=True)
    (export / "clips" / "01.mp4").write_bytes(b"c" * 100)
    p = project(source={"path": str(video)}, export_folder=str(export))
    project("p2")

    report = storage.report(p)
    by_key = {i["key"]: i for i in report["items"]}
    assert by_key["source"]["label"] == "source.mp4" and by_key["source"]["size"] == 5000
    assert by_key["clips"]["size"] == 100 and by_key["clips"]["delete_note"] is None
    assert report["shared_with"] == ["Stream p2"]

    for key in ("clips", "transcript", "project"):
        with pytest.raises(PermissionError):
            storage.delete(p, key)
    with pytest.raises(KeyError):
        storage.delete(p, "../../etc")
    assert storage.delete(p, "source") == 5000 and not video.exists()
    assert not {i["key"]: i for i in storage.report(p)["items"]}["source"]["exists"]
    assert (export / "clips" / "01.mp4").exists()


def test_delete_project_reclaims_unshared_cache_and_keeps_exports(home, monkeypatch):
    from fastapi.testclient import TestClient
    from sheeshify import server
    from sheeshify.engine import Engine

    engine = Engine(start=False)
    monkeypatch.setattr(server, "get_engine", lambda: engine)
    cache = store.cache_dir("yt_abc123")
    video = cache / "source.mp4"
    video.write_bytes(b"video")
    export = home / "Exports" / "x"
    export.mkdir(parents=True)
    (export / "01.mp4").write_bytes(b"clip")
    project(source={"path": str(video)}, export_folder=str(export))
    project("p2", cache_key="yt_other", source={"path": str(video)})
    engine.submit("p1")
    client = TestClient(server.app, base_url="http://127.0.0.1:7420")

    assert client.delete("/api/projects/p1?delete_cache=true").json() == {"ok": True, "cache_shared": True}
    assert store.load("p1") is None and not engine.is_busy("p1") and video.exists()
    assert client.delete("/api/projects/p2").status_code == 200 and video.exists()

    external = home / "source.mkv"
    external.write_bytes(b"local media")
    project("p3", local=True, source={"path": str(external)})
    assert client.delete("/api/projects/p3?delete_cache=true").json() == {"ok": True, "cache_shared": False}
    assert not cache.exists()
    assert external.exists() and (export / "01.mp4").exists()


# ---------------------------------------------------------------- campaigns

def test_every_line_from_both_briefs_passes_its_own_rules():
    for cid, spec in specs.CAMPAIGNS.items():
        for fmt, lines in spec["text_bank"].items():
            for line in (lines if isinstance(lines, list) else [lines]):
                assert specs.text_problem(cid, line) is None, (cid, fmt, line)


@pytest.mark.parametrize("campaign,text", [
    ("djtunez", "this song is on the gta 6 radio"),
    ("djtunez", "new track in the gta 6 soundtrack"),
    ("djtunez", "smoking weed to this one"),
    ("310babii", "bro pulled a gun"),
    ("310babii", "   "),
])
def test_text_that_breaks_a_brief_is_refused(campaign, text):
    assert specs.text_problem(campaign, text)


def test_required_tags_come_first():
    for cid, spec in specs.CAMPAIGNS.items():
        for fmt in spec["formats"]:
            tags = specs.hashtags(cid, fmt)
            assert tags[: len(spec["required_tags"])] == spec["required_tags"] and len(tags) == len(set(tags))


def test_song_replaces_the_stream_audio_and_a_silent_copy_is_kept(home):
    import numpy as np
    from sheeshify import history, media
    from sheeshify.campaigns import run, songs
    from sheeshify.schemas import Setup

    video = home / "stream.mp4"
    media.run([media.ffmpeg_bin(), "-y", "-v", "error", "-f", "lavfi", "-i", "testsrc2=s=640x360:r=30:d=12", "-f", "lavfi",
               "-i", "sine=f=3000:d=12", "-c:v", "libx264", "-c:a", "aac", "-shortest", str(video)])
    track = {**specs.CAMPAIGNS["310babii"]["tracks"][0], "file": "test/song.m4a"}
    song = songs.path(track)
    song.parent.mkdir(parents=True)
    # quiet for 10 s, then loud: the clip should open on the drop
    media.run([media.ffmpeg_bin(), "-y", "-v", "error", "-f", "lavfi", "-i", "sine=f=400:d=30", "-af",
               "volume=0.05:enable='lt(t,10)',volume=4:enable='gte(t,10)'", "-c:a", "aac", str(song)])
    assert abs(songs.best_start(song, 8) - 10) <= 0.5

    proj = {"id": "p", "setup": Setup().model_dump(), "source": {**media.probe(video), "path": str(video)}}
    clip = {"id": "c1", "rank": 1, "format": "drifting", "start": 1.0, "end": 9.0, "text": "this slide was too clean",
            "track": track, "file": None}
    folder = home / "out"
    made = run.render_clip(proj, "310babii", clip, folder, "song", None)

    def level(path):
        return float(songs.loudness(Path(path)).mean())
    assert level(made["file"]) > 0.05 and level(made["silent"]) < 0.001
    assert Path(made["silent"]).name.endswith("_silent.mp4") and abs(made["song_start"] - 10) <= 0.5
    # the stream's 3 kHz tone is gone: what is left is the 400 Hz song
    raw = media.subprocess.run([media.ffmpeg_bin(), "-v", "error", "-i", made["file"], "-ac", "1", "-ar", "16000", "-f", "f32le", "-"],
                               capture_output=True, check=True).stdout
    spectrum = np.abs(np.fft.rfft(np.frombuffer(raw, dtype=np.float32)))
    peak = np.argmax(spectrum) * 16000 / (2 * (len(spectrum) - 1))
    assert abs(peak - 400) < 20

    again = run.render_clip(proj, "310babii", made, folder, "song", None)
    kept = list((folder / history.FOLDER).glob("*/*.mp4"))
    assert sorted(p.name.endswith("_silent.mp4") for p in kept) == [False, True]
    assert Path(again["file"]).exists() and Path(again["silent"]).exists()


# ---------------------------------------------------------------- live editor

def test_text_layer_is_transparent_apart_from_the_words(home):
    import cv2
    import numpy as np
    from sheeshify.campaigns import preview
    from sheeshify.schemas import Setup

    proj = {"setup": Setup().model_dump()}
    clip = {"format": "drifting", "start": 0, "end": 10}
    png = preview.text_image(proj, "310babii", clip, "this slide was too clean")
    image = cv2.imdecode(np.frombuffer(png, np.uint8), cv2.IMREAD_UNCHANGED)
    assert image.shape == (960, 540, 4)
    alpha = image[:, :, 3]
    rows = np.where(alpha.max(axis=1) > 200)[0]
    assert len(rows) and 60 < rows.min() and rows.max() < 260          # near the top, where the clip puts it
    assert alpha[400:].max() == 0 and (image[:, :, :3][alpha > 200] > 200).any()      # clear below, white letters


def test_suggestions_are_ten_and_follow_the_brief(home, monkeypatch):
    import numpy as np
    from sheeshify.campaigns import run, suggest, vision

    monkeypatch.setattr(run, "_grab", lambda *a: [np.zeros((72, 128, 3), np.uint8)] * 6)
    bad = ["this song is on the gta 6 radio", "smoking weed in vice city", "1. pov: the city never sleeps 😭", "#gta6 vibes",
           '"pov: the city never sleeps"']
    monkeypatch.setattr(vision, "ask", lambda *a, **k: {"lines": bad + [f"night drive idea number {i}" for i in range(6)]})
    clip = {"format": "night_drive", "start": 0, "end": 12, "text": "gta 6 radio is peak"}
    out = suggest.suggest({"source": {"path": "x"}}, "djtunez", clip)
    texts = [x["text"] for x in out]
    assert len(texts) == 10 == len(set(texts))
    assert texts[0] == "pov: the city never sleeps" and "gta 6 radio is peak" not in texts
    assert all(specs.text_problem("djtunez", t) is None for t in texts)
    assert [x["source"] for x in out].count("ai") == 7 and out[-1]["source"] == "brief"


def test_saved_song_start_is_used_for_new_clips(home):
    from sheeshify.campaigns import songs
    track = specs.CAMPAIGNS["djtunez"]["tracks"][1]
    assert songs.default_start(track) is None
    songs.set_default_start(track, 41.5)
    assert songs.default_start(track) == 41.5 and songs.default_start(specs.CAMPAIGNS["djtunez"]["tracks"][0]) is None
    songs.set_default_start(track, None)
    assert songs.default_start(track) is None


# ---------------------------------------------------------------- engine side jobs

def test_download_only_rests_without_making_clips(home, monkeypatch):
    from sheeshify import engine
    project(status="queued", url="https://youtu.be/new", clips=[])
    ran = []
    monkeypatch.setattr(engine.Engine, "_fetch", lambda self, pid, tok: store.update(pid, lambda p: p.update(source={"path": "x"})))
    monkeypatch.setattr(engine.Engine, "_run", lambda self, *a, **k: ran.append(a), raising=False)
    e = engine.Engine()
    e.submit("p1", "fetch")
    end = time.time() + 5
    while e.is_busy("p1") and time.time() < end:
        time.sleep(0.02)
    p = store.load("p1")
    assert p["status"] == "downloaded" and p["job"] is None and not ran


def test_stopping_a_waiting_campaign_leaves_the_project_done(home):
    from sheeshify import engine
    project(source={"path": "x"}, clips=[{"id": "keep"}])
    e = engine.Engine(start=False)
    e.submit("p1", "campaign", campaign="djtunez", restore="done")
    e.cancel("p1")
    p = store.load("p1")
    assert p["status"] == "done" and p["job"] is None and not e.is_busy("p1")
    assert p["campaigns"]["djtunez"]["status"] == "cancelled"


def test_campaigns_left_waiting_by_the_old_stop_are_repaired(home):
    from sheeshify import engine
    project(status="cancelled", clips=[{"id": "keep"}], job=None, campaigns={"djtunez": {"status": "queued"}})
    engine.Engine(start=False).resume_pending()
    p = store.load("p1")
    assert p["status"] == "done" and p["campaigns"]["djtunez"]["status"] == "cancelled"


def test_a_failed_campaign_does_not_mark_the_project_broken(home, monkeypatch):
    from sheeshify import engine
    from sheeshify.campaigns import run as campaign_run
    project(source={"path": str(home / "v.mp4")}, clips=[{"id": "keep"}])
    (home / "v.mp4").write_bytes(b"v")

    def boom(*a, **k):
        raise RuntimeError("no vision key")
    monkeypatch.setattr(campaign_run, "run", boom)
    monkeypatch.setattr(engine.Engine, "_fetch", lambda self, pid, tok: None)
    e = engine.Engine()
    e.submit("p1", "campaign", campaign="310babii", formats=["npc"], count=1, length=10, audio="mute", restore="done")
    end = time.time() + 5
    while (e.is_busy("p1") or store.load("p1")["campaigns"]["310babii"]["status"] != "error") and time.time() < end:
        time.sleep(0.02)
    p = store.load("p1")
    assert p["status"] == "done" and p["clips"] == [{"id": "keep"}]
    assert p["campaigns"]["310babii"]["status"] == "error" and "no vision key" in p["campaigns"]["310babii"]["error"]


# ---------------------------------------------------------------- API

def test_repeat_link_is_blocked_unless_asked_for(home, monkeypatch):
    from fastapi.testclient import TestClient
    from sheeshify import server
    from sheeshify.pipeline import download
    project()
    submitted = []

    class Stub:
        def submit(self, pid, action="run", **kw):
            submitted.append((pid, action))

        def queue_info(self, pid):
            return None

    monkeypatch.setattr(server, "get_engine", lambda: Stub())
    monkeypatch.setattr(download, "probe", lambda url: {"id": "abc123", "title": "Stream", "duration": 60})
    client = TestClient(server.app, base_url="http://127.0.0.1:7420")
    body = {"url": "https://www.youtube.com/watch?v=abc123", "auto_run": False, "download_only": True}
    refused = client.post("/api/projects", json=body)
    assert refused.status_code == 409 and "Stream p1" in refused.json()["detail"] and not submitted
    again = client.post("/api/projects", json={**body, "allow_duplicate": True})
    assert again.status_code == 200 and submitted == [(again.json()["id"], "fetch")]


# ---------------------------------------------------------------- Sonic movie edits

def test_sonic_text_rules(home):
    assert specs.text_problem("sonic", "shadow stole the whole movie") is None
    for bad in ("sonic 4 is coming", "new leak about the next movie", "link in bio", "see @sega", "follow for more", "release date news"):
        assert specs.text_problem("sonic", bad), bad
    for bank in specs.CAMPAIGNS["sonic"]["text_bank"].values():
        assert all(specs.text_problem("sonic", t) is None for t in bank)
    assert set(specs.CAMPAIGNS["sonic"]["text_bank"]) == set(specs.CAMPAIGNS["sonic"]["formats"])


def test_sonic_film_number_and_subtitles():
    from sheeshify.campaigns import sonic
    assert sonic.film_number("Sonic The Hedgehog (2020) 1080p.mkv") == 1
    assert sonic.film_number("Sonic The Hedgehog 2.2022.1080P.mkv") == 2
    assert sonic.film_number("Sonιc.The.Hedgehog.3.2024.1080p.mkv") == 3
    cues = sonic.parse_srt("1\n00:01:02,500 --> 00:01:04,000\n<i>[music]</i>\nTOM: Hey, that's my truck!\n\n2\n00:01:05,000 --> 00:01:06,000\n♪ ♪\n")
    assert cues == [{"s": 62.5, "e": 64.0, "t": "Hey, that's my truck!"}]


def _tiles(on=(), step=8.0, n=60):
    return {45.0 + i * step: {"c": ({"shadow": 0.4} if 45.0 + i * step in on else {}), "a": i % 4, "j": False} for i in range(n)}


def test_sonic_plan_opens_on_the_line_and_never_overlaps(home):
    from sheeshify.campaigns import sonic
    spec = specs.CAMPAIGNS["sonic"]["formats"]["shadow"]
    tiles = _tiles(on={45.0 + i * 8 for i in range(5, 15)})
    cues = [{"s": 120.0, "e": 122.5, "t": "I am the ultimate lifeform"}, {"s": 135.0, "e": 136.0, "t": "Okay"}]
    found = sonic.hooks(spec, tiles, cues, [])
    assert [h["cue"]["t"] for h in found] == ["I am the ultimate lifeform"]
    plan = sonic.build_plan(spec, found[0], tiles, cues, 15, 5000, [])
    assert plan[0]["role"] == "hook" and plan[0]["start"] < 120.0 < plan[0]["start"] + plan[0]["dur"]
    assert 12 <= sum(s["dur"] for s in plan) <= 17 and len(plan) >= 4
    spans = sorted((s["start"], s["start"] + s["dur"]) for s in plan)
    assert all(a[1] <= b[0] + 0.01 for a, b in zip(spans, spans[1:]))
    assert sonic.hooks(spec, tiles, cues, [120.0]) == []          # a line already used is not offered again


def test_sonic_pillars_are_limited_to_the_films_they_appear_in(home):
    from sheeshify.campaigns import sonic
    from sheeshify.media import CancelToken
    p = {"id": "x", "film": 1, "source": {"path": "nowhere.mkv", "duration": 100}, "title": "Sonic"}
    with pytest.raises(ValueError, match="None of the chosen pillars"):
        sonic.run(p, "sonic", ["shadow", "amy"], 1, 15, "film", CancelToken(), lambda m: None, lambda f, m: None)


def test_local_movie_is_never_offered_for_deletion(home):
    p = project(local=True, source={"path": str(home / "movie.mkv"), "duration": 10})
    item = next(i for i in storage.report(p)["items"] if i["key"] == "source")
    assert item["delete_note"] is None
    with pytest.raises(PermissionError):
        storage.delete(p, "source")


# ---------------------------------------------------------------- titles, streamer name, hand-cut clips

def test_titles_lose_hashtags_and_descriptions_use_the_streamers_name(home):
    from sheeshify import publish
    from sheeshify.pipeline import highlights
    assert highlights.strip_tags("He REALLY did that #gta6 #gtavi") == "He REALLY did that"
    assert highlights.name_streamer("The streamer loses it and the streamer's chat laughs", "TheBurntPeanut") == \
        "TheBurntPeanut loses it and TheBurntPeanut's chat laughs"
    assert highlights.name_streamer("The streamer wins", None) == "The streamer wins"          # no name known: unchanged
    assert publish.final_title("Crazy chase #gta6", {"title_suffix": "#shorts"}) == "Crazy chase #shorts"   # your own ending stays
    assert publish.final_description("The streamer wins", None, "Speed") == "Speed wins"


def test_manual_details_fall_back_without_an_ai(home):
    from sheeshify.pipeline import highlights
    from sheeshify.schemas import Setup
    meta = highlights.manual_meta(None, [(10.0, "bro that was insane no way")], {"title": "Stream", "uploader": "Speed"},
                                  Setup(), 10.0, 40.0)
    assert meta["title"] and "#" not in meta["title"] and meta["hashtags"]


def test_gemini_normalizes_model_ids_and_reports_array_errors(monkeypatch):
    import httpx
    from sheeshify import llm

    cfg = {"kind": "openai", "name": "gemini", "model": "models/gemini-3.5-flash-lite",
           "base_url": "https://example.invalid", "api_key": "test", "temperature": 0.4}
    monkeypatch.setattr(llm.httpx, "get", lambda *args, **kw: httpx.Response(200, json={"data": [
        {"id": "models/gemini-3.5-flash-lite"}, {"id": "gemini-3.5-flash-lite"}, {"id": "models/gemini-embedding"},
    ]}))
    assert llm.list_models(cfg) == ["gemini-3.5-flash-lite"]

    def post(url, *, json, **kwargs):
        assert json["model"] == "gemini-3.5-flash-lite"
        return httpx.Response(404, json=[{"error": {"message": "Model unavailable"}}])

    monkeypatch.setattr(llm.httpx, "post", post)
    with pytest.raises(llm.LLMError, match="404: Model unavailable"):
        llm.test(cfg)


def test_rewrite_clip_details_only_sends_current_clip_words(home, monkeypatch):
    import json

    from fastapi.testclient import TestClient
    from sheeshify import llm, server

    clip = {"id": "c1", "start": 9, "end": 15, "title": "Saved title"}
    project(duration=60, clips=[clip])
    transcript = {"segments": [{"start": 8, "end": 15, "words": [
        {"w": "before", "start": 8, "end": 10},
        {"w": "inside", "start": 11, "end": 12},
        {"w": "after", "start": 13, "end": 15},
    ]}]}
    (store.project_dir("p1") / "transcript.json").write_text(json.dumps(transcript), encoding="utf-8")
    calls = []
    monkeypatch.setattr(llm, "resolve", lambda provider, model: {"name": provider, "model": model})

    def complete(cfg, system, user, **kwargs):
        calls.append((cfg, json.loads(user)))
        return {"title": "Draft", "hook": "A new hook", "description": "A description", "hashtags": ["gaming"]}

    monkeypatch.setattr(llm, "complete_json", complete)
    client = TestClient(server.app, base_url="http://127.0.0.1:7420")
    url = "/api/projects/p1/clips/c1/rewrite-details"
    body = {"start": 10, "end": 13, "provider": "ollama", "model": "chosen-model"}
    assert client.post(url, json=body).json() == {"title": "Draft", "hook": "A new hook", "description": "A description", "hashtags": ["#gaming"]}
    assert calls == [({"name": "ollama", "model": "chosen-model"}, {"transcript": "inside"})]
    corrections = [{"w": "corrected", "start": 11, "end": 12}, {"w": "outside", "start": 14, "end": 15}]
    store.update("p1", lambda p: p.update(setup={"ai": {"context": "RobRun gameplay stream"}}))
    assert client.post(url, json={**body, "words": corrections}).status_code == 200
    assert calls[-1][1] == {"transcript": "corrected", "game_context": "RobRun gameplay stream"}
    assert client.post(url, json={**body, "start": 20, "end": 23}).status_code == 422
    assert len(calls) == 2
    assert store.load("p1")["clips"][0] == clip


def test_manual_clip_is_added_and_queued(home, monkeypatch):
    from fastapi.testclient import TestClient
    from sheeshify import api_extra, server
    project(duration=600, source={"path": "x.mp4", "duration": 600}, clips=[])
    queued = []
    monkeypatch.setattr(api_extra, "get_engine", lambda: type("E", (), {"is_busy": lambda s, p: False,
                                                                       "submit": lambda s, pid, action, **kw: queued.append((action, kw))})())
    client = TestClient(server.app, base_url="http://127.0.0.1:7420")
    assert client.post("/api/projects/p1/manual-clips", json={"start": 10, "end": 11}).status_code == 400    # under 3 s
    assert client.post("/api/projects/p1/manual-clips", json={"start": 590, "end": 650}).status_code == 400  # past the end
    r = client.post("/api/projects/p1/manual-clips", json={"start": 100, "end": 130})
    assert r.status_code == 200
    clip = store.load("p1")["clips"][0]
    assert clip["manual"] and clip["generating"] and (clip["start"], clip["end"]) == (100, 130) and clip["rank"] == 1
    assert queued and queued[0][0] == "manual" and queued[0][1]["clip_id"] == clip["id"]
    client.post("/api/projects/p1/manual-clips", json={"start": 200, "end": 230})
    assert [c["rank"] for c in store.load("p1")["clips"]] == [1, 2]
