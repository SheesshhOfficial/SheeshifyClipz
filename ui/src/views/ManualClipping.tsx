import { useEffect, useRef, useState } from "react";
import { Check, Flag, Loader2, Pause, Play, Scissors } from "lucide-react";
import { api, Clip, fmt, Project, src } from "../api";
import { TimeBox } from "../components/TimeBox";
import { useToast } from "../components/ui";

const MIN = 3;

/** Watch the source, mark where a clip starts and ends, press Make clip. It is transcribed, described by the AI and
 * rendered with this video's Setup while you pick the next one. */
export default function ManualClipping({ project, onProject, openClips }: { project: Project; onProject: () => void; openClips: () => void }) {
  const toast = useToast();
  const vid = useRef<HTMLVideoElement>(null);
  const duration = project.source?.duration ?? project.duration ?? 0;
  const [start, setStart] = useState(0);
  const [end, setEnd] = useState(Math.min(30, duration || 30));
  const [playing, setPlaying] = useState(false);
  const [busy, setBusy] = useState(false);
  const mine = project.clips.filter((c) => c.manual).sort((a, b) => b.rank - a.rank);
  const working = mine.some((c) => c.generating || c.status === "pending" || c.status === "rendering");

  // follow the clips as they get their words, details and file
  useEffect(() => {
    if (!working) return;
    const t = setInterval(onProject, 3000);
    return () => clearInterval(t);
  }, [working, onProject]);

  const now = () => vid.current?.currentTime ?? 0;
  const clamp = (t: number) => Math.max(0, Math.min(duration || t, +t.toFixed(2)));
  const markStart = (t = now()) => { const s = clamp(t); setStart(s); if (end - s < MIN) setEnd(clamp(s + 30)); };
  const markEnd = (t = now()) => setEnd(clamp(t));
  const valid = end - start >= MIN && end - start <= 300;

  // I and O mark the start and end while you watch (not while typing in a box)
  useEffect(() => {
    const key = (e: KeyboardEvent) => {
      if ((e.target as HTMLElement)?.tagName === "INPUT" || e.ctrlKey || e.metaKey || e.altKey) return;
      if (e.key === "i" || e.key === "I") markStart();
      if (e.key === "o" || e.key === "O") markEnd();
    };
    window.addEventListener("keydown", key);
    return () => window.removeEventListener("keydown", key);
  });

  // stop at the end when previewing the selected range
  useEffect(() => {
    const v = vid.current;
    if (!v) return;
    const on = () => { if (playing && v.currentTime >= end) { v.pause(); setPlaying(false); } };
    v.addEventListener("timeupdate", on);
    return () => v.removeEventListener("timeupdate", on);
  }, [end, playing]);

  const preview = () => {
    const v = vid.current;
    if (!v) return;
    if (!v.paused) { v.pause(); setPlaying(false); return; }
    v.currentTime = start;
    v.play().catch(() => {});
    setPlaying(true);
  };

  const make = async () => {
    setBusy(true);
    try {
      await api.manualClip(project.id, start, end);
      toast("Clip added. It is being transcribed, described and rendered; pick the next one meanwhile.", "ok");
      const next = clamp(end);
      setStart(next);
      setEnd(clamp(next + 30));
      if (vid.current) vid.current.currentTime = next;
      onProject();
    } catch (e) { toast((e as Error).message, "bad"); } finally { setBusy(false); }
  };

  const step = (which: "s" | "e", d: number) => {
    if (which === "s") { const s = clamp(start + d); setStart(s); if (vid.current) vid.current.currentTime = s; }
    else { const e = clamp(end + d); setEnd(e); if (vid.current) vid.current.currentTime = Math.max(0, e - 1.5); }
  };

  if (!project.source) {
    return <div className="card"><p className="muted">The video isn't downloaded yet. Manual clipping opens once it is.</p></div>;
  }

  const state = (c: Clip) => c.generating ? { label: "Writing details", cls: "info" } : c.status === "rendering" ? { label: "Rendering", cls: "info" }
    : c.status === "pending" ? { label: "Waiting", cls: "info" } : c.status === "error" ? { label: "Failed", cls: "bad" } : { label: "Ready", cls: "ok" };

  return (
    <div className="col" style={{ gap: 18 }}>
      <div className="card col" style={{ gap: 14 }}>
        <div className="row sp wrap">
          <h3 style={{ margin: 0 }}>Pick a part of the video</h3>
          <span className="small muted">Uses this video's Setup (layout, captions, hook text, AI context). Keys: <b>I</b> = start here, <b>O</b> = end here.</span>
        </div>
        <video ref={vid} src={src.source(project.id)} controls preload="metadata"
               style={{ width: "100%", borderRadius: 10, background: "#000", aspectRatio: "16/9" }}
               onPause={() => setPlaying(false)} />
        <div className="grid2">
          <div className="field">
            <label>Start</label>
            <div className="row wrap">
              <TimeBox value={start} onCommit={(t) => { const s = clamp(t); setStart(s); if (vid.current) vid.current.currentTime = s; }} />
              <button className="btn sm" onClick={() => markStart()}><Flag size={13} /> Start here</button>
              <button className="btn sm" onClick={() => step("s", -0.25)}>−0.25</button>
              <button className="btn sm" onClick={() => step("s", 0.25)}>+0.25</button>
            </div>
          </div>
          <div className="field">
            <label>End</label>
            <div className="row wrap">
              <TimeBox value={end} onCommit={(t) => { const e = clamp(t); setEnd(e); if (vid.current) vid.current.currentTime = Math.max(0, e - 1.5); }} />
              <button className="btn sm" onClick={() => markEnd()}><Flag size={13} /> End here</button>
              <button className="btn sm" onClick={() => step("e", -0.25)}>−0.25</button>
              <button className="btn sm" onClick={() => step("e", 0.25)}>+0.25</button>
            </div>
          </div>
        </div>
        <div className="row wrap">
          <button className="btn sm" onClick={preview}>{playing ? <Pause size={14} /> : <Play size={14} />} Preview range</button>
          <span className="small muted">Length {(end - start).toFixed(1)}s{!valid ? ` · a clip is ${MIN}s to 5 min` : ""}</span>
          <div style={{ flex: 1 }} />
          <button className="btn primary" disabled={busy || !valid} onClick={make}>
            {busy ? <Loader2 size={16} className="spin" /> : <Scissors size={16} />} Make clip
          </button>
        </div>
      </div>

      <div className="card col" style={{ gap: 10 }}>
        <div className="row sp">
          <h3 style={{ margin: 0 }}>Your clips ({mine.length})</h3>
          {mine.length > 0 && <button className="btn sm" onClick={openClips}>Open in Clips</button>}
        </div>
        {!mine.length && <span className="muted small">Nothing yet. Mark a start and an end, then press Make clip. Each clip gets its words from the transcript, a title, description and hashtags from the AI, and is rendered right away.</span>}
        {mine.map((c) => {
          const st = state(c);
          return (
            <div key={c.id} className="row" style={{ gap: 12, alignItems: "center" }}>
              <div style={{ width: 54, height: 96, borderRadius: 8, background: c.thumb ? `#000 url(${src.thumb(project.id, c.id, Math.round(c.rendered_at ?? 0))}) center/cover` : "#000", flex: "none" }} />
              <div style={{ minWidth: 0, flex: 1 }}>
                <div style={{ fontWeight: 600, overflow: "hidden", textOverflow: "ellipsis", whiteSpace: "nowrap" }}>{c.title}</div>
                <div className="small muted">M{c.rank} · {fmt.time(c.start)} to {fmt.time(c.end)} · {(c.end - c.start).toFixed(0)}s</div>
                {c.status === "error" && <div className="small" style={{ color: "var(--bad)" }}>{c.error}</div>}
              </div>
              <span className={"chip " + st.cls}>{st.label === "Ready" ? <Check size={12} /> : st.cls === "info" ? <Loader2 size={12} className="spin" /> : null} {st.label}</span>
            </div>
          );
        })}
      </div>
    </div>
  );
}
