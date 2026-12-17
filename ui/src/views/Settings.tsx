import { useEffect, useState } from "react";
import { Check, Cpu, Eye, EyeOff, FolderOpen, KeyRound, Loader2, Save, Zap } from "lucide-react";
import { api, Meta, Settings, SystemInfo } from "../api";
import { Field, Section, Seg, useToast } from "../components/ui";
import YouTubeConnectionSettings from "./YouTubeConnection";

export default function SettingsView({ meta, sys }: { meta: Meta | null; sys: SystemInfo | null }) {
  const toast = useToast();
  const [s, setS] = useState<Settings | null>(null);
  const [keys, setKeys] = useState<Record<string, string>>({});
  const [show, setShow] = useState<Record<string, boolean>>({});
  const [testing, setTesting] = useState<string | null>(null);
  const [results, setResults] = useState<Record<string, string>>({});
  const [saving, setSaving] = useState(false);
  const [models, setModels] = useState<Record<string, string[]>>({});
  const [loadingModels, setLoadingModels] = useState<string | null>(null);

  useEffect(() => { api.settings().then(setS).catch((e) => toast(e.message, "bad")); }, []);
  if (!s || !meta) return <div className="sk" style={{ height: 300 }} />;

  const save = async (patch: unknown, quiet = false) => {
    setSaving(true);
    try {
      const next = await api.saveSettings(patch);
      setS(next);
      if (!quiet) toast("Settings saved", "ok");
      return next;
    } catch (e) { toast((e as Error).message, "bad"); } finally { setSaving(false); }
  };

  const saveKey = async (name: string) => {
    const v = keys[name];
    if (v === undefined) return;
    await save({ providers: { [name]: { api_key: v.trim() } } });
    setKeys((k) => { const n = { ...k }; delete n[name]; return n; });
  };

  const test = async (name: string) => {
    setTesting(name);
    setResults((r) => ({ ...r, [name]: "" }));
    try {
      if (keys[name]) await saveKey(name);
      const r = await api.testProvider(name, s.providers[name]?.model || undefined);
      setResults((x) => ({ ...x, [name]: `✓ ${r.model} replied in ${r.ms} ms` }));
    } catch (e) {
      setResults((x) => ({ ...x, [name]: `✗ ${(e as Error).message}` }));
    } finally { setTesting(null); }
  };

  const loadModels = async (name: string) => {
    setLoadingModels(name);
    try {
      if (keys[name]) await saveKey(name);
      const r = await api.models(name);
      setModels((m) => ({ ...m, [name]: r.models }));
      toast(`${r.models.length} models available. Pick one below.`, "ok");
    } catch (e) { toast((e as Error).message, "bad"); } finally { setLoadingModels(null); }
  };

  const providerNames = Object.keys(meta.providers);

  return (
    <>
      <div className="page-head">
        <div><h1>Settings</h1><p>API keys stay on this PC in <span className="mono">data/settings.json</span> and are never sent anywhere except the provider you choose.</p></div>
      </div>

      <div className="col" style={{ gap: 22 }}>
        <YouTubeConnectionSettings />
        <Section icon={<Cpu size={18} />} title="This computer">
          <dl className="kv">
            <dt>Graphics card</dt><dd>{sys?.gpu.gpu ?? "Not detected"} {sys?.gpu.vram_mb ? `· ${Math.round(sys.gpu.vram_mb / 1024)} GB` : ""}</dd>
            <dt>Speech (Whisper)</dt><dd>{sys?.gpu.cuda ? <span className="chip ok">GPU (CUDA)</span> : <span className="chip warn">CPU only</span>}</dd>
            <dt>Video encoding</dt><dd>{sys?.nvenc ? <span className="chip ok">NVENC GPU encoder</span> : <span className="chip warn">CPU (x264)</span>}</dd>
            <dt>FFmpeg</dt><dd className="mono">{sys?.ffmpeg ?? sys?.ffmpeg_error ?? "not found"}</dd>
            <dt>Free disk</dt><dd>{sys?.disk_free_gb != null ? `${sys.disk_free_gb} GB on the export drive` : "unknown"}</dd>
          </dl>
        </Section>

        <Section icon={<Zap size={18} />} title="Defaults">
          <div className="grid2">
            <Field label="Export folder" hint="Each video gets its own folder here, named after the video, with all its clips inside.">
              <div className="row">
                <input className="input" value={s.export_dir} onChange={(e) => setS({ ...s, export_dir: e.target.value })} onBlur={() => save({ export_dir: s.export_dir }, true)} />
                <button className="btn icon" title="Open" onClick={() => fetch("/api/system").then(() => {})}><FolderOpen size={16} /></button>
              </div>
            </Field>
            <Field label="Transcription model" hint="large-v3-turbo is the best speed/accuracy balance on 6 GB GPUs">
              <select className="select" value={s.whisper_model} onChange={(e) => save({ whisper_model: e.target.value })}>
                {meta.whisper_models.map((m) => <option key={m} value={m}>{m}</option>)}
              </select>
            </Field>
            <Field label="Video encoder">
              <Seg value={s.encoder} onChange={(v) => save({ encoder: v })} options={[{ value: "auto", label: "Auto (GPU)" }, { value: "nvenc", label: "NVENC" }, { value: "x264", label: "CPU x264" }]} />
            </Field>
            <Field label="Max download quality">
              <Seg value={String(s.max_download_height)} onChange={(v) => save({ max_download_height: Number(v) })}
                   options={[{ value: "720", label: "720p" }, { value: "1080", label: "1080p" }, { value: "1440", label: "1440p" }]} />
            </Field>
          </div>
        </Section>

        <Section icon={<KeyRound size={18} />} title="AI providers">
          <Field label="Default AI for picking clips" hint="Used by every new video unless you override it. Pick “None” to use local scoring only.">
            <div className="grid2">
              <select className="select" value={s.ai.provider} onChange={(e) => save({ ai: { provider: e.target.value, model: "" } })}>
                <option value="none">None · local scoring</option>
                {providerNames.map((k) => <option key={k} value={k}>{meta.providers[k].label}{s.providers[k].has_key || k === "ollama" ? "" : " (no key yet)"}</option>)}
              </select>
              <input className="input" placeholder={`Model (default ${s.ai.provider !== "none" ? meta.providers[s.ai.provider]?.model : "…"})`} value={s.ai.model}
                     onChange={(e) => setS({ ...s, ai: { ...s.ai, model: e.target.value } })} onBlur={() => save({ ai: { model: s.ai.model } }, true)} />
            </div>
          </Field>
          <div className="divider" style={{ margin: "6px 0" }} />
          {providerNames.map((name) => {
            const p = s.providers[name];
            const meta_ = meta.providers[name];
            const draft = keys[name];
            return (
              <div key={name} className="card" style={{ background: "var(--bg-2)", padding: 14 }}>
                <div className="row sp" style={{ marginBottom: 10 }}>
                  <div className="row"><b>{meta_.label}</b>
                    {p.has_key && <span className="chip ok"><Check size={11} /> key {p.key_source === "env" ? "from environment" : "saved"}</span>}
                    {s.ai.provider === name && <span className="chip accent">default</span>}</div>
                  <button className="btn sm" disabled={testing === name || (!p.has_key && !draft && name !== "ollama")} onClick={() => test(name)}>
                    {testing === name ? <Loader2 size={13} className="spin" /> : <Zap size={13} />} Test
                  </button>
                </div>
                <div className="grid2">
                  {name !== "ollama" && (
                    <div className="field">
                      <label>API key</label>
                      <div className="row">
                        <input className="input" type={show[name] ? "text" : "password"} autoComplete="off" spellCheck={false}
                               placeholder={p.has_key ? p.api_key || "saved" : "paste key"} value={draft ?? ""}
                               onChange={(e) => setKeys({ ...keys, [name]: e.target.value })} />
                        <button className="btn icon" onClick={() => setShow({ ...show, [name]: !show[name] })}>{show[name] ? <EyeOff size={15} /> : <Eye size={15} />}</button>
                        <button className="btn icon" disabled={draft === undefined || saving} onClick={() => saveKey(name)} title="Save key"><Save size={15} /></button>
                      </div>
                    </div>
                  )}
                  <div className="field">
                    <label>Model</label>
                    <div className="row">
                      {models[name] ? (
                        <select className="select" value={p.model}
                                onChange={(e) => { setResults((r) => ({ ...r, [name]: "" })); save({ providers: { [name]: { model: e.target.value } } }); }}>
                          <option value="">Default · {meta_.model}</option>
                          {p.model && !models[name].includes(p.model) && <option value={p.model}>{p.model}</option>}
                          {models[name].map((m) => <option key={m} value={m}>{m}</option>)}
                        </select>
                      ) : (
                        <input className="input" placeholder={meta_.model} value={p.model}
                               onChange={(e) => setS({ ...s, providers: { ...s.providers, [name]: { ...p, model: e.target.value } } })}
                               onBlur={() => save({ providers: { [name]: { model: p.model } } }, true)} />
                      )}
                      <button className="btn sm" disabled={loadingModels === name || (!p.has_key && !keys[name] && name !== "ollama")}
                              onClick={() => loadModels(name)}>
                        {loadingModels === name ? <Loader2 size={13} className="spin" /> : null} Load models
                      </button>
                    </div>
                  </div>
                  {(name === "custom" || name === "ollama") && (
                    <div className="field" style={{ gridColumn: "1 / -1" }}>
                      <label>Base URL</label>
                      <input className="input" placeholder={meta_.base_url || "https://…/v1"} value={p.base_url}
                             onChange={(e) => setS({ ...s, providers: { ...s.providers, [name]: { ...p, base_url: e.target.value } } })}
                             onBlur={() => save({ providers: { [name]: { base_url: p.base_url } } }, true)} />
                    </div>
                  )}
                </div>
                {results[name] && <div className="small" style={{ marginTop: 8, color: results[name].startsWith("✓") ? "var(--ok)" : "var(--bad)" }}>{results[name]}</div>}
              </div>
            );
          })}
        </Section>
      </div>
    </>
  );
}
