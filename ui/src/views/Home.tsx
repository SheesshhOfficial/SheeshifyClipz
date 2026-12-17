import { useState } from "react";
import { AlertTriangle, ArrowRight, FolderOpen, Link2, Loader2, Radio, Wand2, SlidersHorizontal, Trash2 } from "lucide-react";
import { api, fmt, ProbeResult, Project } from "../api";
import { Seg, statusChip, queueText, useToast, ACTIVE } from "../components/ui";

export default function Home({ projects, refresh, open }: {
  projects: Project[]; refresh: () => void; open: (id: string) => void;
}) {
  const toast = useToast();
  const [url, setUrl] = useState("");
  const [probe, setProbe] = useState<ProbeResult | null>(null);
  const [busy, setBusy] = useState(false);
  const [deleting, setDeleting] = useState(false);
  const [language, setLanguage] = useState<"en" | "hinglish" | "auto">("en");
  const [mode, setMode] = useState<"review" | "auto">("review");
  const [context, setContext] = useState("");
  const [liveMinutes, setLiveMinutes] = useState(10);

  const check = async () => {
    if (!url.trim()) return;
    setBusy(true);
    setProbe(null);
    try {
      const p = await api.probe(url.trim());
      setProbe(p);
    } catch (e) {
      toast((e as Error).message, "bad");
    } finally {
      setBusy(false);
    }
  };

  const create = async () => {
    setBusy(true);
    try {
      const setup = { language, ...(context.trim() ? { ai: { context: context.trim() } } : {}) } as never;
      const p = await api.create({ url: url.trim(), setup, auto_run: mode === "auto", live_minutes: liveMinutes,
                                   allow_duplicate: !!probe?.existing?.projects.length });
      setUrl(""); setProbe(null);
      refresh();
      open(p.id);
    } catch (e) {
      toast((e as Error).message, "bad");
    } finally {
      setBusy(false);
    }
  };

  const isLive = probe?.live_status === "is_live";
  const already = probe?.existing?.projects ?? [];
  const before = probe?.existing?.remembered;

  return (
    <>
      <div className="hero">
        <h2>Turn any stream into Shorts, automatically</h2>
        <p>Paste a YouTube video, YouTube live or Twitch VOD link. Your GPU does the rest.</p>
        <div className="urlbar">
          <div className="grow" style={{ position: "relative" }}>
            <Link2 size={18} style={{ position: "absolute", left: 14, top: 15, color: "var(--muted)" }} />
            <input className="input" style={{ paddingLeft: 42 }} placeholder="https://www.youtube.com/watch?v=…  or  twitch.tv/videos/…"
                   value={url} onChange={(e) => { setUrl(e.target.value); setProbe(null); }}
                   onKeyDown={(e) => e.key === "Enter" && check()} autoFocus />
          </div>
          <button className="btn primary" disabled={busy || !url.trim()} onClick={check} style={{ padding: "0 22px" }}>
            {busy && !probe ? <Loader2 size={16} className="spin" /> : <ArrowRight size={16} />} Analyze link
          </button>
        </div>

        {probe && (
          <div className="probe">
            <img src={probe.thumbnail} alt="" />
            <div className="col">
              <div>
                <div style={{ fontSize: 18, fontWeight: 700, lineHeight: 1.3 }}>{probe.title}</div>
                <div className="muted" style={{ marginTop: 4 }}>
                  {probe.uploader} · {probe.extractor_key}
                  {probe.duration ? ` · ${fmt.time(probe.duration)}` : ""}
                  {probe.height ? ` · ${probe.height}p${probe.fps ? Math.round(probe.fps) : ""}` : ""}
                  {isLive && <span className="chip bad" style={{ marginLeft: 8 }}><Radio size={12} /> LIVE</span>}
                </div>
              </div>
              {already.map((x) => (
                <div key={x.id} className="card row sp" style={{ borderColor: "var(--warn)", padding: 14 }}>
                  <div className="row" style={{ minWidth: 0 }}>
                    <AlertTriangle size={18} color="var(--warn)" style={{ flex: "none" }} />
                    <div style={{ minWidth: 0 }}>
                      <b>This link is already in your project "{x.title}"</b>
                      <div className="small muted">{x.clips} clips{x.folder_name ? ` · folder: ${x.folder_name}` : ""} · added {new Date(x.created_at * 1000).toLocaleDateString()}</div>
                    </div>
                  </div>
                  <button className="btn primary sm" onClick={() => open(x.id)}><ArrowRight size={14} /> Go to project</button>
                </div>
              ))}
              {before && (
                <div className="card row" style={{ borderColor: "var(--info)", padding: 14 }}>
                  <FolderOpen size={18} color="var(--info)" style={{ flex: "none" }} />
                  <div style={{ minWidth: 0 }}>
                    <b>You used this link before</b> (that project was removed from the list)
                    <div className="small muted" style={{ overflowWrap: "anywhere" }}>
                      {before.folder_name ? `Folder: ${before.folder_name}${before.folder_exists ? " (its clips are still on disk)" : " (no longer on disk)"}` : "No clips were exported."}
                    </div>
                  </div>
                </div>
              )}

              <div className="row wrap" style={{ gap: 22 }}>
                <div className="field">
                  <label>Caption language</label>
                  <Seg value={language} onChange={setLanguage}
                       options={[{ value: "en", label: "English" }, { value: "hinglish", label: "Hinglish" }, { value: "auto", label: "Auto-detect" }]} />
                </div>
                <div className="field">
                  <label>Workflow</label>
                  <Seg value={mode} onChange={setMode}
                       options={[{ value: "review", label: <span className="row" style={{ gap: 6 }}><SlidersHorizontal size={13} /> Review setup first</span> },
                                 { value: "auto", label: <span className="row" style={{ gap: 6 }}><Wand2 size={13} /> Full auto</span> }]} />
                </div>
                {isLive && (
                  <div className="field" style={{ width: 150 }}>
                    <label>Record for (minutes)</label>
                    <input className="input" type="number" min={1} max={240} value={liveMinutes} onChange={(e) => setLiveMinutes(+e.target.value || 10)} />
                  </div>
                )}
              </div>
              <div className="field">
                <label>What is this video about? (helps the AI pick better moments)</label>
                <input className="input" placeholder="Game name or stream context (optional)" value={context} onChange={(e) => setContext(e.target.value)} />
              </div>
              <div className="row">
                <button className={"btn" + (already.length ? "" : " primary")} disabled={busy} onClick={create}>
                  {busy ? <Loader2 size={16} className="spin" /> : <Wand2 size={16} />}
                  {already.length ? "Add again anyway" : mode === "auto" ? "Start full auto" : "Download & set up"}
                </button>
                <span className="muted small">
                  {mode === "auto" ? "Facecam and layout are detected for you." : "You'll draw the facecam & gameplay area while it downloads."}
                </span>
              </div>
            </div>
          </div>
        )}
      </div>

      <div className="page-head">
        <div><h1>Your projects</h1><p>{projects.length ? `${projects.length} video${projects.length > 1 ? "s" : ""}` : "Nothing yet"}</p></div>
      </div>

      {projects.length === 0 ? (
        <div className="card empty">
          <Wand2 size={34} color="var(--accent)" />
          <h2>Paste your first link above</h2>
          <p>Clips are exported to <span className="mono">Exports/&lt;video name&gt;/clips</span> with titles, hooks and tags.</p>
        </div>
      ) : (
        <div className="pgrid">
          {projects.map((p) => {
            const chip = statusChip(p.status, p.queue);
            const running = ACTIVE.includes(p.status) && p.status !== "queued";
            const done = p.clips.filter((c) => c.status === "done").length;
            return (
              <div key={p.id} className="pcard" onClick={() => open(p.id)}>
                <div className="thumb" style={{ backgroundImage: p.thumbnail ? `url(${p.thumbnail})` : undefined }}>
                  <span className={"chip " + chip.cls}>{running && <Loader2 size={11} className="spin" />}{chip.label}</span>
                  {p.duration > 0 && <span className="dur">{fmt.time(p.duration)}</span>}
                </div>
                <div className="body">
                  <div className="title">{p.title}</div>
                  <div className="row sp small muted">
                    <span>{p.uploader ?? p.platform}</span>
                    <span>{p.clips.length ? `${done}/${p.clips.length} clips` : "no clips yet"}</span>
                  </div>
                  {(running || p.status === "queued" || p.status === "awaiting_setup") && (
                    <div>
                      <div className="progress"><i style={{ width: `${Math.round(p.progress * 100)}%` }} /></div>
                      <div className="small muted" style={{ marginTop: 6 }}>{p.queue ? queueText(p.queue) : p.message}</div>
                    </div>
                  )}
                  {p.status === "error" && <div className="small" style={{ color: "var(--bad)" }}>{p.error}</div>}
                  <div className="row sp">
                    <span className="small faint">{new Date(p.created_at * 1000).toLocaleDateString()}</span>
                    <button className="btn ghost sm icon danger" title="Delete project" disabled={deleting}
                            onClick={async (e) => {
                              e.stopPropagation();
                              if (!confirm(`Delete "${p.title}" and its download cache if no other project uses it?`)) return;
                              setDeleting(true);
                              try {
                                const result = await api.remove(p.id, false, true);
                                toast(result.cache_shared ? "Project deleted. Another project uses this download." : "Project deleted", "ok");
                                refresh();
                              } catch (err) { toast((err as Error).message, "bad"); }
                              finally { setDeleting(false); }
                            }}><Trash2 size={14} /></button>
                  </div>
                </div>
              </div>
            );
          })}
        </div>
      )}
    </>
  );
}
