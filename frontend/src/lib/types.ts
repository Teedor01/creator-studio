export type Kind = 'image' | 'video'
export type Status = 'pending' | 'queued' | 'processing' | 'completed' | 'failed'

export interface MediaRef {
  upload_id?: string
  generation_id?: string
  index?: number
}

/** A file the user can feed into a generation: an upload or an earlier output. */
export interface Asset {
  kind: 'image' | 'video' | 'audio'
  url: string
  name?: string
  width?: number | null
  height?: number | null
  ref: MediaRef
  size?: number
  /** Set when the file was rejected. Such an asset is held in the browser only and is never sent anywhere. */
  invalid?: string
}

/** Structured error details, as returned by the backend and stored on failed jobs. */
export interface ErrorInfo {
  message: string
  code?: string | null
  category?: string | null
  status?: number | null
  upstream_status?: number | null
  upstream_message?: string | null
  details?: unknown
  hint?: string | null
  field?: string | null
  retryable?: boolean | null
  stage?: string | null
  source?: string | null          // who timed out: 'crynux' (reported by Crynux), 'studio_polling' (the studio's wait limit), 'http_request'
  timeout_kind?: string | null    // for Crynux-reported timeouts: 'queue' | 'execution' | 'result_delivery' | 'unknown'
  transient?: boolean
  attempt?: number
  attempts?: number
  task_id?: string
  error_id?: string
}

export interface MediaItem {
  index: number
  mime: string
  size_bytes: number
  width: number | null
  height: number | null
  duration: number | null
  url: string
  download_url: string
}

export interface Experiment {
  hypothesis: string
  observations: string
  worked: string
  failed: string
  created_at?: string
  updated_at?: string
}

export interface Generation {
  id: string
  kind: Kind
  mode: string
  prompt: string
  negative_prompt: string | null
  model: string
  status: Status
  phase: string | null
  crynux_task_id: string | null
  error_code: string | null
  error_message: string | null
  error_info?: (Partial<ErrorInfo> & { transient?: boolean }) | null
  media_count: number
  media: MediaItem[]
  width?: number
  height?: number
  seed?: number
  source_generation_id: string | null
  prompt_id: string | null
  is_experiment: boolean
  created_at: string
  submitted_at: string | null
  completed_at: string | null
  duration_seconds: number | null
  // detail only
  params?: { request: Record<string, any>; variant: Record<string, any> }
  submitted?: Record<string, any> | null
  raw_status?: Record<string, any> | null
  references?: { role: string; kind: string; url: string }[]
  experiment?: Experiment | null
}

export interface UploadInfo {
  id: string
  kind: 'image' | 'video' | 'audio'
  filename: string
  mime: string
  size_bytes: number
  width: number | null
  height: number | null
  url: string
}

export interface ModelEntry {
  id: string
  kind: Kind
  source: 'live' | 'documented'
  variants: { min_vram?: number; dtype?: string }[]
  capabilities: string[]
  capabilities_source: 'docs' | 'inferred'
  negative_prompt: boolean
  task_defaults: Record<string, any>
  pipeline_args?: Record<string, any> | null
  unsupported_reason?: string | null      // set when Crynux cannot run this id, even if a catalog lists it
}

export interface Catalog {
  kind: Kind
  source: 'live' | 'documented'
  models: ModelEntry[]
  error: ErrorInfo | null
}

export interface ModelsResponse {
  image: Catalog
  video: Catalog
  settings: AppSettings
}

export interface AppSettings {
  image_model: string | null
  video_model: string | null
  queue_timeout: number
  experimental_modes: boolean
}

export interface CredentialStatus {
  status: 'connected' | 'invalid' | 'not_connected'
  connected: boolean
  base_url_host: string | null
  connected_at: string | null
  validated_at: string | null
}

export interface AuthUser {
  id: string
  display_name: string | null
  provider: 'telegram' | 'legacy' | 'dev'
  telegram_username: string | null
}

export interface SessionInfo {
  user: AuthUser
  csrf_token: string
  credential: CredentialStatus
}

export interface ConfigStatus {
  configured: boolean
  has_api_key: boolean
  has_base_url: boolean
  base_url: string | null
  credential?: CredentialStatus
  task_version: string
  max_image_bytes: number
  warnings: string[]
}

export interface PromptItem {
  id: string
  title: string
  category: string
  kind: 'image' | 'video' | 'any'
  text: string
  negative_text: string | null
  notes: string | null
  is_example: boolean
  updated_at: string
}

export interface ListResponse {
  total: number
  items: Generation[]
}

export interface StudioSeed {
  prompt?: string
  negative_prompt?: string | null
  model?: string
  request?: Record<string, any>
  preset?: string
  image?: Asset
  prompt_id?: string
  mode?: string
}
