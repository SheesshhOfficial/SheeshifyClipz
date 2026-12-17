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
export interface Overlay {
  file: string;
  name: string;
  x: number;       // centre, share of canvas width
  y: number;       // centre, share of canvas height
  width: number;   // share of canvas width
  opacity: number;
  above_captions: boolean;
  enabled: boolean;
}
export interface OverlayFile { file: string; name: string; width: number; height: number }
export interface CustomCfg { title_suffix: string; description_suffix: string; for_new_videos: boolean }
export interface Setup {
  custom?: CustomCfg;
  overlays?: Overlay[];
  language: "en" | "hinglish" | "auto";
  layout: LayoutCfg;
  caption: CaptionCfg;
  hook: HookCfg;
  extras: ExtrasCfg;
  ai: AICfg;
  footage?: "gameplay" | "any";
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
  manual?: boolean; generating?: boolean;
  file: string | null;
  thumb: string | null;
  error: string | null;
  keep: boolean;
  rendered_at?: number;
  published_title?: string;
  published_description?: string;
  layout: LayoutCfg | null;
  caption: CaptionCfg | null;
  words: { w: string; start: number; end: number }[] | null;
}

export interface HistoryBatch { id: string; created_at: number; folder: string; reason?: string; clips: Clip[] }
export type ClipDetails = Pick<Clip, "title" | "hook" | "description" | "hashtags">;

