import { useEffect, useState } from "react";

/** h:mm:ss (or m:ss), with hundredths only when there are some: 1:27:50 or 1:27:50.25 */
export const stamp = (t: number) => {
  const h = Math.floor(t / 3600), m = Math.floor((t % 3600) / 60), sec = +(t % 60).toFixed(2);
  const ss = (sec < 10 ? "0" : "") + sec;
  return h > 0 ? `${h}:${String(m).padStart(2, "0")}:${ss}` : `${m}:${ss}`;
};

/** "1:27:50", "87:50.5" or plain seconds "5270.5" -> seconds, or NaN */
export const parseStamp = (text: string) => {
  const parts = text.trim().split(":");
  if (parts.length > 3 || parts.some((x) => !/^\d+(\.\d+)?$/.test(x.trim()))) return NaN;
  return parts.reduce((total, x) => total * 60 + parseFloat(x), 0);
};

/** A time you can type. Applied on Enter or when you click away; a bad value goes back to the old one. */
export function TimeBox({ value, onCommit }: { value: number; onCommit: (seconds: number) => void }) {
  const [draft, setDraft] = useState(stamp(value));
  useEffect(() => setDraft(stamp(value)), [value]);
  const commit = () => {
    const t = parseStamp(draft);
    if (Number.isFinite(t)) onCommit(t);
    else setDraft(stamp(value));
  };
  return (
    <input className="input mono" style={{ width: 118, textAlign: "center" }} value={draft} spellCheck={false}
           title="Type a time like 1:27:50.5 (or seconds), then press Enter"
           onChange={(e) => setDraft(e.target.value)} onBlur={commit}
           onKeyDown={(e) => { if (e.key === "Enter") (e.target as HTMLInputElement).blur(); if (e.key === "Escape") setDraft(stamp(value)); }} />
  );
}
