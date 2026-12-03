import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { Captions, Check, Crosshair, Eye, Layers, Loader2, Play, ScanFace, Scissors, Sparkles, Wand2, Zap, RefreshCw, Type } from "lucide-react";
import { api, CaptionCfg, LayoutCfg, LayoutKind, Meta, Overlay, Plan, Project, Region, Setup as SetupT, src } from "../api";
import LayoutCanvas from "../components/LayoutCanvas";
import RegionPicker from "../components/RegionPicker";
import { OverlayHandles, OverlayPanel, useOverlayImages } from "../components/Overlays";
import { Color, Field, Section, Seg, Slider, Toggle, useToast } from "../components/ui";

type Box = [string, number, number, number, number]; // class, left%, top%, width%, height%
const LAYOUTS: { kind: LayoutKind; title: string; desc: string; ico: Box[] }[] = [
  { kind: "facecam_top", title: "Facecam top", desc: "Cam above gameplay", ico: [["f", 0, 0, 100, 32], ["g", 0, 33, 100, 67]] },
  { kind: "facecam_bottom", title: "Facecam bottom", desc: "Gameplay above cam", ico: [["g", 0, 0, 100, 67], ["f", 0, 68, 100, 32]] },
  { kind: "pip", title: "Picture in picture", desc: "Small cam overlay", ico: [["g", 0, 0, 100, 100], ["f", 52, 6, 42, 20]] },
  { kind: "blur_fit", title: "Blur fit", desc: "Full frame, blurred bars", ico: [["g", 0, 36, 100, 28]] },
  { kind: "fill", title: "Fill", desc: "Crop whole frame", ico: [["g", 0, 0, 100, 100]] },
  { kind: "gameplay_only", title: "Gameplay only", desc: "Crop gameplay area", ico: [["g", 14, 0, 72, 100]] },
];

function LayoutIcon({ ico }: { ico: Box[] }) {
  return (
    <span className="layout-ico">
      {ico.map(([c, l, t, w, h], i) => (
        <i key={i} className={c} style={{ left: `${l}%`, top: `${t}%`, width: `${w}%`, height: `${h}%`, right: "auto", borderRadius: 2 }} />
      ))}
    </span>
  );
}

