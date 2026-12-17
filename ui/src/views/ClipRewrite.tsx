import { useEffect, useId, useState } from "react";
import { Loader2, Sparkles } from "lucide-react";
import { api, Clip, ClipDetails, Meta, Settings } from "../api";

export default function ClipRewrite({ projectId, clipId, meta, start, end, words, onApply }: {
  projectId: string; clipId: string; meta: Meta | null; start: number; end: number;
  words: Clip["words"]; onApply: (details: ClipDetails) => void;
}) {
  const modelListId = useId();
  const [settings, setSettings] = useState<Settings | null>(null);
  const [provider, setProvider] = useState("");
  const [model, setModel] = useState("");
  const [models, setModels] = useState<Record<string, string[]>>({});
  const [loadingModels, setLoadingModels] = useState(false);
  const [rewriting, setRewriting] = useState(false);
  const [error, setError] = useState("");
  const [result, setResult] = useState<{ basis: string; details: ClipDetails } | null>(null);

  useEffect(() => {
    let active = true;
    api.settings().then((value) => {
      if (active) { setSettings(value); setProvider(value.ai.provider === "none" ? "" : value.ai.provider); }
    }).catch((e: Error) => { if (active) setError(e.message); });
    return () => { active = false; };
  }, []);

  const providers = Object.entries(meta?.providers ?? {}).filter(([name]) => settings?.providers[name]?.has_key || name === "ollama");
  const configuredModel = (settings?.ai.provider === provider && settings.ai.model) || settings?.providers[provider]?.model || meta?.providers[provider]?.model || "";
  const canRewrite = providers.some(([name]) => name === provider) && !!(model.trim() || configuredModel);
  const draft = { provider, model: model.trim(), start, end, words };
  const basis = JSON.stringify(draft);
  const suggestion = result?.basis === basis ? result.details : null;

  async function loadModels() {
    setLoadingModels(true);
    setError("");
    try {
      const response = await api.models(provider);
      setModels((previous) => ({ ...previous, [provider]: response.models }));
      if (!response.models.length) setError("This provider returned no models. Enter a model ID manually.");
    } catch (e) { setError((e as Error).message); }
    finally { setLoadingModels(false); }
  }

  async function rewrite() {
    setError("");
    setResult(null);
    setRewriting(true);
    try { setResult({ basis, details: await api.rewriteClipDetails(projectId, clipId, draft) }); }
    catch (e) { setError((e as Error).message); }
    finally { setRewriting(false); }
  }

  return <div className="col">
    <div className="grid2">
      <label className="field">
        <span className="lbl">AI provider</span>
        <select className="select" value={provider} disabled={!settings || rewriting || loadingModels}
          onChange={(e) => { setProvider(e.target.value); setModel(""); setError(""); }}>
          <option value="">Choose a provider</option>
          {providers.map(([name, info]) => <option key={name} value={name}>{info.label}</option>)}
        </select>
      </label>
      <label className="field">
        <span className="lbl">Model</span>
        <input className="input" list={modelListId} value={model} placeholder={configuredModel || "Enter a model ID"}
          onChange={(e) => setModel(e.target.value)} disabled={!provider || rewriting} maxLength={250} />
      </label>
      <datalist id={modelListId}>{(models[provider] ?? []).map((id) => <option key={id} value={id} />)}</datalist>
    </div>
    <div className="row wrap">
      <button className="btn sm" type="button" disabled={!providers.some(([name]) => name === provider) || loadingModels || rewriting} onClick={loadModels}>
        {loadingModels && <Loader2 className="spin" size={13} />} Load models
      </button>
      <button className="btn sm" type="button" disabled={!canRewrite || rewriting} onClick={rewrite}>
        {rewriting ? <Loader2 className="spin" size={14} /> : <Sparkles size={14} />} {rewriting ? "Rewriting…" : "Rewrite from clip transcript"}
      </button>
      <a className="small" href="#/settings">AI settings</a>
    </div>
    {error && <p role="alert" className="small" style={{ color: "var(--bad)", margin: 0 }}>{error}</p>}
    {suggestion && <div className="card col" aria-label="Suggested details">
      <strong>{suggestion.title}</strong>
      <span className="small">Hook · {suggestion.hook}</span>
      <span className="small muted" style={{ whiteSpace: "pre-wrap" }}>{suggestion.description}</span>
      <span className="small muted">{suggestion.hashtags.join(" ")}</span>
      <div className="row">
        <button className="btn sm primary" type="button" onClick={() => { onApply(suggestion); setResult(null); }}>Use suggestion</button>
        <button className="btn sm ghost" type="button" onClick={() => setResult(null)}>Dismiss</button>
      </div>
    </div>}
  </div>;
}
