import { useEffect, useState } from "react";
import { AlertTriangle, ArrowLeft, Check, ExternalLink, Eye, FolderOpen, Loader2, Music2, Plus, Wand2 } from "lucide-react";
import { api, Campaign, fmt, Project, src } from "../api";
import ClipPanel from "./ClipPanel";
import { Field, Seg, Slider, Toggle, useToast, statusChip } from "../components/ui";

export default function Personalized({ campaignId, projects, go, refresh }: {
  campaignId: string | null; projects: Project[]; go: (hash: string) => void; refresh: () => void;
}) {
  const toast = useToast();
  const [list, setList] = useState<Campaign[]>([]);
  const [vision, setVision] = useState<string[]>([]);

  useEffect(() => { api.campaigns().then((r) => { setList(r.campaigns); setVision(r.vision); }).catch((e) => toast(e.message, "bad")); }, [toast]);

  const campaign = list.find((c) => c.id === campaignId);
  if (campaign) return <CampaignPage key={campaign.id} campaign={campaign} vision={vision} projects={projects} go={go} refresh={refresh} />;

  return (
    <>
      <div className="page-head"><div><h1>Personalized</h1><p>Campaign clipping that follows each brief: what to show, the audio rule, the text, the caption.</p></div></div>
      <div className="pgrid">
        {list.map((c, i) => {
          const made = projects.reduce((n, p) => n + (p.campaigns?.[c.id]?.clips?.length ?? 0), 0);
          return (
            <div key={c.id} className="pcard" onClick={() => go(`#/personalized/${c.id}`)}>
              <div className="body" style={{ padding: 20 }}>
                <div className="row sp"><span className="chip accent">#{i + 1}</span><span className="chip">{c.platform}</span></div>
                <div style={{ fontSize: 21, fontWeight: 800 }}>{c.name}</div>
                <div className="muted">{c.release}</div>
                <div className="small">{c.summary}</div>
                <div className="row wrap">{Object.values(c.formats).map((f) => <span key={f.label} className="chip">{f.label}</span>)}</div>
                <div className="small faint">{made ? `${made} clips made` : "No clips yet"}</div>
              </div>
            </div>
          );
        })}
      </div>
    </>
  );
}

