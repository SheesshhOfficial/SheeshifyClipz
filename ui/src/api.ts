export type Region = { x: number; y: number; w: number; h: number };
export type LayoutKind = "facecam_top" | "facecam_bottom" | "pip" | "blur_fit" | "fill" | "gameplay_only";

export interface LayoutCfg {
  kind: LayoutKind;
  facecam: Region | null;
  gameplay: Region | null;
  facecam_share: number;
  facecam_focus_x: number;
  facecam_focus_y: number;
  gameplay_fit: "cover" | "contain";
  gameplay_focus_x: number;
  gameplay_focus_y: number;
  gameplay_zoom: number;
  gap: number;
  pip_corner: "top_right" | "top_left" | "bottom_right" | "bottom_left";
  pip_scale: number;
  background: "blur" | "black" | "dark";
}
export interface CaptionCfg {
  enabled: boolean;
  style: string;
  font: string | null;
  size: number | null;
  pos_y: number | null;
  color: string | null;
  highlight: string | null;
  stroke: number | null;
  uppercase: boolean | null;
  words_per_line: number | null;
  word_pop: boolean | null;
  box: boolean | null;
}
export interface HookCfg { enabled: boolean; seconds: number; pos_y: number; size: number; color: string; box_color: string; font: string | null }
export interface ExtrasCfg { loudnorm: boolean; punch_zoom: boolean; progress_bar: boolean; thumbnail: boolean }
export interface AICfg { provider: string; model: string; use_visual: boolean; context: string; instructions: string; title_style: "viral" | "clean" }
export interface Setup {
  language: "en" | "hinglish" | "auto";
  layout: LayoutCfg;
  caption: CaptionCfg;
  hook: HookCfg;
  extras: ExtrasCfg;
  ai: AICfg;
  clip_count: number;
  min_len: number;
  max_len: number;
  fps: "source" | "30" | "60";
  range_start: number | null;
  range_end: number | null;
  auto_detect_facecam: boolean;
  review_setup: boolean;
}

export interface Clip {
  id: string;
  rank: number;
  start: number;
  end: number;
  peak: number;
  score: number;
  llm_score: number | null;
  heur_score: number;
  scores: Record<string, number>;
  title: string;
  hook: string;
  description: string;
  hashtags: string[];
  reason: string;
  signals: { audio: number; motion: number; hype: number; speech: number };
  status: "pending" | "rendering" | "done" | "error";
  file: string | null;
  thumb: string | null;
  error: string | null;
  keep: boolean;
  rendered_at?: number;
  layout: LayoutCfg | null;
  caption: CaptionCfg | null;
  words: { w: string; start: number; end: number }[] | null;
}

export interface Project {
  id: string;
  url: string;
  title: string;
  uploader: string | null;
  video_id: string | null;
  platform: string | null;
  duration: number;
  thumbnail: string | null;
  live_status: string | null;
  status: string;
  stage: string;
  progress: number;
  message: string;
  error: string | null;
  auto_run: boolean;
  setup_confirmed: boolean;
  setup: Setup;
  source: { path: string; width: number; height: number; fps: number; duration: number; vcodec: string } | null;
  clips: Clip[];
  log: { t: number; msg: string }[];
  export_folder: string | null;
  created_at: number;
  facecam_detection?: { found: boolean; confidence?: number; method?: string; reason?: string } | null;
  busy?: boolean;
}

export interface Plan {
  canvas: [number, number];
  kind: string;
  background: null | { kind: "blur"; src: number[] } | { kind: "solid"; color: string };
  panels: { id: string; src: number[]; dst: number[]; border?: number; zoomable?: boolean }[];
  source: [number, number];
}

export interface Meta {
  caption_styles: Record<string, { label: string; font: string; size: number; color: string; highlight: string; stroke: number;
    uppercase: boolean; words: number; pos_y: number; pop: boolean; box: boolean; box_color: string; outline_color?: string }>;
  fonts: { key: string; family: string; file: string }[];
  providers: Record<string, { label: string; model: string; base_url: string }>;
  setup_defaults: Setup;
  whisper_models: string[];
}

export interface ProviderSettings { api_key: string; base_url: string; model: string; has_key: boolean; key_source: string }
export interface Settings {
  export_dir: string;
  whisper_model: string;
  whisper_device: string;
  encoder: string;
  max_download_height: number;
  ai: { provider: string; model: string; temperature: number };
  providers: Record<string, ProviderSettings>;
  setup_defaults: Partial<Setup>;
}

export interface SystemInfo {
  version: string;
  ffmpeg: string | null;
  ffmpeg_error?: string;
  nvenc: boolean;
  gpu: { cuda: boolean; gpu: string | null; vram_mb: number | null };
  disk_free_gb: number | null;
  whisper_model: string;
}

export interface ProbeResult {
  id: string; title: string; uploader: string; duration: number; thumbnail: string; live_status: string;
  extractor_key: string; webpage_url: string; width: number; height: number; fps: number;
}

export class ApiError extends Error {}

