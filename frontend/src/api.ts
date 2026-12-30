import { computed, reactive, ref, shallowRef } from 'vue'
import type { ApiErrorBody, Capabilities, Queue, Session } from './types'

export class ApiError extends Error {
  constructor(public body: ApiErrorBody, public status = 0) { super(body.message) }
}
export const connection = reactive({ authorized: false, initializing: true, offline: false, lastSync: '', csrf: '', error: null as ApiErrorBody | null })
export const capabilities = shallowRef<Capabilities | null>(null)
export const queue = shallowRef<Queue | null>(null)
export const runtimeReady = computed(() => {
  const runtime = capabilities.value?.runtime
  if (!runtime?.worker_ready) return false
  if (runtime.engines?.length) {
    const active = runtime.active_engine || 'local'
    return runtime.engines.some(engine => engine.id === active && engine.ready)
  }
  return !!runtime.model_ready && runtime.blocking_reasons.length === 0
})
export const id = encodeURIComponent
export const mediaUrl = (mediaId: string) => `/api/v1/media/${id(mediaId)}`
export function query(path: string, params: Record<string, string | number | boolean | null | undefined>) {
  const search = new URLSearchParams()
  for (const [key, value] of Object.entries(params)) if (value !== undefined && value !== null && value !== '') search.set(key, String(value))
  return path + (search.size ? `?${search}` : '')
}
export function asError(error: unknown): ApiErrorBody {
  return error instanceof ApiError ? error.body : { code: 'CLIENT_ERROR', message: error instanceof Error ? error.message : '操作未完成，请重新检查。', retryable: false }
}
export async function request<T>(path: string, init: RequestInit = {}, responseType: 'json' | 'blob' = 'json'): Promise<T> {
  const controller = new AbortController()
  const timeout = window.setTimeout(() => controller.abort(), 60000)
  try {
    const response = await fetch(`/api/v1${path}`, { ...init, credentials: 'same-origin', cache: 'no-store', signal: controller.signal })
    connection.offline = false
    connection.lastSync = new Date().toISOString()
    if (response.status === 401) connection.authorized = false
    if (response.ok && responseType === 'blob') return await response.blob() as T
    const payload: unknown = await response.json().catch(() => null)
    if (!response.ok) {
      const body = payload && typeof payload === 'object' && 'error' in payload ? (payload as { error: ApiErrorBody }).error : { code: `HTTP_${response.status}`, message: `本机服务返回 ${response.status}，请求未完成。`, retryable: response.status >= 500 }
      throw new ApiError({ ...body, request_id: body.request_id || response.headers.get('X-Request-ID') || undefined }, response.status)
    }
    if (payload === null) throw new ApiError({ code: 'INVALID_RESPONSE', message: '本机服务响应无法读取。写入结果未知，请重发原请求确认。', retryable: true })
    return payload as T
  } catch (error) {
    if (error instanceof ApiError) throw error
    connection.offline = true
    throw new ApiError({ code: 'NETWORK_ERROR', message: '连接中断，保留最近已知状态。写入结果可能已保存，请重试原请求，不要重复新建。', retryable: true })
  } finally { window.clearTimeout(timeout) }
}

export async function initializeSession(bootstrap: string | null) {
  connection.initializing = true
  connection.error = null
  try {
    let session: Session
    if (bootstrap) {
      try {
        session = await request<Session>('/session/exchange', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ bootstrap_token: bootstrap }) })
      } catch {
        // A lost exchange response may already have set the cookie. Never reuse the one-time token.
        session = await request<Session>('/session')
      }
    } else session = await request<Session>('/session')
    connection.csrf = session.csrf_token
    connection.authorized = true
  } catch (error) { connection.error = asError(error) }
  finally { connection.initializing = false }
}
export async function refreshSystem() {
  const [nextCapabilities, nextQueue] = await Promise.all([request<Capabilities>('/capabilities'), request<Queue>('/queue')])
  capabilities.value = nextCapabilities
  queue.value = nextQueue
}

type PendingCommand = { path: string; key: string; body: string | FormData; accept: (result: unknown) => void | Promise<void> }
export const unresolvedWrites = reactive(new Set<string>())
export function useCommand() {
  const busy = ref(false)
  const error = shallowRef<ApiErrorBody | null>(null)
  const retained = shallowRef<PendingCommand | null>(null)
  const locked = computed(() => busy.value || retained.value !== null)
  const retryable = computed(() => retained.value !== null && !busy.value)
  async function send(command: PendingCommand) {
    if (busy.value) return
    busy.value = true
    // Other writes must also wait while the first response is still in flight.
    unresolvedWrites.add(command.key)
    error.value = null
    let result: unknown
    try {
      const headers: Record<string, string> = { 'Idempotency-Key': command.key, 'X-CSRF-Token': connection.csrf }
      if (typeof command.body === 'string') headers['Content-Type'] = 'application/json'
      result = await request(command.path, { method: 'POST', headers, body: command.body })
    } catch (cause) {
      const failure = asError(cause)
      error.value = failure
      const needsNewConfirmation = ['REVISION_CONFLICT', 'RECOVERY_STATE_CHANGED'].includes(failure.code)
      if (!needsNewConfirmation && (failure.retryable || ['REQUEST_IN_PROGRESS', 'CSRF_INVALID'].includes(failure.code) || (cause instanceof ApiError && cause.status === 401))) {
        retained.value = command
        unresolvedWrites.add(command.key)
      } else { retained.value = null; unresolvedWrites.delete(command.key) }
      busy.value = false
      return
    }
    retained.value = null
    unresolvedWrites.delete(command.key)
    busy.value = false
    try { await command.accept(result) } catch (cause) { error.value = asError(cause) }
  }
  async function execute<T>(path: string, data: unknown | FormData, accept: (result: T) => void | Promise<void>) {
    if (locked.value || unresolvedWrites.size > 0) return
    // Capture bytes/JSON and UUID exactly once for this explicit user operation.
    const body = data instanceof FormData ? new FormData() : JSON.stringify(data)
    if (data instanceof FormData && body instanceof FormData) for (const [key, value] of data.entries()) body.append(key, value)
    await send({ path, body, key: crypto.randomUUID(), accept: result => accept(result as T) })
  }
  async function retry() {
    if (!retained.value || busy.value) return
    if (!connection.authorized || error.value?.code === 'CSRF_INVALID') {
      await initializeSession(null)
      if (!connection.authorized) return
    }
    await send(retained.value)
  }
  return { busy, error, locked, retryable, execute, retry }
}
