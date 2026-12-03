import { ReactNode, createContext, useCallback, useContext, useState } from "react";
import { Check } from "lucide-react";
import type { QueueInfo } from "../api";

export function Toggle({ on, onChange, label, hint }: { on: boolean; onChange: (v: boolean) => void; label?: ReactNode; hint?: string }) {
  return (
    <div className={"toggle" + (on ? " on" : "")} onClick={() => onChange(!on)} role="switch" aria-checked={on} tabIndex={0}
         onKeyDown={(e) => (e.key === " " || e.key === "Enter") && (e.preventDefault(), onChange(!on))}>
      <span className="track" />
      {label && <span>{label}{hint && <span className="faint small" style={{ display: "block" }}>{hint}</span>}</span>}
    </div>
  );
}

export function Seg<T extends string | number>({ value, options, onChange }: {
  value: T; options: { value: T; label: ReactNode }[]; onChange: (v: T) => void;
}) {
  return (
    <div className="seg">
      {options.map((o) => (
        <button key={String(o.value)} className={o.value === value ? "on" : ""} onClick={() => onChange(o.value)}>{o.label}</button>
      ))}
    </div>
  );
}

export function Slider({ value, min, max, step = 0.01, onChange, fmt }: {
  value: number; min: number; max: number; step?: number; onChange: (v: number) => void; fmt?: (v: number) => string;
}) {
  return (
    <div className="slider">
      <input type="range" min={min} max={max} step={step} value={value} onChange={(e) => onChange(parseFloat(e.target.value))} />
      <span className="val">{fmt ? fmt(value) : value}</span>
    </div>
  );
}

export function Field({ label, hint, children }: { label: string; hint?: string; children: ReactNode }) {
  return (
    <div className="field">
      <label>{label}</label>
      {children}
      {hint && <span className="hint">{hint}</span>}
    </div>
  );
}

export function Color({ value, onChange }: { value: string; onChange: (v: string) => void }) {
  return (
    <label style={{ display: "inline-flex", alignItems: "center", gap: 8, cursor: "pointer" }}>
      <input type="color" value={value} onChange={(e) => onChange(e.target.value)}
             style={{ width: 34, height: 28, border: "1px solid var(--line-2)", borderRadius: 8, background: "none", padding: 0 }} />
      <span className="mono muted">{value.toUpperCase()}</span>
    </label>
  );
}

export function Section({ icon, title, children, aside }: { icon?: ReactNode; title: string; children: ReactNode; aside?: ReactNode }) {
  return (
    <div className="card">
      <div className="sectitle">{icon}<span className="grow">{title}</span>{aside}</div>
      <div className="col">{children}</div>
    </div>
  );
}

// ---- toasts
type T = { id: number; msg: string; kind: "ok" | "bad" | "info" };
const Ctx = createContext<(msg: string, kind?: T["kind"]) => void>(() => {});
export const useToast = () => useContext(Ctx);

export function ToastProvider({ children }: { children: ReactNode }) {
  const [items, setItems] = useState<T[]>([]);
  const push = useCallback((msg: string, kind: T["kind"] = "info") => {
    const id = Date.now() + Math.random();
    setItems((s) => [...s, { id, msg, kind }]);
    setTimeout(() => setItems((s) => s.filter((x) => x.id !== id)), kind === "bad" ? 7000 : 3500);
  }, []);
  return (
    <Ctx.Provider value={push}>
      {children}
      <div className="toast-wrap">
        {items.map((t) => (
          <div key={t.id} className={"toast " + t.kind}>
            <div className="row">{t.kind === "ok" && <Check size={16} color="var(--ok)" />}<span>{t.msg}</span></div>
          </div>
        ))}
      </div>
    </Ctx.Provider>
  );
}

export function statusChip(status: string, queue?: QueueInfo | null): { cls: string; label: string } {
  if (status === "queued" && queue) {
    // downloads and processing wait in separate queues: say which one
    if (queue.lane === "download") return { cls: "warn", label: "Waiting to download" };
    if (queue.lane === "live") return { cls: "warn", label: "Waiting to record" };
    return { cls: "accent", label: `Waiting to ${queue.next}` };
  }
  switch (status) {
    case "done": return { cls: "ok", label: "Done" };
    case "downloaded": return { cls: "ok", label: "Downloaded" };
    case "error": return { cls: "bad", label: "Failed" };
    case "cancelled": return { cls: "warn", label: "Cancelled" };
    case "awaiting_setup": return { cls: "accent", label: "Needs setup" };
    case "queued": return { cls: "", label: "Queued" };
    case "downloading": return { cls: "info", label: "Downloading" };
    case "preparing": return { cls: "info", label: "Preparing" };
    case "transcribing": return { cls: "info", label: "Transcribing" };
    case "ranking": return { cls: "info", label: "Finding clips" };
    case "rendering": return { cls: "info", label: "Rendering" };
    case "packaging": return { cls: "info", label: "Packaging" };
    default: return { cls: "", label: status };
  }
}

export function queueText(q: QueueInfo): string {
  const n = q.position;
  const suffix = n % 100 >= 11 && n % 100 <= 13 ? "th" : (["th", "st", "nd", "rd"][n % 10] ?? "th");
  const name = q.lane === "process" ? "processing" : q.lane === "live" ? "recording" : "download";
  return `${n === 1 ? "Next" : `${n}${suffix}`} in the ${name} queue`;
}

export const ACTIVE = ["queued", "downloading", "preparing", "transcribing", "ranking", "rendering", "packaging"];
