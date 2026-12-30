export interface ApiErrorBody {
  code: string
  message: string
  request_id?: string
  retryable?: boolean
  details?: Array<{ field?: string | null; reason: string; relative_path?: string; job_id?: string }>
  job_id?: string
}
export interface Page<T> { items: T[]; next_cursor: string | null; total: number; revision: number }
export interface Session { csrf_token: string; expires_at: string }
export type ModelName = 'u2net' | 'birefnet-lite' | 'u2netp'
export interface ModelSetup {
  directory?: string
  purpose?: 'models' | 'input' | 'output'
  phase: 'idle' | 'browsing' | 'browsed' | 'downloading' | 'cancelling' | 'verifying' | 'starting' | 'done' | 'failed' | 'cancelled'
  selection?: ModelName | null
  prompt: boolean
  operation?: string
  received?: number
  bytes_per_second?: number
  total?: number
  message?: string
}
export type EngineId = 'local' | 'tencent' | 'volcengine' | 'fal' | 'photoroom'
export interface EngineStatus {
  id: EngineId
  label: string
  ready: boolean
  model_id: string | null
  model_digest: string | null
  reason?: string | null
}
export interface CredentialField {
  name: string
  label: string
  secret: boolean
  placeholder?: string
}
export interface CloudCredentialProvider {
  id: Exclude<EngineId, 'local'>
  label: string
  vendor: string
  estimate: string
  terms_url: string
  privacy_url: string
  configured: boolean
  last4?: string | null
  summary?: string | null
  fields?: CredentialField[]
  saved_at?: number | null
  tested_at?: number | null
}
export interface CloudCredentials { providers: CloudCredentialProvider[]; active_engine?: EngineId }
export interface Capabilities {
  model_setup?: ModelSetup
  folder_picker?: boolean
  desktop_directory?: string | null
  api_version: string
  capabilities_revision: number
  timezone: string
  input_formats: string[]
  output_formats: string[]
  ratios: string[]
  composition_policy: string
  layout_profile: {
    id: string
    product: {
      max_width_fraction: number
      max_height_fraction: number
      center_x_fraction: number
      center_y_fraction: number
    }
    logo: {
      anchor: string
      width_fraction: number
      margin_x_fraction: number
      margin_y_fraction: number
      opacity: number
    }
    watermark: {
      anchor: string
      width_fraction: number
      center_x_fraction: number
      center_y_fraction: number
      opacity: number
      below_product: boolean
    }
  }
  limits: { upload_bytes: number; input_pixels: number; output_pixels: number; scan_candidates: number; page_size_max: number }
  features: { cancel: boolean; retry: boolean; incremental_skip: boolean }
  runtime: {
    model_ready: boolean; worker_ready: boolean; model_id: string | null; model_digest: string | null
    pipeline_version: string; blocking_reasons: string[]; experimental_only?: boolean; model_metadata?: Record<string, unknown> | null
    engines?: EngineStatus[]; active_engine?: EngineId
  }
  model_metadata?: Record<string, unknown> | null
}
export type Role = 'background' | 'logo' | 'watermark'
export type Background = { kind: 'solid'; color: string } | { kind: 'image'; asset_id: string }
export interface AssetRef { asset_id: string }
export interface Materials { background: Background; logo: AssetRef | null; watermark: AssetRef | null }
export type Rule<T> = { mode: 'inherit' } | { mode: 'set'; value: T }
export type OverlayRule = Rule<AssetRef> | { mode: 'none' }
export interface Override { relative_path: string; background: Rule<Background>; logo: OverlayRule; watermark: OverlayRule }
export interface Upload {
  upload_id: string; original_name: string; format: string; bytes: number; width: number; height: number
  thumbnail_media_id: string | null; expires_at: string | null
}
export interface Asset extends Omit<Upload, 'upload_id'> { asset_id: string; role: Role; has_alpha: boolean }
export interface Scan {
  product_mode?: boolean; auto_number?: boolean; start_number?: number; unowned_folders?: string[]; inaccessible_paths?: string[]
  scan_id: string; status: 'queued' | 'scanning' | 'completed' | 'failed'; input_root: string
  discovered_images: number; total_images: number | null; current_directory: string | null
  directory_count: number; ignored_non_images: number; error: ApiErrorBody | null
}
export interface ScanDirectory { relative_path: string; parent_path: string | null; depth: number; direct_image_count: number; subtree_image_count: number }
export interface ScanItem {
  scan_item_id: string; relative_path: string; sequence: number; bytes: number; modified_at: string
  product_path?: string; product_number?: number | null; output_relative_path?: string
  existing?: 'new' | 'verified' | 'protected'
}
export interface ResolvedDirectory {
  relative_path: string; direct_item_count?: number; subtree_item_count?: number
  effective?: Materials | null; inherited_from?: Record<Role, string> | null
}
export interface Issue { issue_id: string; severity: 'blocking' | 'warning' | 'info'; scope: string; code: string; message: string; relative_path: string | null; field: string | null }
export interface Snapshot {
  ratio?: string; brightness?: number; engine?: string; output_format?: string; composition_policy?: string; layout_profile_id?: string
  model_id?: string | null; model_digest?: string | null; pipeline_version?: string; model_metadata?: Record<string, unknown> | null
}
export interface Plan {
  plan_id: string; revision: number
  status: 'queued' | 'preparing' | 'ready' | 'invalid' | 'failed' | 'expired' | 'consumed'
  expires_at: string | null; job_id: string | null
  summary: { existing_count?: number; protected_count?: number; candidate_count: number; excluded_asset_count: number; total_items: number; will_process: number; will_skip: number; preflight_failed_items: number; directory_count: number } | null
  snapshot: Snapshot | null
  issue_counts: { blocking: number; warning: number; info: number }
  error: ApiErrorBody | null
}
export interface Counts { total: number; pending: number; processing: number; succeeded: number; failed: number; skipped: number; cancelled: number; interrupted: number }
export interface Run {
  run_id: string; kind: string; status: string; queue_sequence: number; queue_position: number | null
  target_count: number; settled_count: number; started_at: string | null; finished_at: string | null
  active_elapsed_ms: number; created_at?: string; error?: ApiErrorBody | null
}
export interface Job {
  product_groups?: Array<{ path: string; number: number | null; total: number; settled: number; failed: number; skipped: number; active: boolean }>
  product_mode?: boolean
  display_name?: string; thumbnail_media_id?: string | null
  job_id: string; type: 'single' | 'folder'; status: string; revision: number; plan_id?: string
  created_at: string; updated_at: string; input_root?: string | null; output_root?: string
  counts: Counts; progress: { settled: number; total: number; fraction: number }
  current_run: Run | null
  can_cancel: boolean; can_retry: boolean; can_recover: boolean
  retryable_failed_count: number; recoverable_unfinished_count: number
  current_item?: { item_id: string; relative_path: string; stage: string; stage_elapsed_ms: number } | null
  snapshot?: Snapshot | null; error?: ApiErrorBody | null
}
export interface JobItem {
  skip_reason?: 'verified' | 'protected'
  product_number?: number | null; product_path?: string
  item_id: string; sequence: number; relative_path: string; status: string; stage: string | null
  attempt_count: number; last_finished_result: string | null
  input: { width: number | null; height: number | null; preview_media_id?: string | null; thumbnail_media_id: string | null } | null
  output: { width: number; height: number; format: string; relative_path: string; thumbnail_media_id: string | null; preview_media_id: string | null; content_media_id: string | null } | null
  effective_materials: Materials | null; elapsed_ms: number | null; error: ApiErrorBody | null
}
export interface JobDirectory extends ResolvedDirectory { parent_path: string | null; direct_counts: Counts; subtree_counts: Counts }
export interface Attempt { attempt_id: string; run_id: string; attempt_number: number; status: string; stage: string | null; started_at: string; finished_at: string | null; elapsed_ms: number | null; error: ApiErrorBody | null }
export interface Queue { revision: number; dispatch_state: 'open' | 'recovery_required'; recovery_generation: string | null; active_job_id: string | null; active_run_id: string | null; queued_count: number; interrupted_job_ids: string[] }
export interface Daily { date: string; timezone: string; range_start_utc: string; range_end_utc: string; processed: number; succeeded: number; failed: number; generated_at: string }
