import { useEffect, useState } from "react";
import { Check } from "lucide-react";
import { Clip, fmt, Project, YouTubeReview, YouTubeUpload, youtube } from "../api";

function needsApproval({ render, upload }: YouTubeReview) {
  return !upload || upload.status === "review" || !!(render && upload.revision !== render.revision &&
    (upload.status === "approved" || upload.status === "scheduled"));
}

export default function YouTubeReviewView({ project }: { project: Project }) {
  const [items, setItems] = useState<Record<string, YouTubeReview> | null>(null);
  const [selected, setSelected] = useState<string>();
  const [error, setError] = useState("");

  useEffect(() => {
    let active = true;
    let timer: number;
    async function load() {
      try {
        const reviews = await youtube.reviews(project.id);
        if (active) { setItems(reviews); setError(""); }
      } catch (e) { if (active) setError((e as Error).message); }
      if (active) timer = window.setTimeout(load, 1500);
    }
    void load();
    return () => { active = false; window.clearTimeout(timer); };
  }, [project.id]);

  const clips = items ? project.clips.filter((clip) => items[clip.id]) : [];
  const clip = clips.find((candidate) => candidate.id === selected) ??
    (items && clips.find((candidate) => needsApproval(items[candidate.id]))) ?? clips[0];
  const review = clip && items?.[clip.id];
  const updateApproval = (id: string, upload: YouTubeUpload) => setItems((previous) =>
    previous?.[id] ? { ...previous, [id]: { ...previous[id], upload } } : previous);

  return <div className="col">
    {error && <p className="yt-error" role="alert">{error}</p>}
    {items && !clip && <div className="card empty"><h2>No clips ready for review</h2><p>Rendered clips will appear here.</p></div>}
    {!items && !error && <div className="sk" style={{ height: 220 }} />}
    {clip && review && items && <div className="yt-workspace">
      <div className="card yt-list" aria-label="Clips to review">
        {clips.map((item) => <button type="button" key={item.id} className="yt-clip" aria-pressed={item.id === clip.id} onClick={() => setSelected(item.id)}>
          <strong>{item.title}</strong>
          <span className="muted small">{fmt.dur(item.end - item.start)} · {needsApproval(items[item.id]) ? "Needs approval" : "Approved"}</span>
        </button>)}
      </div>
      <ClipReview key={`${clip.id}:${review.render?.revision ?? "missing"}`} projectId={project.id} clip={clip} review={review}
        onApprove={(upload) => { setSelected(clip.id); updateApproval(clip.id, upload); }} />
    </div>}
  </div>;
}

function ClipReview({ projectId, clip, review, onApprove }: {
  projectId: string; clip: Clip; review: YouTubeReview; onApprove: (upload: YouTubeUpload) => void;
}) {
  const { render } = review;
  const [previewed, setPreviewed] = useState(false);
  const [previewError, setPreviewError] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const pending = needsApproval(review);

  async function approve() {
    if (!render || !previewed || busy) return;
    setBusy(true);
    setError("");
    try { onApprove(await youtube.approve(projectId, clip.id, render.revision)); }
    catch (e) { setError((e as Error).message); }
    finally { setBusy(false); }
  }

  return <div className="card yt-review">
    {render && <video controls playsInline preload="metadata" className="yt-player" aria-label={`Preview ${clip.title}`}
      src={youtube.preview(projectId, clip.id, render.revision)} onPlaying={() => { setPreviewed(true); setPreviewError(false); }}
      onError={() => { setPreviewError(true); setPreviewed(false); }} />}
    <div className="col">
      <h3 style={{ margin: 0 }}>{render?.title || clip.title}</h3>
      {render?.description && <div className="muted" style={{ whiteSpace: "pre-wrap", overflowWrap: "anywhere" }}>{render.description}</div>}
      {previewError && <p className="yt-error" role="alert">The clip preview couldn’t play. Reopen this tab or render the clip again.</p>}
      {pending && render && review.upload?.status === "scheduled" && <span className="small muted">Approving this version clears the earlier upload schedule.</span>}
      {pending && render && !previewed && !previewError && <span className="small muted">Play the clip before approving.</span>}
      {pending && render && <div><button className="btn primary" disabled={!previewed || busy} onClick={approve}><Check size={15} /> Approve</button></div>}
      {pending && !render && <span className="small muted">Render the current version to approve it.</span>}
      {!pending && <span className="chip ok" role="status" style={{ alignSelf: "start" }}>Approved</span>}
      {error && <p className="yt-error" role="alert">{error}</p>}
    </div>
  </div>;
}
