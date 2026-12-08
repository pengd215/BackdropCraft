import { computed, onActivated, onBeforeUnmount, onDeactivated, onMounted, ref, shallowRef, watch, type Ref } from 'vue'
import { asError, connection, request } from './api.ts'
import type { ApiErrorBody, Page } from './types'

export function usePoll(task: () => Promise<void>, enabled: () => boolean = () => true) {
  const error = shallowRef<ApiErrorBody | null>(null)
  let timer: number | undefined
  let active = false
  let running = false
  async function tick() {
    if (!active || running) return
    running = true
    try { if (connection.authorized && enabled()) { await task(); error.value = null } } catch (cause) { error.value = asError(cause) }
    finally {
      running = false
      if (active) timer = window.setTimeout(tick, document.hidden ? 4000 : 1000)
    }
  }
  function start() { if (active) return; active = true; void tick() }
  function stop() { active = false; window.clearTimeout(timer) }
  function visibility() { if (active && !running) { window.clearTimeout(timer); void tick() } }
  onMounted(() => { document.addEventListener('visibilitychange', visibility); start() })
  onActivated(start)
  onDeactivated(stop)
  onBeforeUnmount(() => { stop(); document.removeEventListener('visibilitychange', visibility) })
  return { error, refresh: async () => { if (!running) { window.clearTimeout(timer); await tick() } } }
}

// Pages use opaque server cursors. Refresh the number of pages the user has opened,
// deduplicate live read models, and reject responses belonging to an old filter.
export function usePager<T>(url: Ref<string>, key: (item: T) => string) {
  const items = shallowRef<T[]>([])
  const next = ref<string | null>(null)
  const total = ref<number | null>(null)
  const loading = ref(false)
  const error = shallowRef<ApiErrorBody | null>(null)
  let generation = 0
  let pages = 1
  function endpoint(base: string, cursor: string | null) {
    return `${base}${base.includes('?') ? '&' : '?'}limit=50${cursor ? `&cursor=${encodeURIComponent(cursor)}` : ''}`
  }
  async function load(mode: 'first' | 'more' | 'refresh' = 'first') {
    if (!url.value || loading.value) return
    if (mode === 'more' && !next.value) return
    const stamp = generation
    const base = url.value
    const targetPages = mode === 'refresh' ? pages : 1
    let cursor = mode === 'more' ? next.value : null
    let collected: T[] = mode === 'more' ? [...items.value] : []
    let response: Page<T> | null = null
    let readPages = 0
    const seenCursors = new Set<string>(cursor ? [cursor] : [])
    loading.value = true
    try {
      for (let page = 0; page < targetPages; page++) {
        response = await request<Page<T>>(endpoint(base, cursor))
        if (stamp !== generation) return
        collected.push(...response.items)
        readPages++
        cursor = response.next_cursor
        if (!cursor) break
        if (seenCursors.has(cursor)) throw new Error('分页游标重复，请刷新列表。')
        seenCursors.add(cursor)
      }
      if (!response) return
      collected = [...new Map(collected.map(item => [key(item), item])).values()]
      items.value = collected
      next.value = cursor
      total.value = response.total
      pages = mode === 'more' ? pages + 1 : readPages
      error.value = null
    } catch (cause) { if (stamp === generation) error.value = asError(cause) }
    finally { if (stamp === generation) loading.value = false }
  }
  watch(url, () => {
    generation++
    items.value = []; next.value = null; total.value = null; pages = 1; loading.value = false; error.value = null
    void load()
  }, { immediate: true })
  // Explicit command completion must invalidate reads that began before the write.
  function reload() { generation++; loading.value = false; return load('refresh') }
  return { items, next, total, loading, error, load, reload, more: () => load('more'), refresh: () => load('refresh'), count: computed(() => items.value.length) }
}

export async function allPages<T>(path: string): Promise<T[]> {
  const items: T[] = []
  let cursor: string | null = null
  const seen = new Set<string>()
  do {
    const page: Page<T> = await request(`${path}${path.includes('?') ? '&' : '?'}limit=200${cursor ? `&cursor=${encodeURIComponent(cursor)}` : ''}`)
    items.push(...page.items)
    cursor = page.next_cursor
    if (cursor && seen.has(cursor)) throw new Error('分页游标重复，不能确认完整清单。')
    if (cursor) seen.add(cursor)
  } while (cursor)
  return items
}
