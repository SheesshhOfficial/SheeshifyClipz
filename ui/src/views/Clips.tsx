import { useEffect, useRef, useState } from "react";
import { FolderOpen, Loader2, Minus, Plus, RefreshCw, Scissors, Trash2, Play, Pause, Film, AlertTriangle } from "lucide-react";
import { api, Clip, fmt, LayoutCfg, Meta, Project, src } from "../api";
import { Field, Slider, Toggle, useToast } from "../components/ui";
import { TimeBox } from "../components/TimeBox";
import ClipRewrite from "./ClipRewrite";

export default function Clips({ project, meta, onProject }: { project: Project; meta: Meta | null; onProject: () => void }) {
  const toast = useToast();
  const clips = [...project.clips].sort((a, b) => Number(!!a.manual) - Number(!!b.manual) || a.rank - b.rank);
  const [sel, setSel] = useState<string | null>(clips[0]?.id ?? null);
  const clip = clips.find((c) => c.id === sel) ?? clips[0];

  useEffect(() => { if (!sel && clips[0]) setSel(clips[0].id); }, [clips.length]);

  if (!clips.length) {
    return (
      <div className="card empty">
        <Film size={34} color="var(--accent)" />
        <h2>No clips yet</h2>
        <p>{project.status === "awaiting_setup" ? "Confirm your setup and the clips will appear here." : "Clips show up here as soon as they are picked."}</p>
      </div>
    );
  }

  const rendering = clips.filter((c) => c.status === "rendering").length;
  const ver = (c: Clip) => Math.round(c.rendered_at ?? 0);

  return (
    <div className="col" style={{ gap: 22 }}>
      <div className="row sp wrap">
        <div className="muted">{clips.filter((c) => c.status === "done").length} of {clips.length} rendered{rendering ? " · rendering…" : ""}</div>
        <div className="row">
          <button className="btn sm" onClick={() => api.openFolder(project.id)}><FolderOpen size={14} /> Open export folder</button>
          <button className="btn sm" title="The current versions move to History" onClick={async () => { await api.render(project.id, undefined, true); toast("Re-rendering all clips", "ok"); onProject(); }}><RefreshCw size={14} /> Re-render all</button>
        </div>
      </div>

      <div className="clip-list">
        {clips.map((c) => (
          <div key={c.id} className={"clipcard" + (clip?.id === c.id ? " sel" : "")} onClick={() => setSel(c.id)}>
            <div className="th" style={{ backgroundImage: c.thumb ? `url(${src.thumb(project.id, c.id, ver(c))})` : undefined, backgroundSize: "cover" }}>
              <span className="rank">{c.manual ? `M${c.rank}` : `#${c.rank}`}</span>
              <span className="score">{c.score}</span>
              {c.status === "rendering" && <Loader2 className="spin" />}
              {c.status === "pending" && !c.thumb && <span className="small">Queued</span>}
              {c.status === "error" && <AlertTriangle color="var(--bad)" />}
            </div>
            <div className="cb">
              <div className="ct">{c.title}</div>
              <div className="small muted" style={{ marginTop: 4 }}>{fmt.time(c.start)} · {fmt.dur(c.end - c.start)}</div>
            </div>
          </div>
        ))}
      </div>

      {clip && <ClipEditor key={clip.id} project={project} clip={clip} meta={meta} onProject={onProject} />}
    </div>
  );
}

