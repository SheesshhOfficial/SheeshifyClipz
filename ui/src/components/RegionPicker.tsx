import { useRef, useState } from "react";
import { Region } from "../api";

type Target = "facecam" | "gameplay";

/** Draw / drag / resize the facecam and gameplay rectangles on a real frame of the video. */
export default function RegionPicker({ image, facecam, gameplay, target, onChange }: {
  image: string; facecam: Region | null; gameplay: Region | null; target: Target;
  onChange: (t: Target, r: Region | null) => void;
}) {
  const box = useRef<HTMLDivElement>(null);
  const [drag, setDrag] = useState<null | { mode: "draw" | "move" | "resize"; t: Target; sx: number; sy: number; orig: Region; corner?: string }>(null);

  const pt = (e: React.PointerEvent) => {
    const r = box.current!.getBoundingClientRect();
    return { x: Math.min(1, Math.max(0, (e.clientX - r.left) / r.width)), y: Math.min(1, Math.max(0, (e.clientY - r.top) / r.height)) };
  };
  const clamp = (r: Region): Region => {
    const w = Math.min(1, Math.max(0.03, r.w)), h = Math.min(1, Math.max(0.03, r.h));
    return { x: Math.min(1 - w, Math.max(0, r.x)), y: Math.min(1 - h, Math.max(0, r.y)), w, h };
  };

  const down = (e: React.PointerEvent) => {
    const p = pt(e);
    (e.currentTarget as HTMLElement).setPointerCapture(e.pointerId);
    const cur = target === "facecam" ? facecam : gameplay;
    // moving an existing rect when the pointer is inside it, otherwise draw a new one
    if (cur && p.x >= cur.x && p.x <= cur.x + cur.w && p.y >= cur.y && p.y <= cur.y + cur.h) {
      setDrag({ mode: "move", t: target, sx: p.x, sy: p.y, orig: cur });
    } else {
      setDrag({ mode: "draw", t: target, sx: p.x, sy: p.y, orig: { x: p.x, y: p.y, w: 0.001, h: 0.001 } });
    }
  };
  const startResize = (e: React.PointerEvent, t: Target, r: Region, corner: string) => {
    e.stopPropagation();
    (box.current as HTMLElement).setPointerCapture(e.pointerId);
    const p = pt(e);
    setDrag({ mode: "resize", t, sx: p.x, sy: p.y, orig: r, corner });
  };
  const move = (e: React.PointerEvent) => {
    if (!drag) return;
    const p = pt(e);
    if (drag.mode === "draw") {
      const x = Math.min(drag.sx, p.x), y = Math.min(drag.sy, p.y);
      onChange(drag.t, clamp({ x, y, w: Math.abs(p.x - drag.sx), h: Math.abs(p.y - drag.sy) }));
    } else if (drag.mode === "move") {
      onChange(drag.t, clamp({ ...drag.orig, x: drag.orig.x + (p.x - drag.sx), y: drag.orig.y + (p.y - drag.sy) }));
    } else {
      const o = drag.orig;
      let { x, y, w, h } = o;
      const dx = p.x - drag.sx, dy = p.y - drag.sy;
      if (drag.corner!.includes("e")) w = o.w + dx;
      if (drag.corner!.includes("s")) h = o.h + dy;
      if (drag.corner!.includes("w")) { x = o.x + dx; w = o.w - dx; }
      if (drag.corner!.includes("n")) { y = o.y + dy; h = o.h - dy; }
      onChange(drag.t, clamp({ x, y, w, h }));
    }
  };
  const up = () => {
    if (drag?.mode === "draw") {
      const r = drag.t === "facecam" ? facecam : gameplay;
      if (r && (r.w < 0.02 || r.h < 0.02)) onChange(drag.t, drag.orig.w > 0.01 ? drag.orig : null);
    }
    setDrag(null);
  };

  const rect = (t: Target, r: Region | null, cls: string, label: string) => {
    if (!r) return null;
    const corners = ["nw", "ne", "sw", "se"];
    return (
      <div className={"rect " + cls} style={{ left: `${r.x * 100}%`, top: `${r.y * 100}%`, width: `${r.w * 100}%`, height: `${r.h * 100}%`, pointerEvents: "none" }}>
        <span className="tag">{label}</span>
        {t === target && corners.map((c) => (
          <span key={c} className="handle" onPointerDown={(e) => startResize(e, t, r, c)}
                style={{ pointerEvents: "auto", cursor: c === "nw" || c === "se" ? "nwse-resize" : "nesw-resize",
                  left: c.includes("w") ? -7 : undefined, right: c.includes("e") ? -7 : undefined,
                  top: c.includes("n") ? -7 : undefined, bottom: c.includes("s") ? -7 : undefined }} />
        ))}
      </div>
    );
  };

  return (
    <div className="framebox" ref={box} onPointerDown={down} onPointerMove={move} onPointerUp={up} onPointerCancel={up}>
      <img src={image} alt="video frame" draggable={false} />
      {rect("gameplay", gameplay, "g", "Gameplay area")}
      {rect("facecam", facecam, "f", "Facecam")}
    </div>
  );
}
