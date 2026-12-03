import { useState } from "react";
import { Copy, FolderOpen, History as HistoryIcon, X } from "lucide-react";
import { api, Clip, fmt, HistoryBatch, Project, src } from "../api";
import { useToast } from "../components/ui";

/** Earlier versions. New picks and re-renders move the old files here (and into clipshistory/ on disk). */
export default function History({ project }: { project: Project }) {
  const toast = useToast();
  const [open, setOpen] = useState<{ batch: string; clip: string } | null>(null);
  const batches: HistoryBatch[] = project.history ?? [];

  if (!batches.length) {
    return (
      <div className="card empty">
        <HistoryIcon size={34} color="var(--accent)" />
        <h2>No history yet</h2>
        <p>When you find new clips or re-render, the previous versions are moved here instead of being removed.</p>
      </div>
    );
  }

  const copy = async (c: Clip) => {
    try {
      await navigator.clipboard.writeText(`${c.published_title ?? c.title}\n\n${c.published_description ?? c.description}\n\n${c.hashtags.join(" ")}`);
      toast("Title, description and tags copied", "ok");
    } catch { toast("Couldn't copy. Select the text instead.", "bad"); }
  };

  return (
    <div className="col" style={{ gap: 26 }}>
      <div className="row sp wrap">
        <div className="muted">{batches.length} earlier set{batches.length > 1 ? "s" : ""}</div>
        <button className="btn sm" onClick={() => api.openFolder(project.id, "history")}><FolderOpen size={14} /> Open history folder</button>
      </div>

      {batches.map((b) => {
        const sel = open?.batch === b.id ? b.clips.find((c) => c.id === open.clip) : undefined;
        return (
          <div key={b.id} className="col">
            <div className="sectitle" style={{ margin: 0 }}>
              <HistoryIcon size={16} />
              <span className="grow">Replaced {new Date(b.created_at * 1000).toLocaleString()}</span>
              <span className={"chip " + (b.reason === "re-render" ? "info" : "accent")}>{b.reason === "re-render" ? "Before re-render" : "Before new clips"}</span>
              <span className="chip">{b.clips.length} clip{b.clips.length > 1 ? "s" : ""}</span>
            </div>
            <div className="clip-list">
              {b.clips.map((c) => (
                <div key={c.id} className={"clipcard" + (sel?.id === c.id ? " sel" : "")}
                     onClick={() => setOpen(sel?.id === c.id ? null : { batch: b.id, clip: c.id })}>
                  <div className="th" style={{ backgroundImage: c.thumb ? `url(${src.historyThumb(project.id, b.id, c.id)})` : undefined, backgroundSize: "cover" }}>
                    <span className="rank">#{c.rank}</span>
                    <span className="score">{c.score}</span>
                  </div>
                  <div className="cb">
                    <div className="ct">{c.title}</div>
                    <div className="small muted" style={{ marginTop: 4 }}>{fmt.time(c.start)} · {fmt.dur(c.end - c.start)}</div>
                  </div>
                </div>
              ))}
            </div>
            {sel && (
              <div className="editor">
                <div className="phone">
                  <video key={sel.id} src={src.historyClip(project.id, b.id, sel.id)} controls />
                </div>
                <div className="card col">
                  <div className="row sp">
                    <b>{sel.published_title ?? sel.title}</b>
                    <button className="btn ghost sm icon" title="Close" onClick={() => setOpen(null)}><X size={14} /></button>
                  </div>
                  <div style={{ whiteSpace: "pre-wrap" }}>{sel.published_description ?? sel.description}</div>
                  <div className="muted">{sel.hashtags.join(" ")}</div>
                  <div className="small faint mono" style={{ overflowWrap: "anywhere" }}>{sel.file}</div>
                  <div><button className="btn sm" onClick={() => copy(sel)}><Copy size={14} /> Copy title, description & tags</button></div>
                </div>
              </div>
            )}
          </div>
        );
      })}
    </div>
  );
}