function ClipEditor({ project, clip, meta, onProject }: { project: Project; clip: Clip; meta: Meta | null; onProject: () => void }) {
  const toast = useToast();
  const [title, setTitle] = useState(clip.title);
  const [hook, setHook] = useState(clip.hook);
  const [desc, setDesc] = useState(clip.description);
  const [tags, setTags] = useState(clip.hashtags.join(" "));
  const [start, setStart] = useState(clip.start);
  const [end, setEnd] = useState(clip.end);
  const [words, setWords] = useState<{ w: string; start: number; end: number }[] | null>(null);
  const [wordsDirty, setWordsDirty] = useState(false);
  const [custom, setCustom] = useState<LayoutCfg | null>(clip.layout);
  const [saving, setSaving] = useState(false);
  const vid = useRef<HTMLVideoElement>(null);
  const [playingSrc, setPlayingSrc] = useState(false);

  useEffect(() => { api.clipWords(project.id, clip.id).then(setWords).catch(() => {}); }, [project.id, clip.id]);

  const dirty = title !== clip.title || hook !== clip.hook || desc !== clip.description || tags !== clip.hashtags.join(" ")
    || start !== clip.start || end !== clip.end || wordsDirty || JSON.stringify(custom) !== JSON.stringify(clip.layout);
  const timingDirty = start !== clip.start || end !== clip.end;

  const save = async (renderNow: boolean) => {
    setSaving(true);
    try {
      const patch: Record<string, unknown> = {
        title, hook, description: desc, start, end,
        hashtags: tags.split(/[\s,]+/).filter(Boolean).map((t) => (t.startsWith("#") ? t : "#" + t)),
        layout: custom,
      };
      if (wordsDirty) patch.words = words;
      else if (timingDirty) patch.words = null;
      await api.patchClip(project.id, clip.id, patch);
      if (renderNow) { await api.render(project.id, [clip.id]); toast("Re-rendering this clip…", "ok"); }
      onProject();
    } catch (e) { toast((e as Error).message, "bad"); } finally { setSaving(false); }
  };

  const playSource = () => {
    const v = vid.current;
    if (!v) return;
    if (!v.paused) { v.pause(); setPlayingSrc(false); return; }
    v.currentTime = start;
    v.play();
    setPlayingSrc(true);
  };
  useEffect(() => {
    const v = vid.current;
    if (!v) return;
    const on = () => { if (v.currentTime >= end) { v.pause(); setPlayingSrc(false); } };
    v.addEventListener("timeupdate", on);
    return () => v.removeEventListener("timeupdate", on);
  }, [end]);

  const setTime = (which: "s" | "e", t: number) => {
    if (which === "s") setStart(Math.max(0, Math.min(end - 3, +t.toFixed(2))));
    else setEnd(Math.min(project.duration, Math.max(start + 3, +t.toFixed(2))));
  };
  const nudge = (which: "s" | "e", d: number) => setTime(which, (which === "s" ? start : end) + d);

  const base = project.setup.layout;
  const L = (p: Partial<LayoutCfg>) => setCustom({ ...(custom ?? base), ...p });
  const v = Math.round(clip.rendered_at ?? 0);

  return (
    <div className="editor">
      <div className="col">
        <div className="phone">
          {clip.status === "done" && clip.file && !timingDirty ? (
            <video src={src.clip(project.id, clip.id, v)} controls poster={clip.thumb ? src.thumb(project.id, clip.id, v) : undefined} />
          ) : (
            <div style={{ height: "100%", display: "grid", placeItems: "center", textAlign: "center", padding: 20, color: "var(--muted)" }}>
              {clip.status === "rendering" ? <div><Loader2 className="spin" size={28} /><p>Rendering…</p></div>
                : clip.status === "error" ? <div><AlertTriangle color="var(--bad)" /><p>{clip.error}</p></div>
                : <div><Film size={28} /><p>{timingDirty ? "Timing changed — re-render to preview" : "Waiting to render"}</p></div>}
            </div>
          )}
        </div>
        <div className="row">
          <span className={"chip " + (clip.status === "done" ? "ok" : clip.status === "error" ? "bad" : "info")}>{clip.status}</span>
          <span className="chip accent">Score {clip.score}</span>
          {clip.llm_score != null && <span className="chip">AI {Math.round(clip.llm_score)}</span>}
        </div>
      </div>

      <div className="col">
        <div className="card">
          <h3>Details</h3>
          <div className="col">
            <Field label="Title"><input className="input" value={title} maxLength={100} onChange={(e) => setTitle(e.target.value)} /></Field>
            <div className="grid2">
              <Field label="On-screen hook (first seconds)"><input className="input" value={hook} maxLength={60} onChange={(e) => setHook(e.target.value)} /></Field>
              <Field label="Hashtags"><input className="input" value={tags} onChange={(e) => setTags(e.target.value)} /></Field>
            </div>
            <Field label="Description"><textarea className="textarea" value={desc} onChange={(e) => setDesc(e.target.value)} /></Field>
            {clip.reason && <div className="small muted"><b>Why this moment:</b> {clip.reason}</div>}
            <div className="divider" style={{ margin: "2px 0" }} />
            <ClipRewrite projectId={project.id} clipId={clip.id} meta={meta} start={start} end={end} words={wordsDirty ? words : null}
              onApply={(details) => { setTitle(details.title); setHook(details.hook); setDesc(details.description); setTags(details.hashtags.join(" ")); }} />
            <div className="divider" style={{ margin: "2px 0" }} />
            <div className="row sp">
              <span className="lbl">Publishes as (saved text{project.setup.custom?.title_suffix || project.setup.custom?.description_suffix ? " + your custom details" : ""})</span>
              <button className="btn sm" onClick={async () => {
                try {
                  await navigator.clipboard.writeText(`${clip.published_title ?? clip.title}\n\n${clip.published_description ?? clip.description}\n\n${clip.hashtags.join(" ")}`);
                  toast("Title, description and tags copied", "ok");
                } catch { toast("Couldn't copy. Use PUBLISH_KIT.md in the export folder.", "bad"); }
              }}>Copy for upload</button>
            </div>
            <div style={{ fontWeight: 600 }}>{clip.published_title ?? clip.title}</div>
            <div className="small muted" style={{ whiteSpace: "pre-wrap" }}>{clip.published_description ?? clip.description}</div>
          </div>
        </div>

        <div className="card">
          <h3>Trim</h3>
          <div className="grid2">
            <div className="field">
              <label>Start</label>
              <div className="row">
                <TimeBox value={start} onCommit={(t) => setTime("s", t)} />
                <button className="btn sm icon" onClick={() => nudge("s", -1)}><Minus size={13} /></button>
                <button className="btn sm" onClick={() => nudge("s", -0.25)}>−0.25</button>
                <button className="btn sm" onClick={() => nudge("s", 0.25)}>+0.25</button>
                <button className="btn sm icon" onClick={() => nudge("s", 1)}><Plus size={13} /></button>
              </div>
            </div>
            <div className="field">
              <label>End</label>
              <div className="row">
                <TimeBox value={end} onCommit={(t) => setTime("e", t)} />
                <button className="btn sm icon" onClick={() => nudge("e", -1)}><Minus size={13} /></button>
                <button className="btn sm" onClick={() => nudge("e", -0.25)}>−0.25</button>
                <button className="btn sm" onClick={() => nudge("e", 0.25)}>+0.25</button>
                <button className="btn sm icon" onClick={() => nudge("e", 1)}><Plus size={13} /></button>
              </div>
            </div>
          </div>
          <div className="row" style={{ marginTop: 12 }}>
            <button className="btn sm" onClick={playSource}>{playingSrc ? <Pause size={14} /> : <Play size={14} />} Preview range in source</button>
            <span className="small muted">Length {(end - start).toFixed(1)}s</span>
          </div>
          <video ref={vid} src={src.source(project.id)} preload="metadata" muted={false} controls
                 style={{ width: "100%", marginTop: 12, borderRadius: 10, background: "#000", aspectRatio: "16/9" }}
                 onLoadedMetadata={() => { if (vid.current) vid.current.currentTime = start; }} />
        </div>

        <div className="card">
          <div className="row sp"><h3 style={{ margin: 0 }}>Captions</h3>
            <span className="small faint">Fix any word, then re-render. Timing stays word-accurate.</span></div>
          <div className="words" style={{ marginTop: 10 }}>
            {words?.map((w, i) => (
              <span className="word" key={i}>
                <input value={w.w} onChange={(e) => { const n = [...words]; n[i] = { ...w, w: e.target.value }; setWords(n); setWordsDirty(true); }} size={Math.max(3, w.w.length)} />
              </span>
            ))}
            {!words && <span className="muted small">Loading words…</span>}
            {words && !words.length && <span className="muted small">No speech in this clip.</span>}
          </div>
        </div>

        <div className="card">
          <div className="row sp"><h3 style={{ margin: 0 }}>Look for this clip</h3>
            <Toggle on={!!custom} onChange={(on) => setCustom(on ? { ...base } : null)} label="Custom layout" /></div>
          {custom && (
            <div className="grid2" style={{ marginTop: 12 }}>
              <Field label="Layout">
                <select className="select" value={custom.kind} onChange={(e) => L({ kind: e.target.value as LayoutCfg["kind"] })}>
                  <option value="facecam_top">Facecam top</option><option value="facecam_bottom">Facecam bottom</option>
                  <option value="pip">Picture in picture</option><option value="blur_fit">Blur fit</option>
                  <option value="fill">Fill</option><option value="gameplay_only">Gameplay only</option>
                </select>
              </Field>
              <Field label="Gameplay zoom"><Slider value={custom.gameplay_zoom} min={1} max={2.5} onChange={(x) => L({ gameplay_zoom: x })} fmt={(x) => `${x.toFixed(2)}×`} /></Field>
              <Field label="Gameplay focus · horizontal"><Slider value={custom.gameplay_focus_x} min={0} max={1} onChange={(x) => L({ gameplay_focus_x: x })} fmt={(x) => `${Math.round(x * 100)}`} /></Field>
              <Field label="Facecam height"><Slider value={custom.facecam_share} min={0.15} max={0.5} onChange={(x) => L({ facecam_share: x })} fmt={(x) => `${Math.round(x * 100)}%`} /></Field>
            </div>
          )}
          {!custom && <div className="small muted" style={{ marginTop: 8 }}>Using the project look. Turn on to tweak just this clip.</div>}
        </div>

        <div className="row sp">
          <button className="btn danger" onClick={async () => { if (confirm("Delete this clip and its file?")) { await api.deleteClip(project.id, clip.id); onProject(); } }}><Trash2 size={15} /> Delete clip</button>
          <div className="row">
            <button className="btn" disabled={!dirty || saving} onClick={() => save(false)}>Save only</button>
            <button className="btn primary" disabled={saving || (!dirty && clip.status === "done")} onClick={() => save(true)}>
              {saving ? <Loader2 size={15} className="spin" /> : <Scissors size={15} />} {dirty ? "Save & re-render" : "Render"}
            </button>
          </div>
        </div>
      </div>
    </div>
  );
}