export interface QueueInfo { lane: "download" | "live" | "process"; position: number; next: string }
export interface Project {
  local?: boolean; film?: number | null;
  campaigns?: Record<string, CampaignRecord>;
  queue?: QueueInfo | null;
  history?: HistoryBatch[];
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

export interface ExistingLink {
  projects: { id: string; title: string; status: string; clips: number; created_at: number; folder: string | null; folder_name: string | null }[];
  remembered: { title: string; folder?: string; folder_name: string | null; folder_exists: boolean; added_at: number } | null;
}
export interface StorageItem {
  key: string; group: string; label: string; size: number; files: number; exists: boolean; path: string; folder: string; delete_note: string | null;
}
export interface StorageReport {
  items: StorageItem[]; total: number; shared_with: string[]; busy: boolean; disk_free: number;
  source: { url: string; duration: number | null; width?: number; height?: number; fps?: number; codec?: string };
}
export interface Campaign {
  id: string; name: string; release: string; platform: string; summary: string;
  tracks: { name: string; url: string; seconds: number | null }[]; audio: string; audio_choices: string[];
  min_len: number; default_len: number; max_len: number;
  formats: Record<string, { label: string; want: string; layout: string }>;
  rules: string[]; warnings: string[]; audience: string; engagement: string;
  source?: string; movies_dir?: string; post_note?: string;
}
export interface CampaignClip {
  id: string; rank: number; format: string; start: number; end: number; score: number; why: string; text: string; caption: string;
  track: { name: string; url: string }; hashtags: string[]; file: string | null; thumb: string | null; rendered_at?: number;
  silent?: string | null; song_start?: number | null; audio?: string;
  suggestions?: { text: string; source: "ai" | "brief" }[];
  segments?: { start: number; dur: number; role: string }[]; hook_line?: string;
}
export interface PreviewTrack { name: string; seconds: number; auto_start: number; default_start: number | null }
export interface CampaignRecord {
  status?: string; progress?: number; message?: string; note?: string | null; error?: string | null; folder?: string; clips?: CampaignClip[];
}

export interface ProbeResult {
  existing?: ExistingLink;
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

export interface YouTubeChannel { id: string; title: string; handle?: string | null }
export interface YouTubeConnection { channel: YouTubeChannel | null; error: string | null; can_disconnect: boolean }
export type YouTubeVisibility = "private" | "unlisted" | "public";
export interface YouTubeUploadRequest {
  revision: string;
  channel_id: string;
  title: string;
  description: string;
  visibility: YouTubeVisibility;
  upload_at: string | null;
  made_for_kids: boolean;
}
export interface YouTubeUpload {
  pid: string;
  cid: string;
  project_title: string | null;
  title: string;
  description: string;
  revision: string;
  status: "approved" | "scheduled" | "queued" | "uploading" | "uploaded" | "failed" | "review";
  size: number;
  sent: number;
  error: string | null;
  video_id: string | null;
  visibility: YouTubeVisibility | "scheduled";
  upload_at: string | null;
  publish_at: string | null;
  made_for_kids: boolean | null;
  channel: YouTubeChannel | null;
}
export interface YouTubeReview {
  render: { revision: string; title: string; description: string } | null;
  upload: YouTubeUpload | null;
}

const youtubeClip = (id: string, clip: string) => `/api/youtube/projects/${id}/clips/${clip}`;

export const youtube = {
  channel: () => req<YouTubeConnection>("/api/youtube/channel"),
  connect: (client: unknown) => req<{ url: string }>("/api/youtube/oauth/start", { method: "POST", body: body(client) }),
  disconnect: () => req<YouTubeConnection>("/api/youtube/disconnect", { method: "POST", body: body({}) }),
  uploads: () => req<YouTubeUpload[]>("/api/youtube/uploads"),
  reviews: (id: string) => req<Record<string, YouTubeReview>>(`/api/youtube/projects/${id}`),
  preview: (id: string, clip: string, revision: string) => `${youtubeClip(id, clip)}/preview/${revision}`,
  approve: (id: string, clip: string, revision: string) =>
    req<YouTubeUpload>(`${youtubeClip(id, clip)}/approve`, { method: "POST", body: body({ revision }) }),
  upload: (id: string, clip: string, request: YouTubeUploadRequest) =>
    req<YouTubeUpload>(`${youtubeClip(id, clip)}/upload`, { method: "POST", body: body(request) }),
  cancelSchedule: (id: string, clip: string) =>
    req<YouTubeUpload>(`${youtubeClip(id, clip)}/cancel-schedule`, { method: "POST", body: body({}) }),
  retry: (id: string, clip: string) => req<YouTubeUpload>(`${youtubeClip(id, clip)}/retry`, { method: "POST", body: body({}) }),
};

export const api = {
  system: () => req<SystemInfo>("/api/system"),
  meta: () => req<Meta>("/api/meta"),
  settings: () => req<Settings>("/api/settings"),
  saveSettings: (p: unknown) => req<Settings>("/api/settings", { method: "PUT", body: body(p) }),
  testProvider: (provider: string, model?: string) =>
    req<{ ok: boolean; reply: string; ms: number; model: string }>("/api/settings/test-provider", { method: "POST", body: body({ provider, model }) }),
  models: (provider: string) => req<{ models: string[] }>(`/api/settings/models?provider=${provider}`),
  overlays: () => req<OverlayFile[]>("/api/overlays"),
  uploadOverlay: (f: File) => {
    const form = new FormData();
    form.append("file", f);
    return req<OverlayFile>("/api/overlays", { method: "POST", body: form });
  },
  storage: (id: string) => req<StorageReport>(`/api/projects/${id}/storage`),
  deleteStorage: (id: string, key: string) => req<{ freed: number }>(`/api/projects/${id}/storage/${encodeURIComponent(key)}`, { method: "DELETE" }),
  redownload: (id: string) => req(`/api/projects/${id}/redownload`, { method: "POST" }),
  reveal: (id: string, key: string) => req(`/api/projects/${id}/reveal?key=${encodeURIComponent(key)}`, { method: "POST" }),
  importMovies: () => req<{ folder: string; projects: string[] }>("/api/sonic/import", { method: "POST" }),
  campaigns: () => req<{ campaigns: Campaign[]; vision: string[] }>("/api/campaigns"),
  preparePreview: (id: string, cid: string, clip: string) =>
    req<{ version: string; tracks: PreviewTrack[] }>(`/api/projects/${id}/campaigns/${cid}/clips/${clip}/preview`, { method: "POST" }),
  suggestText: (id: string, cid: string, clip: string, hint: string) =>
    req<{ suggestions: { text: string; source: "ai" | "brief" }[] }>(`/api/projects/${id}/campaigns/${cid}/clips/${clip}/suggest`,
      { method: "POST", body: body({ hint }) }),
  setSongDefault: (cid: string, track: string, start: number | null) =>
    req(`/api/campaigns/${cid}/song-default`, { method: "PUT", body: body({ track, start }) }),
  runCampaign: (cid: string, b: { project_ids: string[]; formats: string[]; count: number; length: number; audio: string; suggest: boolean }) =>
    req<{ started: string[]; skipped: string[] }>(`/api/campaigns/${cid}/run`, { method: "POST", body: body(b) }),
  editCampaignClip: (id: string, cid: string, clip: string, b: { text?: string; track?: string; song_start?: number }) =>
    req(`/api/projects/${id}/campaigns/${cid}/clips/${clip}`, { method: "PATCH", body: body(b) }),
  deleteCampaignClip: (id: string, cid: string, clip: string) => req(`/api/projects/${id}/campaigns/${cid}/clips/${clip}`, { method: "DELETE" }),
  openCampaignFolder: (cid: string, pid?: string) => req(`/api/campaigns/${cid}/open-folder${pid ? `?pid=${pid}` : ""}`, { method: "POST" }),
  probe: (url: string) => req<ProbeResult>("/api/probe", { method: "POST", body: body({ url }) }),
  projects: () => req<Project[]>("/api/projects"),
  project: (id: string) => req<Project>(`/api/projects/${id}`),
  create: (b: { url: string; setup?: Partial<Setup>; auto_run: boolean; live_minutes?: number; download_only?: boolean; allow_duplicate?: boolean }) =>
    req<Project>("/api/projects", { method: "POST", body: body(b) }),
  remove: (id: string, exports_: boolean, cache: boolean) =>
    req<{ ok: boolean; cache_shared: boolean }>(`/api/projects/${id}?delete_exports=${exports_}&delete_cache=${cache}`, { method: "DELETE" }),
  cancel: (id: string) => req(`/api/projects/${id}/cancel`, { method: "POST" }),
  retry: (id: string) => req(`/api/projects/${id}/retry`, { method: "POST" }),
  putSetup: (id: string, patch: unknown) => req<Setup>(`/api/projects/${id}/setup`, { method: "PUT", body: body(patch) }),
  confirm: (id: string, restyle = false) => req(`/api/projects/${id}/confirm?restyle=${restyle}`, { method: "POST" }),
  manualClip: (id: string, start: number, end: number) =>
    req<{ id: string }>(`/api/projects/${id}/manual-clips`, { method: "POST", body: body({ start, end }) }),
  rerank: (id: string) => req(`/api/projects/${id}/rerank`, { method: "POST" }),
  render: (id: string, clip_ids?: string[], force = false) =>
    req(`/api/projects/${id}/render`, { method: "POST", body: body({ clip_ids, force }) }),
  frames: (id: string) => req<{ count: number; urls: string[] }>(`/api/projects/${id}/frames`),
  plan: (id: string, layout: LayoutCfg) => req<Plan>(`/api/projects/${id}/plan`, { method: "POST", body: body({ layout }) }),
  detectFacecam: (id: string) =>
    req<{ found: boolean; region?: Region; confidence?: number; method?: string; reason?: string }>(`/api/projects/${id}/detect-facecam`, { method: "POST" }),
  preview: (id: string, b: { layout: LayoutCfg; caption: Partial<CaptionCfg>; t: number; sample_text?: string; hook_text?: string; overlays?: Overlay[] }) =>
    req<Blob>(`/api/projects/${id}/preview`, { method: "POST", body: body(b) }),
  clipWords: (id: string, cid: string) => req<{ w: string; start: number; end: number }[]>(`/api/projects/${id}/clips/${cid}/words`),
  rewriteClipDetails: (id: string, cid: string, draft: { provider: string; model: string; start: number; end: number; words: Clip["words"] }) =>
    req<ClipDetails>(`/api/projects/${id}/clips/${cid}/rewrite-details`, { method: "POST", body: body(draft) }),
  patchClip: (id: string, cid: string, patch: unknown) =>
    req<Clip>(`/api/projects/${id}/clips/${cid}`, { method: "PATCH", body: body(patch) }),
  deleteClip: (id: string, cid: string) => req(`/api/projects/${id}/clips/${cid}`, { method: "DELETE" }),
  freeCache: (id: string) => req<{ freed_mb: number }>(`/api/projects/${id}/cache`, { method: "DELETE" }),
  openFolder: (id: string, target: "exports" | "history" = "exports") => req(`/api/projects/${id}/open-folder?target=${target}`, { method: "POST" }),
};

export const src = {
  source: (id: string) => `/api/projects/${id}/source`,
  frame: (id: string, i: number) => `/api/projects/${id}/frame/${i}.jpg`,
  clip: (id: string, cid: string, v = 0) => `/api/projects/${id}/clips/${cid}/media?v=${v}`,
  thumb: (id: string, cid: string, v = 0) => `/api/projects/${id}/clips/${cid}/thumb?v=${v}`,
  overlay: (file: string) => `/api/overlays/${file}`,
  campaignClip: (id: string, cid: string, clip: string, v = 0) => `/api/projects/${id}/campaigns/${cid}/clips/${clip}/media?v=${Math.round(v)}`,
  previewVideo: (id: string, cid: string, clip: string, v: string) => `/api/projects/${id}/campaigns/${cid}/clips/${clip}/preview/video?v=${v}`,
  previewText: (id: string, cid: string, clip: string, text: string) =>
    `/api/projects/${id}/campaigns/${cid}/clips/${clip}/preview/text?text=${encodeURIComponent(text)}`,
  song: (cid: string, track: string) => `/api/campaigns/${cid}/song?track=${encodeURIComponent(track)}`,
  campaignThumb: (id: string, cid: string, clip: string, v = 0) => `/api/projects/${id}/campaigns/${cid}/clips/${clip}/thumb?v=${Math.round(v)}`,
  historyClip: (id: string, batch: string, cid: string) => `/api/projects/${id}/history/${batch}/${cid}/media`,
  historyThumb: (id: string, batch: string, cid: string) => `/api/projects/${id}/history/${batch}/${cid}/thumb`,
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