async function req<T>(path: string, init?: RequestInit): Promise<T> {
  const res = await fetch(path, {
    ...init,
    headers: init?.body && !(init.body instanceof FormData) ? { "content-type": "application/json", ...(init.headers || {}) } : init?.headers,
  });
  if (!res.ok) {
    let msg = res.statusText;
    try {
      const j = await res.json();
      msg = typeof j.detail === "string" ? j.detail : JSON.stringify(j.detail ?? j);
    } catch { /* ignore */ }
    throw new ApiError(msg);
  }
  const ct = res.headers.get("content-type") || "";
  return (ct.includes("json") ? res.json() : res.blob()) as Promise<T>;
}

const body = (o: unknown) => JSON.stringify(o);

export const api = {
  system: () => req<SystemInfo>("/api/system"),
  meta: () => req<Meta>("/api/meta"),
  settings: () => req<Settings>("/api/settings"),
  saveSettings: (p: unknown) => req<Settings>("/api/settings", { method: "PUT", body: body(p) }),
  testProvider: (provider: string, model?: string) =>
    req<{ ok: boolean; reply: string; ms: number; model: string }>("/api/settings/test-provider", { method: "POST", body: body({ provider, model }) }),
  models: (provider: string) => req<{ models: string[] }>(`/api/settings/models?provider=${provider}`),
  probe: (url: string) => req<ProbeResult>("/api/probe", { method: "POST", body: body({ url }) }),
  projects: () => req<Project[]>("/api/projects"),
  project: (id: string) => req<Project>(`/api/projects/${id}`),
  create: (b: { url: string; setup?: Partial<Setup>; auto_run: boolean; live_minutes?: number }) =>
    req<Project>("/api/projects", { method: "POST", body: body(b) }),
  remove: (id: string, exports_: boolean, cache: boolean) =>
    req(`/api/projects/${id}?delete_exports=${exports_}&delete_cache=${cache}`, { method: "DELETE" }),
  cancel: (id: string) => req(`/api/projects/${id}/cancel`, { method: "POST" }),
  retry: (id: string) => req(`/api/projects/${id}/retry`, { method: "POST" }),
  putSetup: (id: string, patch: unknown) => req<Setup>(`/api/projects/${id}/setup`, { method: "PUT", body: body(patch) }),
  confirm: (id: string, restyle = false) => req(`/api/projects/${id}/confirm?restyle=${restyle}`, { method: "POST" }),
  rerank: (id: string) => req(`/api/projects/${id}/rerank`, { method: "POST" }),
  render: (id: string, clip_ids?: string[], force = false) =>
    req(`/api/projects/${id}/render`, { method: "POST", body: body({ clip_ids, force }) }),
  frames: (id: string) => req<{ count: number; urls: string[] }>(`/api/projects/${id}/frames`),
  plan: (id: string, layout: LayoutCfg) => req<Plan>(`/api/projects/${id}/plan`, { method: "POST", body: body({ layout }) }),
  detectFacecam: (id: string) =>
    req<{ found: boolean; region?: Region; confidence?: number; method?: string; reason?: string }>(`/api/projects/${id}/detect-facecam`, { method: "POST" }),
  preview: (id: string, b: { layout: LayoutCfg; caption: Partial<CaptionCfg>; t: number; sample_text?: string; hook_text?: string }) =>
    req<Blob>(`/api/projects/${id}/preview`, { method: "POST", body: body(b) }),
  clipWords: (id: string, cid: string) => req<{ w: string; start: number; end: number }[]>(`/api/projects/${id}/clips/${cid}/words`),
  patchClip: (id: string, cid: string, patch: unknown) =>
    req<Clip>(`/api/projects/${id}/clips/${cid}`, { method: "PATCH", body: body(patch) }),
  deleteClip: (id: string, cid: string) => req(`/api/projects/${id}/clips/${cid}`, { method: "DELETE" }),
  freeCache: (id: string) => req<{ freed_mb: number }>(`/api/projects/${id}/cache`, { method: "DELETE" }),
  openFolder: (id: string) => req(`/api/projects/${id}/open-folder`, { method: "POST" }),
};

export const src = {
  source: (id: string) => `/api/projects/${id}/source`,
  frame: (id: string, i: number) => `/api/projects/${id}/frame/${i}.jpg`,
  clip: (id: string, cid: string, v = 0) => `/api/projects/${id}/clips/${cid}/media?v=${v}`,
  thumb: (id: string, cid: string, v = 0) => `/api/projects/${id}/clips/${cid}/thumb?v=${v}`,
  font: (file: string) => `/api/fonts/${encodeURIComponent(file)}`,
};

export const fmt = {
  time(s: number): string {
    s = Math.max(0, s);
    const h = Math.floor(s / 3600), m = Math.floor((s % 3600) / 60), sec = Math.floor(s % 60);
    return h ? `${h}:${String(m).padStart(2, "0")}:${String(sec).padStart(2, "0")}` : `${m}:${String(sec).padStart(2, "0")}`;
  },
  dur(s: number): string {
    return `${Math.round(s)}s`;
  },
};
