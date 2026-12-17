import { FormEvent, useEffect, useState } from "react";
import { CalendarClock, ExternalLink, Upload } from "lucide-react";
import { YouTubeChannel, YouTubeUpload, YouTubeVisibility, youtube } from "../api";
import { channelLabel } from "./YouTubeConnection";

const statusLabels: Record<YouTubeUpload["status"], string> = {
  approved: "Ready to upload", scheduled: "Scheduled", queued: "Queued", uploading: "Uploading",
  uploaded: "Uploaded", failed: "Upload failed", review: "Needs approval",
};

const uploadKey = ({ pid, cid }: YouTubeUpload) => `${pid}:${cid}`;

function localDateInput(date: Date) {
  return new Date(date.getTime() - date.getTimezoneOffset() * 60_000).toISOString().slice(0, 16);
}

export default function YouTubeUploads() {
  const [jobs, setJobs] = useState<YouTubeUpload[] | null>(null);
  const [channel, setChannel] = useState<YouTubeChannel | null>(null);
  const [selected, setSelected] = useState<string>();
  const [error, setError] = useState("");

  useEffect(() => {
    let active = true;
    let timer: number;
    async function load() {
      try {
        const [uploads, connection] = await Promise.all([youtube.uploads(), youtube.channel()]);
        if (active) { setJobs(uploads); setChannel(connection.channel); setError(""); }
      } catch (e) { if (active) setError((e as Error).message); }
      if (active) timer = window.setTimeout(load, 1500);
    }
    void load();
    return () => { active = false; window.clearTimeout(timer); };
  }, []);

  const job = jobs?.find((item) => uploadKey(item) === selected) ?? jobs?.[0];
  function updateJob(updated: YouTubeUpload) {
    setJobs((current) => current?.map((item) => uploadKey(item) === uploadKey(updated) ? updated : item) ?? [updated]);
  }

  return <div className="col">
    <div className="page-head"><div><h1>YouTube Uploads</h1><p>Upload approved clips now or at a scheduled time.</p></div></div>
    <div className="card row sp wrap">
      <strong>{channel ? channelLabel(channel) : "YouTube channel disconnected"}</strong>
      {!channel && <a className="btn sm" href="#/settings">Connect in Settings</a>}
    </div>
    {error && <p className="yt-error" role="alert">{error}</p>}
    {!jobs && !error && <div className="sk" style={{ height: 220 }} />}
    {jobs?.length === 0 && <div className="card empty"><h2>No approved clips yet</h2><p>Approve a rendered clip in a project’s YouTube Review tab.</p></div>}
    {job && jobs && <div className="yt-workspace">
      <div className="card yt-list" aria-label="YouTube upload queue">
        {jobs.map((item) => <button type="button" key={uploadKey(item)} className="yt-clip" aria-pressed={uploadKey(item) === uploadKey(job)}
          onClick={() => setSelected(uploadKey(item))}>
          <strong>{item.title || "Untitled clip"}</strong><span className="small muted">{statusLabels[item.status]}</span>
        </button>)}
      </div>
      <UploadDetails key={`${uploadKey(job)}:${job.revision}:${job.status}:${job.upload_at}`} job={job} channel={channel} onUpdate={updateJob} />
    </div>}
  </div>;
}