export default function Setup({ project, meta, onProject }: { project: Project; meta: Meta | null; onProject: () => void }) {
  const toast = useToast();
  const [setup, setSetup] = useState<SetupT>(project.setup);
  const [frames, setFrames] = useState<string[]>([]);
  const [frameIdx, setFrameIdx] = useState(2);
  const [img, setImg] = useState<HTMLImageElement | null>(null);
  const [target, setTarget] = useState<"facecam" | "gameplay">("facecam");
  const [plan, setPlan] = useState<Plan | null>(null);
  const [exact, setExact] = useState<string | null>(null);
  const [exactBusy, setExactBusy] = useState(false);
  const [detecting, setDetecting] = useState(false);
  const [providers, setProviders] = useState<Record<string, boolean>>({});
  const [selected, setSelected] = useState(0);
  const lastEdit = useRef(0);
  const saveTimer = useRef<ReturnType<typeof setTimeout> | undefined>(undefined);

  const hasSource = !!project.source;
  const busy = project.busy || ["downloading", "preparing", "ranking", "rendering", "packaging"].includes(project.status);

  // adopt server-side changes (e.g. facecam found by auto-detect) unless the user is editing
  useEffect(() => {
    if (Date.now() - lastEdit.current > 2500 && JSON.stringify(project.setup) !== JSON.stringify(setup)) setSetup(project.setup);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [project.setup]);

  useEffect(() => {
    api.settings().then((s) => setProviders(Object.fromEntries(Object.entries(s.providers).map(([k, v]) => [k, v.has_key || k === "ollama"])))).catch(() => {});
  }, []);

  useEffect(() => {
    if (!hasSource) return;
    api.frames(project.id).then((f) => setFrames(f.urls)).catch(() => {});
  }, [project.id, hasSource, project.status === "preparing"]);

  useEffect(() => {
    if (!frames.length) { setImg(null); return; }
    const i = new Image();
    i.src = frames[Math.min(frameIdx, frames.length - 1)];
    i.onload = () => setImg(i);
  }, [frames, frameIdx]);

  const patch = useCallback((fn: (s: SetupT) => SetupT) => {
    setExact(null);
    setSetup((prev) => {
      const next = fn(prev);
      lastEdit.current = Date.now();
      clearTimeout(saveTimer.current);
      saveTimer.current = setTimeout(() => { api.putSetup(project.id, next).catch((e) => toast(e.message, "bad")); }, 450);
      return next;
    });
  }, [project.id, toast]);

  const L = (p: Partial<LayoutCfg>) => patch((s) => ({ ...s, layout: { ...s.layout, ...p } }));
  const C = (p: Partial<CaptionCfg>) => patch((s) => ({ ...s, caption: { ...s.caption, ...p } }));
  const H = (p: Partial<SetupT["hook"]>) => patch((s) => ({ ...s, hook: { ...s.hook, ...p } }));
  const X = (p: Partial<SetupT["extras"]>) => patch((s) => ({ ...s, extras: { ...s.extras, ...p } }));
  const A = (p: Partial<SetupT["ai"]>) => patch((s) => ({ ...s, ai: { ...s.ai, ...p } }));

  // live layout plan from the engine (single source of truth for preview + render)
  useEffect(() => {
    if (!hasSource) return;
    const t = setTimeout(() => api.plan(project.id, setup.layout).then(setPlan).catch(() => {}), 60);
    return () => clearTimeout(t);
  }, [setup.layout, hasSource, project.id]);

  const overlayList = useMemo<Overlay[]>(() => setup.overlays ?? [], [setup.overlays]);
  const images = useOverlayImages(overlayList);
  const setOverlays = (fn: (list: Overlay[]) => Overlay[]) => patch((s) => ({ ...s, overlays: fn(s.overlays ?? []) }));

  const custom = setup.custom ?? { title_suffix: "", description_suffix: "", for_new_videos: true };
  const U = (p: Partial<typeof custom>) => patch((s) => ({ ...s, custom: { ...custom, ...(s.custom ?? {}), ...p } }));
  const sampleTitle = project.clips[0]?.title ?? "Your clip title";
  const tooLong = custom.title_suffix.trim() !== "" && sampleTitle.length + custom.title_suffix.trim().length + 1 > 100;

  const style = meta?.caption_styles[setup.caption.style];
  const frameTime = project.duration * (0.08 + 0.84 * (frameIdx / Math.max(1, (frames.length || 5) - 1)));

  const showExact = async () => {
    setExactBusy(true);
    try {
      const blob = await api.preview(project.id, { layout: setup.layout, caption: setup.caption, t: frameTime, overlays: overlayList });
      setExact(URL.createObjectURL(blob));
    } catch (e) { toast((e as Error).message, "bad"); } finally { setExactBusy(false); }
  };

  const detect = async () => {
    setDetecting(true);
    try {
      const d = await api.detectFacecam(project.id);
      if (d.found && d.region) {
        L({ facecam: d.region, kind: setup.layout.kind === "gameplay_only" || setup.layout.kind === "fill" || setup.layout.kind === "blur_fit" ? "facecam_top" : setup.layout.kind });
        toast(`Facecam found (${Math.round((d.confidence ?? 0) * 100)}% sure). Adjust the pink box if needed.`, "ok");
      } else toast(`No facecam found${d.reason ? ": " + d.reason : ""}. Draw it on the frame.`, "info");
    } catch (e) { toast((e as Error).message, "bad"); } finally { setDetecting(false); }
  };

  const lay = setup.layout;
  const usesFacecam = ["facecam_top", "facecam_bottom", "pip"].includes(lay.kind);
  const fonts = meta?.fonts ?? [];
  const styleKeys = useMemo(() => Object.keys(meta?.caption_styles ?? {}), [meta]);
  const hasClips = project.clips.length > 0;

  const confirm = async (restyle: boolean) => {
    clearTimeout(saveTimer.current);
    try {
      await api.putSetup(project.id, setup);
      await api.confirm(project.id, restyle);
      toast(restyle ? "Re-rendering clips with the new look" : "Finding clips…", "ok");
      onProject();
    } catch (e) { toast((e as Error).message, "bad"); }
  };

  if (!hasSource) {
    return (
      <div className="card empty">
        <Loader2 size={30} className="spin" color="var(--accent)" />
        <h2>{project.status === "error" ? "Download failed" : "Downloading your video…"}</h2>
        <p>{project.status === "error" ? project.error : project.message}</p>
        <p className="small faint">Setup opens as soon as the first frames are ready. Your language is already selected, so transcription starts right after.</p>
      </div>
    );
  }

  return (
    <div className="setup">
      {/* ---------- left: live preview ---------- */}
      <div className="stick col">
        <div className="card" style={{ padding: 14 }}>
          <div className="row sp" style={{ marginBottom: 10 }}>
            <span className="lbl">Live 9:16 preview</span>
            <Seg value={exact ? "exact" : "live"} onChange={(v) => (v === "exact" ? showExact() : setExact(null))}
                 options={[{ value: "live", label: "Live" }, { value: "exact", label: exactBusy ? "…" : "Exact" }]} />
          </div>
          <div className="phone">
            {exact ? <img src={exact} alt="exact preview" /> : (
              <>
                <LayoutCanvas plan={plan} source={img} caption={setup.caption} meta={meta} overlays={overlayList} images={images} />
                <OverlayHandles overlays={overlayList} images={images} selected={selected} onSelect={setSelected}
                                onChange={(i, p) => setOverlays((l) => l.map((o, k) => (k === i ? { ...o, ...p } : o)))} />
              </>
            )}
          </div>
          <div className="row" style={{ marginTop: 12, gap: 6 }}>
            {frames.map((f, i) => (
              <img key={f} src={f} alt="" onClick={() => { setFrameIdx(i); setExact(null); }}
                   style={{ width: "19%", aspectRatio: "16/9", objectFit: "cover", borderRadius: 7, cursor: "pointer",
                     outline: i === frameIdx ? "2px solid var(--accent)" : "1px solid var(--line)", opacity: i === frameIdx ? 1 : 0.6 }} />
            ))}
          </div>
          <div className="small faint" style={{ marginTop: 8 }}>
            Live view mirrors the render geometry. "Exact" renders the real frame with fonts and captions through the same engine used for export.
          </div>
        </div>
      </div>

      {/* ---------- right: controls ---------- */}
      <div className="col">
        <Section icon={<Crosshair size={18} />} title="1 · Mark your video"
                 aside={<div className="row"><button className="btn sm" onClick={detect} disabled={detecting}>{detecting ? <Loader2 size={14} className="spin" /> : <ScanFace size={14} />} Auto-detect facecam</button></div>}>
          <div className="row wrap sp">
            <Seg value={target} onChange={setTarget}
                 options={[{ value: "facecam", label: <span style={{ color: "var(--accent-2)" }}>● Facecam</span> }, { value: "gameplay", label: <span style={{ color: "#5cc8ff" }}>● Gameplay area</span> }]} />
            <div className="row">
              <button className="btn ghost sm" onClick={() => L({ facecam: null })} disabled={!lay.facecam}>No facecam</button>
              <button className="btn ghost sm" onClick={() => L({ gameplay: null })} disabled={!lay.gameplay}>Gameplay = full frame</button>
            </div>
          </div>
          {img ? (
            <RegionPicker image={frames[Math.min(frameIdx, frames.length - 1)]} facecam={lay.facecam as Region | null} gameplay={lay.gameplay as Region | null}
                          target={target} onChange={(t, r) => L({ [t]: r } as Partial<LayoutCfg>)} />
          ) : <div className="sk" style={{ aspectRatio: "16/9" }} />}
          <span className="hint small faint">Drag on the frame to draw the selected area. Drag inside to move it; drag the white corners to resize.
            {project.facecam_detection?.found ? ` Facecam was auto-detected (${Math.round((project.facecam_detection.confidence ?? 0) * 100)}%).` : ""}</span>
        </Section>

        <Section icon={<Layers size={18} />} title="2 · Layout">
          <div className="choice-grid">
            {LAYOUTS.map((l) => (
              <button key={l.kind} className={"choice" + (lay.kind === l.kind ? " on" : "")} onClick={() => L({ kind: l.kind })}>
                <LayoutIcon ico={l.ico} />
                <div className="t">{l.title}</div><div className="d">{l.desc}</div>
              </button>
            ))}
          </div>
          {usesFacecam && !lay.facecam && <div className="chip warn">Draw the facecam above, or this layout falls back to gameplay only.</div>}
          <div className="grid2">
            {(lay.kind === "facecam_top" || lay.kind === "facecam_bottom") && (
              <Field label="Facecam height"><Slider value={lay.facecam_share} min={0.15} max={0.5} onChange={(v) => L({ facecam_share: v })} fmt={(v) => `${Math.round(v * 100)}%`} /></Field>
            )}
            {lay.kind === "pip" && (
              <>
                <Field label="Cam size"><Slider value={lay.pip_scale} min={0.2} max={0.6} onChange={(v) => L({ pip_scale: v })} fmt={(v) => `${Math.round(v * 100)}%`} /></Field>
                <Field label="Cam corner">
                  <select className="select" value={lay.pip_corner} onChange={(e) => L({ pip_corner: e.target.value as LayoutCfg["pip_corner"] })}>
                    <option value="top_right">Top right</option><option value="top_left">Top left</option>
                    <option value="bottom_right">Bottom right</option><option value="bottom_left">Bottom left</option>
                  </select>
                </Field>
              </>
            )}
            {usesFacecam && lay.kind !== "pip" && (
              <>
                <Field label="Cam crop · horizontal"><Slider value={lay.facecam_focus_x} min={0} max={1} onChange={(v) => L({ facecam_focus_x: v })} fmt={(v) => `${Math.round(v * 100)}`} /></Field>
                <Field label="Cam crop · vertical"><Slider value={lay.facecam_focus_y} min={0} max={1} onChange={(v) => L({ facecam_focus_y: v })} fmt={(v) => `${Math.round(v * 100)}`} /></Field>
              </>
            )}
            {lay.kind !== "blur_fit" && (
              <>
                <Field label="Gameplay crop">
                  <Seg value={lay.gameplay_fit} onChange={(v) => L({ gameplay_fit: v })} options={[{ value: "cover", label: "Fill panel" }, { value: "contain", label: "Fit whole" }]} />
                </Field>
                <Field label="Gameplay zoom"><Slider value={lay.gameplay_zoom} min={1} max={2.5} onChange={(v) => L({ gameplay_zoom: v })} fmt={(v) => `${v.toFixed(2)}×`} /></Field>
                <Field label="Gameplay focus · horizontal" hint="Slide to keep the action in frame"><Slider value={lay.gameplay_focus_x} min={0} max={1} onChange={(v) => L({ gameplay_focus_x: v })} fmt={(v) => `${Math.round(v * 100)}`} /></Field>
                <Field label="Gameplay focus · vertical"><Slider value={lay.gameplay_focus_y} min={0} max={1} onChange={(v) => L({ gameplay_focus_y: v })} fmt={(v) => `${Math.round(v * 100)}`} /></Field>
              </>
            )}
            {(lay.gameplay_fit === "contain" || lay.kind === "blur_fit") && (
              <Field label="Background">
                <Seg value={lay.background} onChange={(v) => L({ background: v })} options={[{ value: "blur", label: "Blur" }, { value: "dark", label: "Dark" }, { value: "black", label: "Black" }]} />
              </Field>
            )}
            {(lay.kind === "facecam_top" || lay.kind === "facecam_bottom") && (
              <Field label="Gap between panels"><Slider value={lay.gap} min={0} max={40} step={2} onChange={(v) => L({ gap: v })} fmt={(v) => `${v}px`} /></Field>
            )}
          </div>
        </Section>

        <Section icon={<Captions size={18} />} title="3 · Captions" aside={<Toggle on={setup.caption.enabled} onChange={(v) => C({ enabled: v })} />}>
          {setup.caption.enabled && (
            <>
              <div className="choice-grid">
                {styleKeys.map((k) => {
                  const st = meta!.caption_styles[k];
                  return (
                    <button key={k} className={"choice" + (setup.caption.style === k ? " on" : "")}
                            onClick={() => C({ style: k, font: null, size: null, pos_y: null, color: null, highlight: null, stroke: null, uppercase: null, words_per_line: null, word_pop: null, box: null })}>
                      <div style={{ fontWeight: 800, fontSize: 17, letterSpacing: "0.02em", color: st.color, textTransform: st.uppercase ? "uppercase" : "none" }}>
                        Wow <span style={{ color: st.highlight }}>bro</span>
                      </div>
                      <div className="t">{st.label}</div>
                    </button>
                  );
                })}
              </div>
              <div className="grid2">
                <Field label="Font">
                  <select className="select" value={setup.caption.font ?? style?.font ?? ""} onChange={(e) => C({ font: e.target.value })}>
                    {fonts.map((f) => <option key={f.key} value={f.key}>{f.family}</option>)}
                  </select>
                </Field>
                <Field label="Words per line"><Slider value={setup.caption.words_per_line ?? style?.words ?? 3} min={1} max={6} step={1} onChange={(v) => C({ words_per_line: v })} fmt={(v) => `${v}`} /></Field>
                <Field label="Size"><Slider value={setup.caption.size ?? style?.size ?? 80} min={40} max={150} step={1} onChange={(v) => C({ size: v })} fmt={(v) => `${Math.round(v)}`} /></Field>
                <Field label="Vertical position"><Slider value={setup.caption.pos_y ?? style?.pos_y ?? 0.74} min={0.1} max={0.92} onChange={(v) => C({ pos_y: v })} fmt={(v) => `${Math.round(v * 100)}%`} /></Field>
                <Field label="Text colour"><Color value={setup.caption.color ?? style?.color ?? "#ffffff"} onChange={(v) => C({ color: v })} /></Field>
                <Field label="Active word colour"><Color value={setup.caption.highlight ?? style?.highlight ?? "#ffd60a"} onChange={(v) => C({ highlight: v })} /></Field>
                <Field label="Outline"><Slider value={setup.caption.stroke ?? style?.stroke ?? 5} min={0} max={14} step={1} onChange={(v) => C({ stroke: v })} fmt={(v) => `${v}`} /></Field>
              </div>
              <div className="row wrap" style={{ gap: 26 }}>
                <Toggle on={setup.caption.uppercase ?? style?.uppercase ?? false} onChange={(v) => C({ uppercase: v })} label="UPPERCASE" />
                <Toggle on={setup.caption.word_pop ?? style?.pop ?? false} onChange={(v) => C({ word_pop: v })} label="Word pop" />
                <Toggle on={setup.caption.box ?? style?.box ?? false} onChange={(v) => C({ box: v })} label="Highlight pill" />
              </div>
              <Field label="Language">
                <Seg value={setup.language} onChange={(v) => patch((s) => ({ ...s, language: v }))}
                     options={[{ value: "en", label: "English" }, { value: "hinglish", label: "Hinglish" }, { value: "auto", label: "Auto" }]} />
              </Field>
              <span className="hint small faint">Changing language re-transcribes the video the next time you find clips.</span>
            </>
          )}
        </Section>

        <OverlayPanel overlays={overlayList} images={images} selected={selected} onSelect={setSelected} setOverlays={setOverlays} />

        <Section icon={<Zap size={18} />} title="5 · Hook title & extras" aside={<Toggle on={setup.hook.enabled} onChange={(v) => H({ enabled: v })} label="Hook" />}>
          {setup.hook.enabled && (
            <div className="grid3">
              <Field label="Visible for"><Slider value={setup.hook.seconds} min={1.5} max={6} step={0.5} onChange={(v) => H({ seconds: v })} fmt={(v) => `${v}s`} /></Field>
              <Field label="Position"><Slider value={setup.hook.pos_y} min={0.05} max={0.5} onChange={(v) => H({ pos_y: v })} fmt={(v) => `${Math.round(v * 100)}%`} /></Field>
              <Field label="Size"><Slider value={setup.hook.size} min={40} max={120} step={1} onChange={(v) => H({ size: v })} fmt={(v) => `${v}`} /></Field>
              <Field label="Text colour"><Color value={setup.hook.color} onChange={(v) => H({ color: v })} /></Field>
              <Field label="Box colour"><Color value={setup.hook.box_color} onChange={(v) => H({ box_color: v })} /></Field>
            </div>
          )}
          <div className="divider" style={{ margin: "4px 0" }} />
          <div className="grid2">
            <Toggle on={setup.extras.loudnorm} onChange={(v) => X({ loudnorm: v })} label="Normalize loudness" hint="Consistent -14 LUFS volume" />
            <Toggle on={setup.extras.punch_zoom} onChange={(v) => X({ punch_zoom: v })} label="Slow push-in zoom" hint="Adds motion to the gameplay panel" />
            <Toggle on={setup.extras.progress_bar} onChange={(v) => X({ progress_bar: v })} label="Progress bar" hint="Thin bar that boosts retention" />
            <Toggle on={setup.extras.thumbnail} onChange={(v) => X({ thumbnail: v })} label="Create thumbnails" />
          </div>
        </Section>

        <Section icon={<Sparkles size={18} />} title="6 · Finding the moments">
          <Field label="Which footage" hint={'Gameplay only skips "just chatting", starting-soon and break screens. It uses your facecam box to tell them apart, so draw it first.'}>
            <Seg value={setup.footage ?? "gameplay"} onChange={(v) => patch((s) => ({ ...s, footage: v }))}
                 options={[{ value: "gameplay", label: "Gameplay only" }, { value: "any", label: "Anything (incl. chatting)" }]} />
          </Field>
          <div className="grid3">
            <Field label="How many clips" hint="0 = automatic"><Slider value={setup.clip_count} min={0} max={20} step={1} onChange={(v) => patch((s) => ({ ...s, clip_count: v }))} fmt={(v) => (v === 0 ? "auto" : `${v}`)} /></Field>
            <Field label="Shortest clip"><Slider value={setup.min_len} min={10} max={90} step={5} onChange={(v) => patch((s) => ({ ...s, min_len: Math.min(v, s.max_len - 5) }))} fmt={(v) => `${v}s`} /></Field>
            <Field label="Longest clip"><Slider value={setup.max_len} min={20} max={180} step={5} onChange={(v) => patch((s) => ({ ...s, max_len: Math.max(v, s.min_len + 5) }))} fmt={(v) => `${v}s`} /></Field>
          </div>
          <div className="grid2">
            <Field label="AI picker" hint="Default uses the provider chosen in Settings. Without an AI key, local audio/speech scoring is used.">
              <select className="select" value={setup.ai.provider} onChange={(e) => A({ provider: e.target.value, model: "" })}>
                <option value="default">Use my default (Settings)</option>
                <option value="none">No AI · local scoring only</option>
                {Object.entries(meta?.providers ?? {}).map(([k, v]) => <option key={k} value={k}>{v.label}{providers[k] ? "" : " (no key)"}</option>)}
              </select>
            </Field>
            <Field label="Model (optional)" hint="Leave empty for the provider's default">
              <input className="input" value={setup.ai.model} placeholder={meta?.providers[setup.ai.provider]?.model ?? ""} onChange={(e) => A({ model: e.target.value })} />
            </Field>
          </div>
          <Field label="What is this video about?"><input className="input" value={setup.ai.context} onChange={(e) => A({ context: e.target.value })} /></Field>
          <Field label="Extra instructions (optional)" hint='e.g. "only funny reactions", "focus on car chases", "skip menu talk"'>
            <textarea className="textarea" value={setup.ai.instructions} onChange={(e) => A({ instructions: e.target.value })} />
          </Field>
          <Field label="Title style" hint="Viral: ALL-CAPS shock word, emojis and #hashtags like top GTA Shorts. Clean: plain title.">
            <Seg value={setup.ai.title_style} onChange={(v) => A({ title_style: v })} options={[{ value: "viral", label: "Viral" }, { value: "clean", label: "Clean" }]} />
          </Field>
          <Toggle on={setup.ai.use_visual} onChange={(v) => A({ use_visual: v })} label="Use on-screen motion as a signal" hint="Helps with action-heavy gameplay (chases, shootouts)" />
        </Section>

        <Section icon={<Type size={18} />} title="7 · Custom details">
          <Field label="Added to the end of every title" hint={`${custom.title_suffix.length}/80 characters`}>
            <input className="input" maxLength={80} value={custom.title_suffix} placeholder="e.g. | SheeshhClipz #gta6"
                   onChange={(e) => U({ title_suffix: e.target.value })} />
          </Field>
          <Field label="Added to the end of every description" hint="Starts on a new line. Good for credits, links or a follow message.">
            <textarea className="textarea" style={{ minHeight: 96 }} maxLength={3000} value={custom.description_suffix}
                      placeholder={"e.g. Follow for more GTA 6 clips!\nCredit: @streamer"}
                      onChange={(e) => U({ description_suffix: e.target.value })} />
          </Field>
          <Toggle on={custom.for_new_videos} onChange={(v) => U({ for_new_videos: v })} label="Use on every new video too"
                  hint="New projects start with this text. Videos you already added keep their own." />
          {(custom.title_suffix.trim() || custom.description_suffix.trim()) && (
            <div className="card" style={{ background: "var(--bg-2)", padding: 14 }}>
              <div className="lbl" style={{ marginBottom: 8 }}>Example</div>
              <div style={{ fontWeight: 600 }}>{sampleTitle} {custom.title_suffix.trim()}</div>
              <div className="muted small" style={{ whiteSpace: "pre-wrap", marginTop: 6 }}>
                {(project.clips[0]?.description ?? "The clip's description")}
                {custom.description_suffix.trim() && `\n\n${custom.description_suffix.trim()}`}
              </div>
              {tooLong && <div className="chip warn" style={{ marginTop: 10, whiteSpace: "normal" }}>
                Over YouTube's 100 characters: the clip's own title is shortened so your ending always fits.</div>}
            </div>
          )}
          <span className="hint small faint">Saved automatically. Existing clips get it in their publish kit right away, without re-rendering.</span>
        </Section>

        <div className="card row sp" style={{ position: "sticky", bottom: 0, zIndex: 5, background: "linear-gradient(180deg, rgba(18,18,27,.92), #12121b)", backdropFilter: "blur(10px)" }}>
          <div className="muted small">
            {project.status === "awaiting_setup" ? "Transcript is ready. Confirm to find your clips." : busy ? project.message : hasClips ? `${project.clips.length} clips · replaced versions are kept in History` : "Changes save automatically."}
          </div>
          <div className="row">
            {hasClips && <button className="btn" disabled={busy} title="The current versions move to History" onClick={() => confirm(true)}><RefreshCw size={15} /> Apply look to all clips</button>}
            {hasClips && <button className="btn" disabled={busy} title="Your current clips move to the History tab" onClick={async () => { await api.putSetup(project.id, setup); await api.rerank(project.id); onProject(); }}><Scissors size={15} /> Find new clips</button>}
            {!hasClips && (
              <button className="btn primary" disabled={busy && project.status !== "awaiting_setup"} onClick={() => confirm(false)}>
                {project.status === "awaiting_setup" ? <Check size={16} /> : <Wand2 size={16} />}
                {project.status === "awaiting_setup" ? "Confirm & find clips" : "Start finding clips"}
              </button>
            )}
          </div>
        </div>
      </div>
    </div>
  );
}
