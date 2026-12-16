export interface Entry {
  id: string;
  index: number;
  location: string | null;
  date: string | null; // YYYY-MM-DD
  time: string | null; // HH:MM
  timezone: string | null;
  weather: string | null;
  wave_height: string | null;
  wave_direction: string | null;
  traffic: string | null;
  traffic_engineering: string | null;
  notes: string[];
  url_original: string;
  url: string | null;
  video_id: string | null;
  url_valid: boolean;
  url_error: string | null;
  filename: string;
  filename_manual: boolean;
  warnings: string[];
  raw_block: string;
}

export interface ParseResponse {
  entries: Entry[];
  warnings: string[];
  report_date: string | null;
  report_hours: string | null;
  summary: {
    total_urls: number;
    valid_urls: number;
    invalid_urls: number;
    entries_with_warnings: number;
  };
}

export interface Health {
  status: string;
  version: string;
  ffmpeg: boolean;
  ffmpeg_path: string | null;
  yt_dlp_version: string | null;
  max_parallel: number;
  default_quality: number;
  default_output_dir: string;
  log_dir: string;
}

export interface LocalRoot {
  name: string;
  path: string;
  kind: "shortcut" | "home" | "drive";
  free_bytes?: number | null;
}

export interface LocalFolderChild {
  name: string;
  path: string;
}

export interface LocalFolder {
  path: string;
  name: string;
  parent: string | null;
  children: LocalFolderChild[];
  truncated: boolean;
  writable: boolean;
  free_bytes: number | null;
  video_count: number;
  error: string | null;
}

export type JobStatus =
  | "pending"
  | "downloading"
  | "processing"
  | "success"
  | "skipped"
  | "failed"
  | "cancelled";

export interface Job {
  id: string;
  batch_id: string;
  index: number;
  url: string;
  base_name: string;
  metadata: Partial<Entry>;
  status: JobStatus;
  download_progress: number;
  downloaded_bytes: number | null;
  total_bytes: number | null;
  speed: number | null;
  eta: number | null;
  file_size: number | null;
  ext: string | null;
  output_path: string | null;
  final_filename: string | null;
  note: string | null;
  error: string | null;
  attempts: number;
  started_at: string | null;
  finished_at: string | null;
  updated_at: string;
}

export interface BatchSummaryData {
  total: number;
  success: number;
  skipped: number;
  failed: number;
  cancelled: number;
  pending: number;
  in_progress: number;
  total_bytes: number;
  finished: boolean;
}

export type BatchStatus = "running" | "completed" | "partial" | "failed" | "cancelled";
export type ConflictBehavior = "rename" | "skip" | "replace";

export interface Batch {
  id: string;
  created_at: string;
  quality: number;
  parallel: number;
  output_dir: string;
  conflict_behavior: ConflictBehavior;
  report_date: string | null;
  note: string | null;
  cancel_requested: boolean;
  /** Batch Drone Video Trimmer yang dibuat otomatis setelah unduhan selesai (bila diaktifkan). */
  auto_trimmer?: AutoTrimmerInfo | null;
  status: BatchStatus;
  summary: BatchSummaryData;
  jobs?: Job[];
}

export interface AutoTrimmerBatch {
  id: number;
  name: string;
  project_name: string;
  videos: number;
  started: boolean;
  final_duration: number;
}

export interface AutoTrimmerInfo {
  job_ids?: string[];
  batches?: AutoTrimmerBatch[];
  error?: string | null;
  updated_at?: string;
}

export interface DownloadOptions {
  quality: 480 | 720 | 1080;
  parallel: 1 | 2 | 3;
  conflict_behavior: ConflictBehavior;
}

export type WsMessage =
  | { type: "snapshot"; batch: Batch }
  | { type: "job"; batch_id: string; job: Job; summary: BatchSummaryData; status: BatchStatus }
  | { type: "batch"; batch_id: string; summary: BatchSummaryData; status: BatchStatus }
  | { type: "pong" };

// ---------------------------------------------------------------- Database live streaming (Strategi)
export type DbState = "connected" | "disconnected" | "error";

export interface DbConfigPublic {
  host: string;
  port: number;
  database: string;
  username: string;
  password_set: boolean;
  connect_timeout: number;
  query_timeout: number;
}

export interface DbConfigInput {
  host: string;
  port: number;
  database: string;
  username: string;
  /** null = pakai password yang tersimpan di server (.env / input sebelumnya) */
  password: string | null;
}

export interface DbStatus {
  state: DbState;
  message: string | null;
  error_kind: string | null;
  server_version: string | null;
  connected_at: string | null;
  config: DbConfigPublic;
}

export interface DbTestResult {
  ok: boolean;
  message: string;
  latency_ms?: number;
  server_version?: string | null;
  read_only?: boolean;
  warnings?: string[];
  error_kind?: string;
}

export interface DbLocation {
  id: number;
  name: string;
  category: string | null;
  order: number | null;
}

export interface LiveStreamItem {
  id: string;
  date: string | null; // YYYY-MM-DD
  time: string | null; // HH:MM
  location: string | null;
  location_id: number | null;
  location_text: string | null;
  category: string | null;
  video_title: string | null;
  video_id: string | null;
  weather: string | null;
  traffic: string | null;
  pic: string | null;
  link_live: string;
  url: string | null;
  url_valid: boolean;
  url_error: string | null;
  filename: string;
}

export interface StreamsResponse {
  items: LiveStreamItem[];
  count: number;
  truncated: boolean;
  limit: number;
}

export interface StreamFilter {
  locationId: number | null;
  start: string; // YYYY-MM-DD
  end: string;
}

export type ProbeStatus = "ready" | "live" | "upcoming" | "processing" | "unavailable" | "error" | "invalid";

export interface ProbeFormat {
  height: number;
  fps: number | null;
  ext: string | null;
  vcodec: string | null;
  filesize: number | null;
}

export interface ProbeResult {
  url: string;
  video_id?: string | null;
  status: ProbeStatus;
  downloadable: boolean;
  message: string | null;
  title?: string | null;
  channel?: string | null;
  duration?: number | null;
  thumbnail?: string | null;
  max_height?: number | null;
  formats?: ProbeFormat[];
}
