import { useEffect, useRef, useState } from "react";
import { Eye, EyeOff, ImagePlus, Loader2, Trash2 } from "lucide-react";
import { api, Overlay, OverlayFile, src } from "../api";
import { Field, Section, Slider, Toggle, useToast } from "./ui";

const MAX = 8;
const clamp = (v: number, lo: number, hi: number) => Math.min(hi, Math.max(lo, v));

/** Loads each overlay PNG once so the canvas and the handles know its real aspect ratio. */
export function useOverlayImages(overlays: Overlay[]) {
  const [images, setImages] = useState<Record<string, HTMLImageElement>>({});
  const files = overlays.map((o) => o.file).join(",");
  useEffect(() => {
    files.split(",").filter(Boolean).forEach((f) => {
      const im = new Image();
      im.onload = () => setImages((m) => (m[f] ? m : { ...m, [f]: im }));
      im.src = src.overlay(f);
    });
  }, [files]);
  return images;
}

type Change = (index: number, patch: Partial<Overlay>) => void;

/** Invisible layer over the 9:16 preview: drag a PNG to move it, drag the corner square to resize it. */
export function OverlayHandles({ overlays, images, selected, onSelect, onChange }: {
  overlays: Overlay[]; images: Record<string, HTMLImageElement>; selected: number;
  onSelect: (i: number) => void; onChange: Change;
}) {
  const layer = useRef<HTMLDivElement>(null);
  const drag = useRef<null | { i: number; mode: "move" | "size"; px: number; py: number; start: Overlay }>(null);

  const begin = (e: React.PointerEvent, i: number, mode: "move" | "size") => {
    e.preventDefault();
    e.stopPropagation();
    onSelect(i);
    drag.current = { i, mode, px: e.clientX, py: e.clientY, start: overlays[i] };
    layer.current!.setPointerCapture(e.pointerId);
  };
  const move = (e: React.PointerEvent) => {
    const d = drag.current;
    if (!d) return;
    const box = layer.current!.getBoundingClientRect();
    if (d.mode === "move") {
      let x = clamp(d.start.x + (e.clientX - d.px) / box.width, 0, 1);
      let y = clamp(d.start.y + (e.clientY - d.py) / box.height, 0, 1);
      if (Math.abs(x - 0.5) < 0.015) x = 0.5;      // snap to the centre line
      if (Math.abs(y - 0.5) < 0.008) y = 0.5;
      onChange(d.i, { x, y });
    } else {
      // the overlay is centred on (x, y): the pointer's distance from that centre is half the new width
      const half = Math.abs(e.clientX - (box.left + d.start.x * box.width));
      onChange(d.i, { width: clamp((half * 2) / box.width, 0.03, 2) });
    }
  };
  const end = () => { drag.current = null; };

  return (
    <div className="ovl-layer" ref={layer} onPointerMove={move} onPointerUp={end} onPointerCancel={end}>
      {overlays.map((o, i) => {
        const im = images[o.file];
        if (!o.enabled || !im) return null;
        const heightShare = (o.width * 1080 * (im.naturalHeight / im.naturalWidth)) / 1920;
        const on = i === selected;
        return (
          <div key={i} className={"ovl-box" + (on ? " on" : "")} onPointerDown={(e) => begin(e, i, "move")} title={o.name}
               style={{ left: `${(o.x - o.width / 2) * 100}%`, top: `${(o.y - heightShare / 2) * 100}%`,
                        width: `${o.width * 100}%`, height: `${heightShare * 100}%` }}>
            {on && ([["-7px", "-7px"], ["calc(100% - 7px)", "-7px"], ["-7px", "calc(100% - 7px)"], ["calc(100% - 7px)", "calc(100% - 7px)"]] as const)
              .map(([left, top], k) => (
                <span key={k} className="ovl-handle" onPointerDown={(e) => begin(e, i, "size")}
                      style={{ left, top, cursor: k === 0 || k === 3 ? "nwse-resize" : "nesw-resize" }} />
              ))}
          </div>
        );
      })}
    </div>
  );
}

