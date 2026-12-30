export type ClipCategory = 'debate' | 'situation' | 'humor' | 'highlight'
export type ClipStatus = 'new' | 'favorite' | 'archived'
export type ClipSourceType = 'LIVE' | 'VOD'
export type JobStatus = 'queued' | 'running' | 'completed' | 'failed' | 'cancelled'
export type JobType = 'live_monitor' | 'vod_analysis' | 'clip_rerender' | 'vertical_export'
export type LLMProvider = 'openai' | 'gemini' | 'anthropic' | 'ollama'

export type NavTab = 'dashboard' | 'streamers' | 'vods' | 'clips' | 'settings'

export interface Streamer {
  id: number
  login: string
  display_name: string
  twitch_user_id: string | null
  profile_image_url: string | null
  channel_url: string
  auto_monitor: boolean
  is_live: boolean
  current_stream_id: string | null
  current_title: string | null
  current_game: string | null
  viewer_count: number
  stream_started_at: string | null
  last_checked_at: string | null
  created_at: string
  updated_at: string
}

export interface VodRecord {
  id: number | null
  streamer_id: number | null
  twitch_vod_id: string | null
  url: string
  title: string
  streamer_login: string
  duration_seconds: number
  published_at: string | null
  thumbnail_url: string | null
  view_count: number
}

export interface LiveSession {
  id: string
  streamer_id: number
  streamer_login: string | null
  twitch_stream_id: string | null
  status: 'starting' | 'capturing' | 'reconnecting' | 'stopped' | 'error'
  buffer_segments_count: number
  buffer_duration_sec: number
  buffer_size_bytes: number
  chat_connected: boolean
  chat_msg_rate: number
  last_analysis_at: string | null
  clips_created: number
  error_message: string | null
  started_at: string
  updated_at: string
  ended_at: string | null
}

export interface AnalysisJob {
  id: string
  job_type: JobType
  status: JobStatus
  label: string
  streamer_id: number | null
  vod_id: number | null
  clip_id: string | null
  source_url: string | null
  stage: string
  progress: number
  range_start_sec: number | null
  range_end_sec: number | null
  clips_found: number
  error_message: string | null
  created_at: string
  started_at: string | null
  finished_at: string | null
}

export interface ClipWordToken {
  word: string
  start: number
  end: number
}

export interface Clip {
  id: string
  streamer_id: number | null
  streamer_login: string
  streamer_name: string
  job_id: string | null
  source_type: ClipSourceType
  source_id: string | null
  source_url: string | null
  title: string
  reason: string
  category: ClipCategory
  category_label: string
  ai_score: number
  llm_score: number
  chat_score: number
  audio_score: number
  peak_chat_rate: number
  peak_audio_rms: number
  transcript_excerpt: string
  words_json: ClipWordToken[]
  source_start_sec: number
  source_end_sec: number
  trim_start_offset: number
  trim_end_offset: number
  duration_sec: number
  width: number
  height: number
  file_size_bytes: number
  vertical_size_bytes: number
  has_vertical: boolean
  has_subtitles_vertical: boolean
  status: ClipStatus
  downloaded_count: number
  stream_url: string
  thumbnail_url: string
  vertical_stream_url: string | null
  created_at: string
  updated_at: string
}

export interface ClipListResponse {
  items: Clip[]
  total: number
  limit: number
  offset: number
}

export interface StorageStats {
  storage_root: string
  clips_bytes: number
  vertical_bytes: number
  thumbnails_bytes: number
  ring_buffer_bytes: number
  vod_cache_bytes: number
  exports_bytes: number
  total_used_bytes: number
  limit_bytes: number
  usage_percent: number
  disk_free_bytes: number
  clips_count: number
  is_over_limit: boolean
}

export interface DashboardOverview {
  streamers_total: number
  streamers_live: number
  active_sessions: LiveSession[]
  recent_jobs: AnalysisJob[]
  storage: StorageStats
  total_clips: number
  new_clips_count: number
}

export interface AppSettings {
  twitch_client_id: string
  twitch_client_secret_masked: string
  has_twitch_credentials: boolean
  llm_provider: LLMProvider
  llm_api_key_masked: string
  has_llm_api_key: boolean
  llm_model: string
  llm_base_url: string
  whisper_model: string
  whisper_device: string
  min_ai_score: number
  preferred_categories: ClipCategory[]
  category_weights: Record<string, number>
  min_clip_duration_sec: number
  max_clip_duration_sec: number
  context_pre_roll_sec: number
  ring_buffer_minutes: number
  live_poll_interval_sec: number
  storage_limit_gb: number
  auto_cleanup_days: number
  auto_cleanup_enabled: boolean
  updated_at: string
}