function UploadDetails({ job, channel, onUpdate }: { job: YouTubeUpload; channel: YouTubeChannel | null; onUpdate: (job: YouTubeUpload) => void }) {
  const [title, setTitle] = useState(job.title || "");
  const [description, setDescription] = useState(job.description || "");
  const [visibility, setVisibility] = useState<YouTubeVisibility>(job.visibility === "scheduled" ? "private" : job.visibility);
  const [audience, setAudience] = useState(job.made_for_kids ? "yes" : "no");
  const [timing, setTiming] = useState(job.status === "scheduled" ? "later" : "now");
  const [time, setTime] = useState(() => job.upload_at ? localDateInput(new Date(job.upload_at)) : "");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const mayUpload = job.status === "approved" || job.status === "scheduled";

  async function change(action: () => Promise<YouTubeUpload>) {
    setBusy(true);
    setError("");
    try { onUpdate(await action()); }
    catch (e) { setError((e as Error).message); }
    finally { setBusy(false); }
  }

  function upload(event: FormEvent) {
    event.preventDefault();
    if (!channel || busy) return;
    const uploadAt = timing === "later" ? new Date(time) : null;
    if (uploadAt && !(uploadAt.getTime() > Date.now())) {
      setError("Choose an upload time in the future.");
      return;
    }
    void change(() => youtube.upload(job.pid, job.cid, { revision: job.revision, channel_id: channel.id,
      title, description, visibility, made_for_kids: audience === "yes", upload_at: uploadAt?.toISOString() ?? null }));
  }

  return <div className="card col">
    <div className="row sp wrap">
      <h2 style={{ margin: 0 }}>{job.title || "Untitled clip"}</h2>
      <span className={`chip${job.status === "uploaded" ? " ok" : ""}`} role="status">{statusLabels[job.status]}</span>
    </div>
    {job.project_title && <a className="small" href={`#/project/${job.pid}`}>{job.project_title}</a>}
    {job.upload_at && <span className="small muted">Upload time · {new Date(job.upload_at).toLocaleString()}</span>}
    {job.publish_at && <span className="small muted">YouTube publish time · {new Date(job.publish_at).toLocaleString()}</span>}
    {!mayUpload && job.channel && <span className="small muted">{channelLabel(job.channel)} · {job.visibility}</span>}
    {job.status === "uploading" && <progress className="yt-upload-progress" aria-label="Upload progress" max={job.size} value={job.sent} />}
    {(job.status === "queued" || job.status === "uploading") && <span className="small muted">Keep SheeshifyClipz open to finish the upload.</span>}
    {job.error && <p className="yt-error">{job.error}</p>}
    {job.video_id && <div><a className="btn sm" href={`https://studio.youtube.com/video/${job.video_id}/edit`} target="_blank" rel="noreferrer">Open in YouTube Studio <ExternalLink size={13} /></a></div>}
    {job.status === "failed" && <div><button type="button" className="btn sm" disabled={busy || !channel || channel.id !== job.channel?.id}
      onClick={() => void change(() => youtube.retry(job.pid, job.cid))}>Retry upload</button></div>}
    {mayUpload && <form className="col" onSubmit={upload}>
      <label className="field"><span className="lbl">YouTube title</span><input className="input" required maxLength={100} value={title} onChange={(e) => setTitle(e.target.value)} /></label>
      <label className="field"><span className="lbl">Description and hashtags</span><textarea className="textarea" rows={4} value={description} onChange={(e) => setDescription(e.target.value)} /></label>
      <div className="grid2">
        <label className="field"><span className="lbl">Visibility</span><select className="select" value={visibility} onChange={(e) => setVisibility(e.target.value as YouTubeVisibility)}>
          <option value="private">Private</option><option value="unlisted">Unlisted</option><option value="public">Public</option>
        </select></label>
        <label className="field"><span className="lbl">Made for kids?</span><select className="select" value={audience} onChange={(e) => setAudience(e.target.value)}>
          <option value="no">No</option><option value="yes">Yes</option>
        </select></label>
        <label className="field"><span className="lbl">When to upload</span><select className="select" value={timing} onChange={(e) => {
          const next = e.target.value;
          setTiming(next);
          if (next === "later" && !time) setTime(localDateInput(new Date()));
        }}>
          <option value="now">Now</option><option value="later">At a scheduled time</option>
        </select></label>
        {timing === "later" && <label className="field"><span className="lbl">Upload date and time (local)</span>
          <input type="datetime-local" required className="input" value={time} onChange={(e) => setTime(e.target.value)} />
        </label>}
      </div>
      {timing === "later" && <span className="small muted">Keep SheeshifyClipz open at the scheduled time. If it’s closed, the upload starts when you reopen it.</span>}
      <div className="row wrap">
        <button className="btn primary" disabled={busy || !channel}>
          {timing === "later" ? <CalendarClock size={15} /> : <Upload size={15} />}
          {timing === "now" ? "Upload now" : job.status === "scheduled" ? "Save schedule" : "Schedule upload"}
        </button>
        {job.status === "scheduled" && <button className="btn" type="button" disabled={busy}
          onClick={() => void change(() => youtube.cancelSchedule(job.pid, job.cid))}>Cancel schedule</button>}
      </div>
    </form>}
    {error && <p className="yt-error" role="alert">{error}</p>}
  </div>;
}
