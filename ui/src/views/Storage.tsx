import { useCallback, useEffect, useState } from "react";
import { Download, FolderSearch, HardDrive, Loader2, Trash2, Video } from "lucide-react";
import { api, fmt, Project, StorageItem, StorageReport } from "../api";
import { useToast } from "../components/ui";

export function bytes(n: number): string {
  if (n >= 1e9) return `${(n / 1e9).toFixed(n >= 1e10 ? 1 : 2)} GB`;
  if (n >= 1e6) return `${(n / 1e6).toFixed(n >= 1e8 ? 0 : 1)} MB`;
  if (n >= 1e3) return `${Math.round(n / 1e3)} KB`;
  return `${n} B`;
}

/** Everything this project keeps on disk: where it is, how big, and what can be deleted or fetched again. */
export default function Storage({ project, onProject }: { project: Project; onProject: () => void }) {
  const toast = useToast();
  const [data, setData] = useState<StorageReport | null>(null);
  const [working, setWorking] = useState<string | null>(null);

  const load = useCallback(() => { api.storage(project.id).then(setData).catch((e) => toast(e.message, "bad")); }, [project.id, toast]);
  useEffect(() => { load(); }, [load, project.status, project.clips.length]);

  if (!data) return <div className="sk" style={{ height: 240 }} />;

  const source = data.items.find((i) => i.key === "source")!;
  const busy = data.busy;
  const downloading = busy && project.status === "downloading";

  const remove = async (item: StorageItem) => {
    const shared = data.shared_with.length && item.group !== "Exports" ? `\n\nAlso used by: ${data.shared_with.join(", ")}` : "";
    if (!confirm(`Delete ${item.label} (${bytes(item.size)})?\n\n${item.delete_note}${shared}`)) return;
    setWorking(item.key);
    try {
      const r = await api.deleteStorage(project.id, item.key);
      toast(`Freed ${bytes(r.freed)}`, "ok");
      load(); onProject();
    } catch (e) { toast((e as Error).message, "bad"); } finally { setWorking(null); }
  };
  const again = async () => {
    setWorking("source");
    try { await api.redownload(project.id); toast("Downloading the source video again", "ok"); onProject(); load(); }
    catch (e) { toast((e as Error).message, "bad"); } finally { setWorking(null); }
  };
  const reveal = (key: string) => api.reveal(project.id, key).catch((e) => toast(e.message, "bad"));

  const groups = ["Working files", "Exports", "Songs used", "Overlays used"].map((g) => ({ name: g, items: data.items.filter((i) => i.group === g) }))
    .filter((g) => g.items.length);

  return (
    <div className="col" style={{ gap: 18 }}>
      <div className="row sp wrap">
        <div className="muted">This project uses <b style={{ color: "var(--text)" }}>{bytes(data.total)}</b> · {bytes(data.disk_free)} free on the drive</div>
        {data.shared_with.length > 0 && <span className="chip warn">Video files shared with {data.shared_with.length} other project{data.shared_with.length > 1 ? "s" : ""}</span>}
      </div>

      <div className="card">
        <div className="sectitle"><Video size={18} /> <span className="grow">Source video</span>
          <span className={"chip " + (source.exists ? "ok" : "warn")}>{source.exists ? "On disk" : downloading ? "Downloading" : "Deleted"}</span></div>
        <dl className="kv">
          <dt>File name</dt><dd className="mono">{source.label}</dd>
          <dt>Location</dt><dd className="mono" style={{ overflowWrap: "anywhere" }}>{source.path}</dd>
          <dt>Size</dt><dd>{source.exists ? bytes(source.size) : "not on disk"}</dd>
          <dt>Video</dt><dd>{data.source.width ? `${data.source.width}×${data.source.height} @ ${Math.round(data.source.fps ?? 0)}fps · ${data.source.codec} · ` : ""}{fmt.time(data.source.duration ?? 0)}</dd>
          <dt>Link</dt><dd style={{ overflowWrap: "anywhere" }}><a href={data.source.url} target="_blank" rel="noreferrer" style={{ color: "var(--accent)" }}>{data.source.url}</a></dd>
        </dl>
        <div className="row" style={{ marginTop: 14 }}>
          <button className="btn sm" onClick={() => reveal("source")}><FolderSearch size={14} /> Show in folder</button>
          {source.exists ? (
            <button className="btn sm danger" disabled={busy || working === "source"} onClick={() => remove(source)}><Trash2 size={14} /> Delete video</button>
          ) : (
            <button className="btn sm primary" disabled={busy || working === "source"} onClick={again}>
              {downloading || working === "source" ? <Loader2 size={14} className="spin" /> : <Download size={14} />} Download again
            </button>
          )}
          {busy && <span className="small muted">{project.message}</span>}
        </div>
        {source.exists && <div className="small faint" style={{ marginTop: 10 }}>{source.delete_note}</div>}
      </div>

      {groups.map((g) => (
        <div key={g.name} className="card">
          <div className="sectitle"><HardDrive size={17} /> {g.name}</div>
          <div className="col" style={{ gap: 2 }}>
            {g.items.map((i) => (
              <div key={i.key} className="row" style={{ padding: "9px 0", borderTop: "1px solid var(--line)" }}>
                <div className="grow">
                  <div style={{ fontWeight: 600 }}>{i.label}</div>
                  <div className="mono faint" style={{ overflow: "hidden", textOverflow: "ellipsis", whiteSpace: "nowrap" }} title={i.path}>{i.path}</div>
                </div>
                <div className="muted small" style={{ width: 130, textAlign: "right" }}>
                  {i.exists ? `${bytes(i.size)} · ${i.files} file${i.files > 1 ? "s" : ""}` : "empty"}
                </div>
                <button className="btn ghost sm icon" title="Show in folder" disabled={!i.exists} onClick={() => reveal(i.key)}><FolderSearch size={14} /></button>
                <button className="btn ghost sm icon danger" title={i.delete_note ? "Delete" : "Kept: needed by the project"}
                        style={{ visibility: i.delete_note ? "visible" : "hidden" }}
                        disabled={!i.exists || busy || working === i.key} onClick={() => remove(i)}><Trash2 size={14} /></button>
              </div>
            ))}
          </div>
        </div>
      ))}
    </div>
  );
}
