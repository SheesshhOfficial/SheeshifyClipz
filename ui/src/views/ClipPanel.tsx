import { useCallback, useEffect, useRef, useState } from "react";
import { Copy, ExternalLink, Loader2, Music2, Pause, Play, Sparkles, Trash2, X } from "lucide-react";
import { api, Campaign, CampaignClip, fmt, PreviewTrack, Project, src } from "../api";
import { Field, Seg, Slider, useToast } from "../components/ui";

const mmss = (v: number) => `${Math.floor(v / 60)}:${(v % 60).toFixed(2).padStart(5, "0")}`;

/** Edit one campaign clip. Song, song start and text change instantly in the preview; the file is written on "Render". */
export default function ClipPanel({ campaign, project, clip, busy, onClose, refresh }: {
  campaign: Campaign; project: Project; clip: CampaignClip; busy: boolean; onClose: () => void; refresh: () => void;
}) {
  const toast = useToast();
  const hasSong = clip.audio === "song";
  const length = clip.end - clip.start;
  const [view, setView] = useState<"live" | "file">("live");
  const [info, setInfo] = useState<{ version: string; tracks: PreviewTrack[] } | null>(null);
  const [failed, setFailed] = useState("");
  const [text, setText] = useState(clip.text);
  const [track, setTrack] = useState(clip.track.name);
  const [start, setStart] = useState(clip.song_start ?? 0);
  const [hint, setHint] = useState("");
  const [ideas, setIdeas] = useState(clip.suggestions ?? []);
  const [thinking, setThinking] = useState(false);

  useEffect(() => {
    api.preparePreview(project.id, campaign.id, clip.id).then(setInfo).catch((e) => setFailed(e.message));
  }, [project.id, campaign.id, clip.id]);

  const now = info?.tracks.find((t) => t.name === track);
  const max = now ? Math.max(0, Math.floor((now.seconds - length) * 4) / 4) : 0;
  const newTrack = track !== clip.track.name;
  const startChanged = hasSong && Math.abs(start - (clip.song_start ?? 0)) > 0.01;
  const changed = !!text.trim() && (text !== clip.text || newTrack || startChanged);
  const silentName = clip.silent?.split(/[\\/]/).pop();

  const pickTrack = (name: string) => {
    const t = info?.tracks.find((x) => x.name === name);
    setTrack(name);
    if (name === clip.track.name && clip.song_start != null) setStart(clip.song_start);
    else if (t) setStart(t.default_start ?? t.auto_start);
  };

  const saveDefault = async (value: number | null) => {
    try {
      await api.setSongDefault(campaign.id, track, value);
      setInfo((i) => i && { ...i, tracks: i.tracks.map((t) => (t.name === track ? { ...t, default_start: value } : t)) });
      toast(value == null ? `${track}: back to automatic` : `New ${track} clips will start the song at ${mmss(value)}`, "ok");
    } catch (e) { toast((e as Error).message, "bad"); }
  };

  const render = async () => {
    try {
      await api.editCampaignClip(project.id, campaign.id, clip.id, {
        ...(text !== clip.text ? { text } : {}), ...(newTrack ? { track } : {}), ...(newTrack || startChanged ? (hasSong ? { song_start: start } : {}) : {}),
      });
      toast("Rendering the final file", "ok"); refresh();
    } catch (e) { toast((e as Error).message, "bad"); }
  };

  const suggest = async () => {
    setThinking(true);
    try { setIdeas((await api.suggestText(project.id, campaign.id, clip.id, hint)).suggestions); refresh(); }
    catch (e) { toast((e as Error).message, "bad"); } finally { setThinking(false); }
  };

  const copy = useCallback(async () => {
    try { await navigator.clipboard.writeText(clip.caption); toast("Caption copied", "ok"); }
    catch { toast("Couldn't copy. It is also in POST_KIT.md.", "bad"); }
  }, [clip.caption, toast]);

  return (
    <div className="editor">
      <div className="col stick" style={{ gap: 10 }}>
        <Seg value={view} onChange={setView} options={[{ value: "live", label: "Live preview" }, { value: "file", label: "Saved file" }]} />
        {view === "file" ? (
          <div className="phone"><video key={clip.rendered_at} src={src.campaignClip(project.id, campaign.id, clip.id, clip.rendered_at)} controls /></div>
        ) : info ? (
          <Live video={src.previewVideo(project.id, campaign.id, clip.id, info.version)}
                song={hasSong ? src.song(campaign.id, track) : null} start={start} length={length}
                overlay={text.trim() ? src.previewText(project.id, campaign.id, clip.id, text.trim()) : null} />
        ) : (
          <div className="phone" style={{ aspectRatio: "9/16", display: "grid", placeItems: "center", padding: 20, textAlign: "center" }}>
            {failed ? <span style={{ color: "var(--bad)" }}>{failed}</span>
                    : <span className="muted"><Loader2 size={18} className="spin" /><br />Preparing the live preview (once per clip)</span>}
          </div>
        )}
      </div>

      <div className="card col">
        <div className="row sp"><b>{campaign.formats[clip.format]?.label} · {clip.segments ? `${clip.segments.length} cuts, ${Math.round(clip.end - clip.start)}s` : `from ${fmt.time(clip.start)}`}</b>
          <button className="btn ghost sm icon" onClick={onClose}><X size={14} /></button></div>
        <div className="chip warn" style={{ whiteSpace: "normal" }}>Watch it once before posting: an AI chose it, you are the final check against the brief.</div>
        {clip.hook_line && <div className="small">Opens on the line: <i>“{clip.hook_line}”</i></div>}
        <div className="small muted">What the AI saw: {clip.why}</div>

        <Field label="On-screen text">
          <input className="input" value={text} maxLength={80} onChange={(e) => setText(e.target.value)} />
        </Field>
        <Field label="Text suggestions">
          <div className="row">
            <input className="input" placeholder="What should they be about? (optional)" value={hint} maxLength={200}
                   onChange={(e) => setHint(e.target.value)} onKeyDown={(e) => e.key === "Enter" && !thinking && suggest()} />
            <button className="btn sm" style={{ flex: "none" }} disabled={thinking} onClick={suggest}>
              {thinking ? <Loader2 size={14} className="spin" /> : <Sparkles size={14} />} {ideas.length ? "10 new ones" : "Suggest 10"}
            </button>
          </div>
          {ideas.length > 0 && (
            <div style={{ display: "grid", gridTemplateColumns: "repeat(auto-fill, minmax(230px, 1fr))", gap: 5 }}>
              {ideas.map((idea) => (
                <button key={idea.text} className={"choice" + (idea.text === text ? " on" : "")} style={{ textAlign: "left", padding: "7px 11px" }}
                        onClick={() => setText(idea.text)}>
                  <div className="row sp"><span className="small">{idea.text}</span>
                    {idea.source === "brief" && <span className="faint small" style={{ flex: "none" }}>from brief</span>}</div>
                </button>
              ))}
            </div>
          )}
        </Field>

        {campaign.tracks.length > 1 && (
          <Field label="Song">
            <Seg value={track} onChange={pickTrack} options={campaign.tracks.map((t) => ({ value: t.name, label: t.name }))} />
          </Field>
        )}
        {hasSong && now && max > 0 && (
          <Field label="Song starts at">
            <Slider value={start} min={0} max={max} step={0.25} onChange={setStart} fmt={mmss} />
            <div className="row wrap">
              <button className="btn sm" disabled={now.default_start === start} onClick={() => saveDefault(start)}>Save as default for {track}</button>
              {now.default_start != null && (
                <>
                  <span className="small muted">Default: {mmss(now.default_start)}</span>
                  {now.default_start !== start && <button className="btn ghost sm" onClick={() => setStart(now.default_start!)}>Use it</button>}
                  <button className="btn ghost sm" onClick={() => saveDefault(null)}>Clear</button>
                </>
              )}
            </div>
          </Field>
        )}

        <div className="row wrap">
          <button className="btn primary sm" disabled={busy || !changed} onClick={render}>Render final file</button>
          <span className="small muted">{busy ? "Rendering…" : changed ? "Your changes are only in the preview so far." : "The saved file matches."}</span>
        </div>

        <Field label="When you post">
          {campaign.tracks.length === 0 ? <div className="small">{campaign.post_note}</div> : (
            <div className="small">
              {silentName ? <>Upload <span className="mono">{silentName}</span> and attach </> : <>Attach </>}
              <a className="chip accent" href={clip.track.url} target="_blank" rel="noreferrer"><Music2 size={12} /> {clip.track.name} <ExternalLink size={10} /></a>
              {" "}in {campaign.platform.split(" ")[0]}. A song baked into the file does not count for payment.
            </div>
          )}
        </Field>
        <Field label="Caption">
          <div className="logbox" style={{ whiteSpace: "pre-wrap", fontFamily: "inherit", color: "var(--text)" }}>{clip.caption}</div>
        </Field>
        <div className="row sp">
          <button className="btn sm" onClick={copy}><Copy size={14} /> Copy caption</button>
          <button className="btn sm danger" disabled={busy} onClick={async () => {
            if (!confirm("Delete this clip and its file?")) return;
            try { await api.deleteCampaignClip(project.id, campaign.id, clip.id); onClose(); refresh(); }
            catch (e) { toast((e as Error).message, "bad"); }
          }}><Trash2 size={14} /> Delete</button>
        </div>
      </div>
    </div>
  );
}