export function OverlayPanel({ overlays, images, selected, onSelect, setOverlays }: {
  overlays: Overlay[]; images: Record<string, HTMLImageElement>; selected: number;
  onSelect: (i: number) => void; setOverlays: (fn: (list: Overlay[]) => Overlay[]) => void;
}) {
  const toast = useToast();
  const input = useRef<HTMLInputElement>(null);
  const [recent, setRecent] = useState<OverlayFile[]>([]);
  const [busy, setBusy] = useState(false);
  const [dragOver, setDragOver] = useState(false);

  useEffect(() => { api.overlays().then(setRecent).catch(() => {}); }, []);

  const add = (f: OverlayFile) => {
    if (overlays.length >= MAX) { toast(`Up to ${MAX} overlays per video`, "bad"); return; }
    // a 9:16 image is almost always a full-screen frame; anything else starts as a sticker near the top
    const fullScreen = Math.abs(f.width / f.height - 9 / 16) < 0.02;
    const o: Overlay = { file: f.file, name: f.name, x: 0.5, y: fullScreen ? 0.5 : 0.2, width: fullScreen ? 1 : 0.35,
                         opacity: 1, above_captions: false, enabled: true };
    setOverlays((l) => [...l, o]);
    onSelect(overlays.length);
  };

  const upload = async (files: FileList | null) => {
    const f = files?.[0];
    if (!f) return;
    if (f.type !== "image/png" && !f.name.toLowerCase().endsWith(".png")) { toast("Choose a PNG file", "bad"); return; }
    setBusy(true);
    try {
      const info = await api.uploadOverlay(f);
      setRecent((r) => [info, ...r.filter((x) => x.file !== info.file)]);
      add(info);
    } catch (e) { toast((e as Error).message, "bad"); } finally {
      setBusy(false);
      if (input.current) input.current.value = "";
    }
  };

  const cur = overlays[selected];
  const set = (patch: Partial<Overlay>) => setOverlays((l) => l.map((o, k) => (k === selected ? { ...o, ...patch } : o)));
  const unused = recent.filter((r) => !overlays.some((o) => o.file === r.file)).slice(0, 8);

  return (
    <Section icon={<ImagePlus size={18} />} title="4 · Overlays (PNG)"
             aside={<button className="btn sm" disabled={busy} onClick={() => input.current?.click()}>
               {busy ? <Loader2 size={14} className="spin" /> : <ImagePlus size={14} />} Add PNG
             </button>}>
      <input ref={input} type="file" accept="image/png,.png" style={{ display: "none" }} onChange={(e) => upload(e.target.files)} />

      <div onDragOver={(e) => { e.preventDefault(); setDragOver(true); }} onDragLeave={() => setDragOver(false)}
           onDrop={(e) => { e.preventDefault(); setDragOver(false); upload(e.dataTransfer.files); }}
           onClick={() => input.current?.click()}
           style={{ border: `1.5px dashed ${dragOver ? "var(--accent)" : "var(--line-2)"}`, borderRadius: 12, padding: 14,
                    textAlign: "center", cursor: "pointer", color: "var(--muted)" }}>
        Drop a PNG here or click to choose: logo, frame or sticker. Transparency is kept.
      </div>

      {overlays.length > 0 && (
        <div className="row wrap">
          {overlays.map((o, i) => (
            <img key={i} className={"ovl-thumb" + (i === selected ? " on" : "")} src={src.overlay(o.file)} alt={o.name} title={o.name}
                 onClick={() => onSelect(i)} style={{ opacity: o.enabled ? 1 : 0.35 }} />
          ))}
        </div>
      )}

      {cur && (
        <>
          <div className="row sp">
            <span className="small muted" style={{ overflow: "hidden", textOverflow: "ellipsis" }}>
              {cur.name}{images[cur.file] ? ` · ${images[cur.file].naturalWidth}×${images[cur.file].naturalHeight}` : ""}
            </span>
            <div className="row">
              <button className="btn ghost sm" onClick={() => set({ x: 0.5, y: 0.5 })}>Center</button>
              <button className="btn ghost sm" onClick={() => set({ x: 0.5, y: 0.5, width: 1 })}>Full width</button>
              <button className="btn ghost sm icon" title={cur.enabled ? "Hide" : "Show"} onClick={() => set({ enabled: !cur.enabled })}>
                {cur.enabled ? <Eye size={14} /> : <EyeOff size={14} />}
              </button>
              <button className="btn ghost sm icon danger" title="Remove from this video"
                      onClick={() => { setOverlays((l) => l.filter((_, k) => k !== selected)); onSelect(Math.max(0, selected - 1)); }}>
                <Trash2 size={14} />
              </button>
            </div>
          </div>
          <div className="grid2">
            <Field label="Size"><Slider value={cur.width} min={0.03} max={2} step={0.01} onChange={(v) => set({ width: v })} fmt={(v) => `${Math.round(v * 100)}%`} /></Field>
            <Field label="Opacity"><Slider value={cur.opacity} min={0.05} max={1} step={0.05} onChange={(v) => set({ opacity: v })} fmt={(v) => `${Math.round(v * 100)}%`} /></Field>
            <Field label="Horizontal position"><Slider value={cur.x} min={0} max={1} step={0.005} onChange={(v) => set({ x: v })} fmt={(v) => `${Math.round(v * 100)}%`} /></Field>
            <Field label="Vertical position"><Slider value={cur.y} min={0} max={1} step={0.005} onChange={(v) => set({ y: v })} fmt={(v) => `${Math.round(v * 100)}%`} /></Field>
          </div>
          <Toggle on={cur.above_captions} onChange={(v) => set({ above_captions: v })} label="Draw above captions"
                  hint="Off keeps captions readable over frames and big graphics" />
          <span className="hint small faint">You can also drag it on the preview, and drag a corner square to resize.</span>
        </>
      )}

      {unused.length > 0 && (
        <div className="field">
          <label>Used before</label>
          <div className="row wrap">
            {unused.map((r) => <img key={r.file} className="ovl-thumb" src={src.overlay(r.file)} alt={r.name} title={`Add ${r.name}`} onClick={() => add(r)} />)}
          </div>
        </div>
      )}
    </Section>
  );
}