function CampaignPage({ campaign, vision, projects, go, refresh }: {
  campaign: Campaign; vision: string[]; projects: Project[]; go: (h: string) => void; refresh: () => void;
}) {
  const toast = useToast();
  const [picked, setPicked] = useState<string[]>([]);
  const [formats, setFormats] = useState<string[]>(Object.keys(campaign.formats));
  const [count, setCount] = useState(3);
  const [length, setLength] = useState(campaign.default_len);
  const [audio, setAudio] = useState(campaign.audio);
  const [url, setUrl] = useState("");
  const [ideas, setIdeas] = useState(true);
  const [busy, setBusy] = useState(false);
  const [open, setOpen] = useState<{ pid: string; clip: string } | null>(null);
  const [brief, setBrief] = useState(false);
  const movies = campaign.source === "movies";
  const pool = projects.filter((p) => (movies ? p.local : !p.local));

  useEffect(() => {
    if (movies && !projects.some((p) => p.local)) api.importMovies().then(refresh).catch((e) => toast(e.message, "bad"));
  }, [movies]); // eslint-disable-line react-hooks/exhaustive-deps

  const toggle = (list: string[], v: string) => (list.includes(v) ? list.filter((x) => x !== v) : [...list, v]);

  const addLink = async () => {
    if (!url.trim()) return;
    setBusy(true);
    try {
      const probe = await api.probe(url.trim());
      const known = probe.existing?.projects?.[0];
      if (known) {
        setPicked((p) => (p.includes(known.id) ? p : [...p, known.id]));
        toast(`Already in your projects as "${known.title}". Selected it.`, "info");
      } else {
        const p = await api.create({ url: url.trim(), auto_run: false, download_only: true });
        setPicked((x) => [...x, p.id]);
        toast("Downloading. You can start the clips now; they begin when the download is done.", "ok");
      }
      setUrl(""); refresh();
    } catch (e) { toast((e as Error).message, "bad"); } finally { setBusy(false); }
  };

  const run = async () => {
    setBusy(true);
    try {
      const r = await api.runCampaign(campaign.id, { project_ids: picked, formats, count, length, audio, suggest: ideas });
      toast(`Making ${campaign.name} clips for ${r.started.length} video${r.started.length > 1 ? "s" : ""}${r.skipped.length ? ` · ${r.skipped.length} busy, skipped` : ""}`, "ok");
      refresh();
    } catch (e) { toast((e as Error).message, "bad"); } finally { setBusy(false); }
  };

  const withClips = pool.filter((p) => p.campaigns?.[campaign.id]);
  const needsCam = formats.some((f) => campaign.formats[f]?.layout === "facecam_top");

  return (
    <>
      <button className="btn ghost sm" onClick={() => go("#/personalized")} style={{ marginBottom: 10 }}><ArrowLeft size={14} /> All campaigns</button>
      <div className="page-head">
        <div><h1>{campaign.name} <span className="muted" style={{ fontWeight: 500 }}>· {campaign.release}</span></h1><p>{campaign.summary}</p></div>
        <div className="row">
          <button className="btn" onClick={() => setBrief(!brief)}><Eye size={15} /> {brief ? "Hide" : "Show"} brief rules</button>
          <button className="btn" onClick={() => api.openCampaignFolder(campaign.id)}><FolderOpen size={15} /> Open folder</button>
        </div>
      </div>

      <div className="card" style={{ marginBottom: 18, borderColor: "rgba(255,179,71,.35)" }}>
        {campaign.warnings.map((w) => (
          <div key={w} className="row" style={{ alignItems: "flex-start", marginBottom: 6 }}>
            <AlertTriangle size={15} color="var(--warn)" style={{ flex: "none", marginTop: 2 }} /><span className="small">{w}</span>
          </div>
        ))}
        {campaign.tracks.length > 0 && (
          <div className="row wrap" style={{ marginTop: 8 }}>
            <span className="small muted"><Music2 size={13} /> Official sound to attach when you post ({campaign.platform}):</span>
            {campaign.tracks.map((t) => <a key={t.url} className="chip accent" href={t.url} target="_blank" rel="noreferrer">{t.name} <ExternalLink size={10} /></a>)}
          </div>
        )}
        {brief && (
          <div className="col" style={{ marginTop: 14, gap: 6 }}>
            {campaign.rules.map((r) => <div key={r} className="row small" style={{ alignItems: "flex-start" }}><Check size={14} color="var(--ok)" style={{ flex: "none", marginTop: 2 }} />{r}</div>)}
            <div className="small muted">Audience: {campaign.audience} · Minimum engagement: {campaign.engagement}</div>
          </div>
        )}
      </div>

      <div className="card col" style={{ gap: 16, marginBottom: 24 }}>
        <div className="field">
          <label>1 · {movies ? "Movies to edit from" : "Videos to clip from"}</label>
          <div className="row wrap">
            {pool.map((p) => (
              <button key={p.id} className={"choice" + (picked.includes(p.id) ? " on" : "")} style={{ width: 190, textAlign: "left" }}
                      onClick={() => setPicked(toggle(picked, p.id))}>
                <div style={{ aspectRatio: "16/9", borderRadius: 8, background: p.thumbnail ? `#000 url(${p.thumbnail}) center/cover` : "#000" }} />
                <div className="t" style={{ overflow: "hidden", textOverflow: "ellipsis", whiteSpace: "nowrap" }} title={p.title}>{p.title}</div>
                <div className="d">{p.duration ? fmt.time(p.duration) : ""} · {statusChip(p.status, p.queue).label}{needsCam && !p.setup.layout.facecam ? " · no facecam box" : ""}</div>
              </button>
            ))}
            {!pool.length && <span className="muted">{movies ? "Looking for the movie files…" : "No videos yet. Add a link below."}</span>}
          </div>
          {movies ? (
            <div className="row" style={{ marginTop: 6 }}>
              <span className="small muted">Movie files are used where they are: {campaign.movies_dir}</span>
              <button className="btn sm" onClick={() => api.importMovies().then((r) => { refresh(); toast(`${r.projects.length} movie file${r.projects.length === 1 ? "" : "s"} found`, "ok"); }).catch((e) => toast(e.message, "bad"))}>Look again</button>
            </div>
          ) : (
            <div className="row" style={{ marginTop: 6 }}>
              <input className="input" placeholder="Or paste a new YouTube / Twitch link to download" value={url}
                     onChange={(e) => setUrl(e.target.value)} onKeyDown={(e) => e.key === "Enter" && addLink()} />
              <button className="btn" disabled={busy || !url.trim()} onClick={addLink}><Plus size={14} /> Add</button>
            </div>
          )}
        </div>
        <div className="field">
          <label>2 · {movies ? "Pillars (what each edit is about)" : "Formats allowed by the brief"}</label>
          <div className="row wrap" style={{ gap: 20 }}>
            {Object.entries(campaign.formats).map(([k, f]) => (
              <Toggle key={k} on={formats.includes(k)} onChange={() => setFormats(toggle(formats, k))} label={f.label} hint={f.want} />
            ))}
          </div>
        </div>
        <div className="grid3">
          <Field label={movies ? "3 · Edits per movie" : "3 · Clips per video"}><Slider value={count} min={1} max={10} step={1} onChange={setCount} fmt={(v) => `${v}`} /></Field>
          <Field label={`Length (brief: ${campaign.min_len}s minimum)`}><Slider value={length} min={campaign.min_len} max={campaign.max_len} step={1} onChange={setLength} fmt={(v) => `${v}s`} /></Field>
          <Field label={movies ? "Audio" : "Audio (stream sound is always muted)"}>
            <Seg value={audio} onChange={setAudio}
                 options={campaign.audio_choices.map((a) => ({ value: a, label: a === "song" ? "Song over clip" : a === "film" ? "Film dialogue and sound" : "Silent" }))} />
          </Field>
        </div>
        <Toggle on={ideas} onChange={setIdeas} label="Suggest 10 on-screen texts for every new clip" hint="AI writes them from the clip's frames; pick one in the clip editor" />
        <div className="row">
          <button className="btn primary" disabled={busy || !picked.length || !formats.length} onClick={run}>
            {busy ? <Loader2 size={16} className="spin" /> : <Wand2 size={16} />} Make {campaign.name} {movies ? "edits" : "clips"}
          </button>
          <span className="small muted">
            {vision.length ? `An AI looks at the frames (${vision[0]}), so clips are chosen by what is on screen.` : "Add an NVIDIA, Groq or OpenRouter key in Settings first: this needs an AI that can see."}
          </span>
        </div>
      </div>

      {withClips.map((p) => {
        const record = p.campaigns![campaign.id];
        const clips = record.clips ?? [];
        const working = record.status === "working" || record.status === "queued";
        const sel = open?.pid === p.id ? clips.find((c) => c.id === open.clip) : undefined;
        return (
          <div key={p.id} className="col" style={{ marginBottom: 28 }}>
            <div className="row sp wrap">
              <div className="sectitle" style={{ margin: 0 }}>{p.title}</div>
              <div className="row">
                <span className="chip">{clips.length} clip{clips.length === 1 ? "" : "s"}</span>
                {working && <button className="btn sm" onClick={() => api.cancel(p.id).then(refresh)}>Stop</button>}
                <button className="btn sm" onClick={() => api.openCampaignFolder(campaign.id, p.id)}><FolderOpen size={13} /> Folder & post kit</button>
              </div>
            </div>
            {working && (
              <div>
                <div className="progress"><i style={{ width: `${Math.round((record.progress ?? 0) * 100)}%` }} /></div>
                <div className="small muted" style={{ marginTop: 6 }}>{record.message}</div>
              </div>
            )}
            {record.status === "error" && <div className="chip bad" style={{ whiteSpace: "normal" }}>{record.error}</div>}
            {record.note && !working && <div className="small" style={{ color: "var(--warn)" }}>{record.note}</div>}
            <div className="clip-list">
              {clips.map((c) => (
                <div key={c.id} className={"clipcard" + (sel?.id === c.id ? " sel" : "")} onClick={() => setOpen(sel?.id === c.id ? null : { pid: p.id, clip: c.id })}>
                  <div className="th" style={{ backgroundImage: c.thumb ? `url(${src.campaignThumb(p.id, campaign.id, c.id, c.rendered_at)})` : undefined, backgroundSize: "cover" }}>
                    <span className="rank">#{c.rank}</span>
                    <span className="score">{c.score}</span>
                  </div>
                  <div className="cb">
                    <div className="ct">{c.text}</div>
                    <div className="small muted" style={{ marginTop: 4 }}>{campaign.formats[c.format]?.label} · {c.segments ? `${c.segments.length} cuts` : c.track.name}</div>
                  </div>
                </div>
              ))}
            </div>
            {sel && <ClipPanel key={`${sel.id}-${sel.rendered_at}-${sel.text}`} campaign={campaign} project={p} clip={sel} busy={working} onClose={() => setOpen(null)} refresh={refresh} />}
          </div>
        );
      })}
    </>
  );
}