/** The clean clip with the song and the text layered on top, kept in step. */
function Live({ video, song, start, length, overlay }: {
  video: string; song: string | null; start: number; length: number; overlay: string | null;
}) {
  const v = useRef<HTMLVideoElement>(null);
  const a = useRef<HTMLAudioElement>(null);
  const [playing, setPlaying] = useState(false);
  const [at, setAt] = useState(0);
  const [shown, setShown] = useState<string | null>(null);
  const startRef = useRef(start);
  startRef.current = start;
  const first = useRef(true);

  const align = () => { if (a.current && v.current) a.current.currentTime = startRef.current + v.current.currentTime; };
  const play = () => { align(); v.current?.play().catch(() => {}); a.current?.play().catch(() => {}); };
  const pause = () => { v.current?.pause(); a.current?.pause(); };

  // moving the slider or changing the song: play the opening again so you hear it right away
  useEffect(() => {
    if (first.current) { first.current = false; return; }
    const timer = setTimeout(() => { if (v.current) v.current.currentTime = 0; play(); }, 90);
    return () => clearTimeout(timer);
  }, [start, song]);

  // fetch the new text picture shortly after typing stops, and swap it in only once it has loaded
  useEffect(() => {
    if (!overlay) { setShown(null); return; }
    let live = true;
    const timer = setTimeout(() => {
      const img = new Image();
      img.onload = () => live && setShown(overlay);
      img.src = overlay;
    }, 120);
    return () => { live = false; clearTimeout(timer); };
  }, [overlay]);

  return (
    <div className="col" style={{ gap: 8 }}>
      <div className="phone" style={{ position: "relative", cursor: "pointer" }} onClick={() => (playing ? pause() : play())}>
        <video ref={v} src={video} muted={song !== null} loop playsInline preload="auto" style={{ display: "block", width: "100%" }}
               onPlay={() => setPlaying(true)} onPause={() => setPlaying(false)}
               onTimeUpdate={() => {
                 const t = v.current!.currentTime;
                 setAt(t);
                 if (a.current && !a.current.seeking && Math.abs(a.current.currentTime - startRef.current - t) > 0.3) align();
               }} />
        {shown && <img src={shown} alt="" style={{ position: "absolute", inset: 0, width: "100%", height: "100%", pointerEvents: "none", background: "transparent" }} />}
        {!playing && (
          <div style={{ position: "absolute", inset: 0, display: "grid", placeItems: "center", pointerEvents: "none" }}>
            <div style={{ background: "rgba(0,0,0,.55)", borderRadius: 40, padding: 16, display: "flex" }}><Play size={26} /></div>
          </div>
        )}
      </div>
      {song && <audio ref={a} src={song} preload="auto" onLoadedMetadata={align} />}
      <div className="row">
        <button className="btn sm icon" onClick={() => (playing ? pause() : play())}>{playing ? <Pause size={14} /> : <Play size={14} />}</button>
        <input type="range" style={{ flex: 1 }} min={0} max={length} step={0.05} value={Math.min(at, length)}
               onChange={(e) => { const t = parseFloat(e.target.value); if (v.current) { v.current.currentTime = t; setAt(t); align(); } }} />
        <span className="mono muted small">{at.toFixed(1)}s</span>
      </div>
    </div>
  );
}
