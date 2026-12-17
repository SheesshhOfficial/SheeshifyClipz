import { useCallback, useEffect, useState } from "react";
import { ArrowLeft, ExternalLink, FolderOpen, Loader2, RotateCcw, Square, Check, Film, Scissors, SlidersHorizontal, Activity, History as HistoryIcon, HardDrive, Youtube } from "lucide-react";
import { api, Meta, Project } from "../api";
import { statusChip, queueText, useToast, ACTIVE } from "../components/ui";
import Clips from "./Clips";
import History from "./History";
import Storage from "./Storage";
import Setup from "./Setup";
import ManualClipping from "./ManualClipping";
import YouTubeReview from "./YouTubeReview";

const STEPS: { id: string; label: string }[] = [
  { id: "download", label: "Download" }, { id: "prepare", label: "Prepare" }, { id: "transcribe", label: "Transcribe" },
  { id: "rank", label: "Find moments" }, { id: "render", label: "Render" }, { id: "package", label: "Package" },
];

export default function ProjectView({ id, meta, back, refreshList }: { id: string; meta: Meta | null; back: () => void; refreshList: () => void }) {
  const toast = useToast();
  const [p, setP] = useState<Project | null>(null);
  const [tab, setTab] = useState<"overview" | "setup" | "manual" | "clips" | "youtube" | "history" | "storage" | null>(null);
  const [gone, setGone] = useState(false);

  const load = useCallback(async () => {
    try { setP(await api.project(id)); } catch { setGone(true); }
  }, [id]);

  useEffect(() => { load(); const iv = setInterval(load, 1200); return () => clearInterval(iv); }, [load]);

  // pick a sensible first tab once
  useEffect(() => {
    if (!p || tab) return;
    if (p.status === "awaiting_setup" || (!p.clips.length && p.source)) setTab("setup");
    else if (p.clips.length) setTab("clips");
    else setTab("overview");
  }, [p, tab]);

  if (gone) return <div className="card empty"><h2>Project not found</h2><button className="btn" onClick={back}>Back to projects</button></div>;
  if (!p) return <div className="sk" style={{ height: 240 }} />;

  const chip = statusChip(p.status, p.queue);
  const running = ACTIVE.includes(p.status);
  const done = p.clips.filter((c) => c.status === "done").length;
  const t = tab ?? "overview";
  const stepIdx = STEPS.findIndex((s) => s.id === p.stage);

  return (
    <>
      <button className="btn ghost sm" onClick={back} style={{ marginBottom: 10 }}><ArrowLeft size={14} /> All projects</button>
      <div className="page-head">
        <div style={{ minWidth: 0 }}>
          <div className="row" style={{ marginBottom: 6 }}>
            <span className={"chip " + chip.cls}>{running && p.status !== "queued" && <Loader2 size={11} className="spin" />}{chip.label}</span>
            {p.live_status === "is_live" && <span className="chip bad">LIVE capture</span>}
            <span className="chip">{p.setup.language === "hinglish" ? "Hinglish" : p.setup.language === "auto" ? "Auto language" : "English"}</span>
          </div>
          <h1 style={{ overflow: "hidden", textOverflow: "ellipsis" }}>{p.title}</h1>
          <p>{p.uploader} · <a href={p.url} target="_blank" rel="noreferrer" style={{ color: "var(--accent)" }}>source <ExternalLink size={11} /></a></p>
        </div>
        <div className="row">
          {running && <button className="btn" onClick={() => api.cancel(p.id)}><Square size={14} /> Stop</button>}
          {(p.status === "error" || p.status === "cancelled") && <button className="btn primary" onClick={async () => { await api.retry(p.id); load(); }}><RotateCcw size={14} /> Retry</button>}
          {p.export_folder && <button className="btn" onClick={() => api.openFolder(p.id)}><FolderOpen size={15} /> Open folder</button>}
        </div>
      </div>

      {(running || p.status === "error" || p.status === "awaiting_setup") && (
        <div className="card" style={{ marginBottom: 20 }}>
          <div className="steps" style={{ marginBottom: 14 }}>
            {STEPS.map((s, i) => {
              const cls = p.status === "done" || i < stepIdx || (p.status === "awaiting_setup" && i <= 2) ? "done" : i === stepIdx && running ? "now" : "";
              return (
                <div key={s.id} className={"step " + cls}>
                  <div className="n">Step {i + 1} {cls === "done" && <Check size={11} />}</div>
                  <div className="s">{s.label}</div>
                </div>
              );
            })}
          </div>
          <div className="progress"><i style={{ width: `${Math.round(p.progress * 100)}%` }} /></div>
          <div className="row sp" style={{ marginTop: 8 }}>
            <span className="muted small">{p.status === "error" ? <span style={{ color: "var(--bad)" }}>{p.error}</span> : p.queue ? queueText(p.queue) : p.message}</span>
            <span className="small faint">{Math.round(p.progress * 100)}%</span>
          </div>
        </div>
      )}

      <div className="tabs">
        <button className={"tab" + (t === "overview" ? " on" : "")} onClick={() => setTab("overview")}><Activity size={15} /> Activity</button>
        <button className={"tab" + (t === "setup" ? " on" : "")} onClick={() => setTab("setup")}><SlidersHorizontal size={15} /> Setup</button>
        <button className={"tab" + (t === "manual" ? " on" : "")} onClick={() => setTab("manual")}><Scissors size={15} /> Manual clipping</button>
        <button className={"tab" + (t === "clips" ? " on" : "")} onClick={() => setTab("clips")}><Film size={15} /> Clips {p.clips.length ? `(${done}/${p.clips.length})` : ""}</button>
        <button className={"tab" + (t === "youtube" ? " on" : "")} onClick={() => setTab("youtube")}><Youtube size={15} /> YouTube Review</button>
        <button className={"tab" + (t === "history" ? " on" : "")} onClick={() => setTab("history")}>
          <HistoryIcon size={15} /> History {p.history?.length ? `(${p.history.reduce((n, b) => n + b.clips.length, 0)})` : ""}
        </button>
        <button className={"tab" + (t === "storage" ? " on" : "")} onClick={() => setTab("storage")}><HardDrive size={15} /> Storage</button>
      </div>

      {t === "overview" && (
        <div className="col">
          <div className="card">
            <h3>Log</h3>
            <div className="logbox">
              {[...p.log].reverse().map((l, i) => <div key={i}><span className="faint">{new Date(l.t * 1000).toLocaleTimeString()}</span>  {l.msg}</div>)}
              {!p.log.length && <div className="faint">Nothing yet.</div>}
            </div>
          </div>
          {p.source && (
            <div className="card">
              <h3>Source</h3>
              <dl className="kv">
                <dt>Resolution</dt><dd>{p.source.width}×{p.source.height} @ {p.source.fps} fps · {p.source.vcodec}</dd>
                <dt>Length</dt><dd>{Math.round(p.source.duration / 60)} min</dd>
                <dt>Export folder</dt><dd className="mono">{p.export_folder ?? "created when clips render"}</dd>
              </dl>
              {!running && (
                <button className="btn sm" style={{ marginTop: 14 }} onClick={async () => {
                  if (!confirm("Delete the downloaded video to free disk space? Your clips, transcript and settings stay. It downloads again if you re-render.")) return;
                  try { const r = await api.freeCache(p.id); toast(`Freed ${(r.freed_mb / 1000).toFixed(1)} GB`, "ok"); } catch (e) { toast((e as Error).message, "bad"); }
                }}>Free disk space (delete downloaded video)</button>
              )}
            </div>
          )}
        </div>
      )}
      {t === "setup" && <Setup project={p} meta={meta} onProject={() => { load(); refreshList(); }} />}
      {t === "manual" && <ManualClipping project={p} onProject={() => { load(); refreshList(); }} openClips={() => setTab("clips")} />}
      {t === "clips" && <Clips project={p} meta={meta} onProject={() => { load(); refreshList(); }} />}
      {t === "youtube" && <YouTubeReview project={p} />}
      {t === "history" && <History project={p} />}
      {t === "storage" && <Storage project={p} onProject={() => { load(); refreshList(); }} />}
    </>
  );
}
