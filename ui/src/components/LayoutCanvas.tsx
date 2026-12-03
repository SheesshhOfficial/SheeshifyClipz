import { useEffect, useRef } from "react";
import { CaptionCfg, Meta, Overlay, Plan, src as srcUrl } from "../api";

type Source = HTMLImageElement | HTMLVideoElement | null;

const loaded = new Set<string>();
export async function ensureFont(meta: Meta | null, key: string | null | undefined) {
  if (!meta || !key) return;
  const f = meta.fonts.find((x) => x.key === key);
  if (!f || loaded.has(f.family)) return;
  loaded.add(f.family);
  try {
    const face = new FontFace(f.family, `url(${srcUrl.font(f.file)})`);
    await face.load();
    document.fonts.add(face);
  } catch { /* preview falls back to a system font */ }
}

/** Draws the layout plan exactly like the ffmpeg render does: background, panels, then a caption sample. */
export default function LayoutCanvas({ plan, source, caption, meta, sample = "THIS IS HOW CAPTIONS LOOK", hook, scale = 0.4, redrawKey, playing, overlays, images }: {
  plan: Plan | null; source: Source; caption?: CaptionCfg; meta?: Meta | null; sample?: string; hook?: string;
  scale?: number; redrawKey?: unknown; playing?: boolean;
  overlays?: Overlay[]; images?: Record<string, HTMLImageElement>;
}) {
  const ref = useRef<HTMLCanvasElement>(null);

  useEffect(() => {
    const cv = ref.current;
    if (!cv || !plan || !source) return;
    const [CW, CH] = plan.canvas;
    cv.width = Math.round(CW * scale);
    cv.height = Math.round(CH * scale);
    let raf = 0;
    let alive = true;

    const style = caption && meta ? meta.caption_styles[caption.style] : null;
    const fontKey = caption?.font ?? style?.font;
    ensureFont(meta ?? null, fontKey);

    const draw = () => {
      if (!alive) return;
      const ctx = cv.getContext("2d");
      if (!ctx) return;
      const s = scale;
      ctx.clearRect(0, 0, cv.width, cv.height);
      ctx.fillStyle = "#0b0b12";
      ctx.fillRect(0, 0, cv.width, cv.height);
      const ready = source instanceof HTMLImageElement ? source.complete && source.naturalWidth > 0 : source.readyState >= 2;
      if (ready) {
        const bg = plan.background;
        if (bg && bg.kind === "blur") {
          const [x, y, w, h] = bg.src;
          const k = Math.max(cv.width / w, cv.height / h);
          const dw = w * k, dh = h * k;
          ctx.save();
          ctx.filter = `blur(${Math.max(6, 22 * s * 2)}px) brightness(0.85) saturate(1.15)`;
          ctx.drawImage(source, x, y, w, h, (cv.width - dw) / 2 - 20, (cv.height - dh) / 2 - 20, dw + 40, dh + 40);
          ctx.restore();
        } else if (bg && bg.kind === "solid") {
          ctx.fillStyle = bg.color;
          ctx.fillRect(0, 0, cv.width, cv.height);
        }
        for (const p of plan.panels) {
          const [sx, sy, sw, sh] = p.src;
          const [dx, dy, dw, dh] = p.dst;
          const b = p.border ?? 0;
          if (b) { ctx.fillStyle = "#fff"; ctx.fillRect((dx - b) * s, (dy - b) * s, (dw + 2 * b) * s, (dh + 2 * b) * s); }
          ctx.drawImage(source, sx, sy, sw, sh, dx * s, dy * s, dw * s, dh * s);
        }
      }
      // overlay PNGs, same placement formula as the render (centre x/y, width share of the canvas)
      const drawOverlays = (above: boolean) => {
        for (const o of overlays ?? []) {
          const im = images?.[o.file];
          if (!o.enabled || o.above_captions !== above || !im) continue;
          const w = o.width * cv.width;
          const h = (w * im.naturalHeight) / im.naturalWidth;
          ctx.globalAlpha = o.opacity;
          ctx.drawImage(im, o.x * cv.width - w / 2, o.y * cv.height - h / 2, w, h);
          ctx.globalAlpha = 1;
        }
      };
      drawOverlays(false);
      // caption sample
      if (caption?.enabled && style) {
        const fam = meta?.fonts.find((f) => f.key === fontKey)?.family ?? "Impact";
        const size = (caption.size ?? style.size) * s;
        const y = (caption.pos_y ?? style.pos_y) * cv.height;
        const upper = caption.uppercase ?? style.uppercase;
        const words = sample.split(" ").slice(0, caption.words_per_line ?? style.words).map((w) => (upper ? w.toUpperCase() : w));
        ctx.font = `${size}px "${fam}", Impact, sans-serif`;
        ctx.textBaseline = "middle";
        const widths = words.map((w) => ctx.measureText(w + " ").width);
        let x = (cv.width - widths.reduce((a, b) => a + b, 0)) / 2;
        const active = Math.min(1, words.length - 1);
        words.forEach((w, i) => {
          const isA = i === active;
          const stroke = (caption.stroke ?? style.stroke) * s;
          if (isA && (caption.box ?? style.box)) {
            ctx.fillStyle = caption.highlight ?? style.box_color;
            const pad = 8 * s;
            roundRect(ctx, x - pad, y - size * 0.62, widths[i] - ctx.measureText(" ").width + pad * 2, size * 1.2, 10 * s);
            ctx.fill();
          }
          ctx.lineJoin = "round";
          ctx.lineWidth = Math.max(1, stroke * 1.6);
          ctx.strokeStyle = style.outline_color ?? "#000";
          if (stroke > 0 && !(isA && (caption.box ?? style.box))) ctx.strokeText(w, x, y);
          ctx.fillStyle = isA ? (caption.highlight ?? style.highlight) : (caption.color ?? style.color);
          ctx.fillText(w, x, y);
          x += widths[i];
        });
      }
      if (hook) {
        ctx.font = `${70 * s}px "${meta?.fonts[0]?.family ?? "Impact"}", Impact, sans-serif`;
        ctx.textAlign = "center";
        ctx.fillStyle = "#fff";
        ctx.fillText(hook.toUpperCase(), cv.width / 2, cv.height * 0.1);
        ctx.textAlign = "start";
      }
      drawOverlays(true);
      if (playing) raf = requestAnimationFrame(draw);
    };
    draw();
    // images/videos may finish decoding after the first draw
    const t = setTimeout(draw, 120);
    const t2 = setTimeout(draw, 500);
    return () => { alive = false; cancelAnimationFrame(raf); clearTimeout(t); clearTimeout(t2); };
  }, [plan, source, caption, meta, sample, hook, scale, redrawKey, playing, overlays, images]);

  return <canvas ref={ref} style={{ width: "100%", height: "100%", display: "block" }} />;
}

function roundRect(ctx: CanvasRenderingContext2D, x: number, y: number, w: number, h: number, r: number) {
  ctx.beginPath();
  ctx.moveTo(x + r, y);
  ctx.arcTo(x + w, y, x + w, y + h, r);
  ctx.arcTo(x + w, y + h, x, y + h, r);
  ctx.arcTo(x, y + h, x, y, r);
  ctx.arcTo(x, y, x + w, y, r);
  ctx.closePath();
}
