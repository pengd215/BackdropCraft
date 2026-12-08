import { beforeEach, test } from 'node:test'
import assert from 'node:assert/strict'
import { effectScope, nextTick, ref } from 'vue'
import { connection, initializeSession, unresolvedWrites, useCommand } from '../src/api.ts'
import { usePager } from '../src/composables.ts'

const json = (value: unknown, status = 200) => new Response(JSON.stringify(value), { status, headers: { 'Content-Type': 'application/json' } })

beforeEach(() => {
  Object.assign(globalThis, { window: globalThis })
  Object.assign(connection, { authorized: true, csrf: 'test-csrf', offline: false, initializing: false, error: null })
  unresolvedWrites.clear()
})

test('network retries preserve JSON bytes and the original idempotency key', async () => {
  const sent: RequestInit[] = []
  globalThis.fetch = async (_, init) => {
    sent.push(init!)
    if (sent.length === 1) throw new TypeError('offline')
    return json({ job_id: 'job_test' }, 201)
  }
  const command = useCommand()
  const draft = { plan_id: 'pln_test', acknowledge_warning_ids: ['warning_1'] }
  let result: unknown
  await command.execute('/jobs', draft, value => { result = value })
  assert.equal(command.locked.value, true)
  assert.equal(unresolvedWrites.size, 1)
  draft.plan_id = 'changed'
  draft.acknowledge_warning_ids.push('changed')
  await command.retry()
  assert.equal(sent[0].body, sent[1].body)
  assert.deepEqual(sent[0].headers, sent[1].headers)
  assert.equal((sent[1].headers as Record<string, string>)['X-CSRF-Token'], 'test-csrf')
  assert.equal(JSON.parse(String(sent[1].body)).plan_id, 'pln_test')
  assert.equal(command.locked.value, false)
  assert.equal(unresolvedWrites.size, 0)
  assert.deepEqual(result, { job_id: 'job_test' })
})

test('upload retries retain the original file rather than a changed form', async () => {
  const sent: RequestInit[] = []
  globalThis.fetch = async (_, init) => {
    sent.push(init!)
    if (sent.length === 1) throw new TypeError('lost response')
    return json({ upload_id: 'upl_test' }, 201)
  }
  const form = new FormData()
  form.append('file', new Blob(['original']), 'product.png')
  const command = useCommand()
  await command.execute('/uploads', form, () => {})
  form.set('file', new Blob(['changed']), 'another.png')
  await command.retry()
  const file = (sent[1].body as FormData).get('file') as File
  assert.equal(file.name, 'product.png')
  assert.equal(await file.text(), 'original')
  assert.deepEqual(sent[0].headers, sent[1].headers)
})

test('definitive validation rejection unlocks the draft', async () => {
  globalThis.fetch = async () => json({ error: { code: 'INVALID_REQUEST', message: 'invalid', retryable: false } }, 422)
  const command = useCommand()
  await command.execute('/jobs', {}, () => assert.fail('must not accept'))
  assert.equal(command.error.value?.code, 'INVALID_REQUEST')
  assert.equal(command.retryable.value, false)
  assert.equal(command.locked.value, false)
  assert.equal(unresolvedWrites.size, 0)
})

test('expired session reuses the write key but refreshes CSRF', async () => {
  const sent: RequestInit[] = []
  globalThis.fetch = async (url, init) => {
    if (String(url).endsWith('/session')) return json({ csrf_token: 'renewed-csrf' })
    sent.push(init!)
    return sent.length === 1
      ? json({ error: { code: 'SESSION_REQUIRED', message: 'expired', retryable: false } }, 401)
      : json({ job_id: 'job_test' }, 201)
  }
  const command = useCommand()
  await command.execute('/jobs', { plan_id: 'pln_test' }, () => {})
  assert.equal(connection.authorized, false)
  await command.retry()
  assert.equal(connection.authorized, true)
  const [first, second] = sent.map(item => item.headers as Record<string, string>)
  assert.equal(first['Idempotency-Key'], second['Idempotency-Key'])
  assert.equal(second['X-CSRF-Token'], 'renewed-csrf')
  assert.equal(command.locked.value, false)
})

test('lost bootstrap exchange checks the cookie session without replaying the token', async () => {
  const paths: string[] = []
  globalThis.fetch = async url => {
    paths.push(String(url))
    if (paths.length === 1) throw new TypeError('lost exchange response')
    return json({ csrf_token: 'restored-csrf' })
  }
  await initializeSession('synthetic-test-token')
  assert.deepEqual(paths, ['/api/v1/session/exchange', '/api/v1/session'])
  assert.equal(connection.csrf, 'restored-csrf')
  assert.equal(connection.authorized, true)
})

test('unreadable successful response keeps the original command for reconciliation', async () => {
  globalThis.fetch = async () => new Response('not-json', { status: 201 })
  const command = useCommand()
  await command.execute('/jobs', { plan_id: 'pln_test' }, () => assert.fail('must not accept'))
  assert.equal(command.error.value?.code, 'INVALID_RESPONSE')
  assert.equal(command.retryable.value, true)
  assert.equal(unresolvedWrites.size, 1)
})

test('post-command reload invalidates an older in-flight page instead of being skipped', async () => {
  const pending: Array<(value: Response) => void> = []
  globalThis.fetch = async () => new Promise<Response>(resolve => { pending.push(resolve) })
  const scope = effectScope()
  const pager = scope.run(() => usePager(ref('/jobs/job_a/items'), (item: { item_id: string }) => item.item_id))!
  const reloading = pager.reload()
  assert.equal(pending.length, 2)
  pending[1](json({ items: [{ item_id: 'new_state' }], total: 1, revision: 2, next_cursor: null }))
  await reloading
  pending[0](json({ items: [{ item_id: 'stale_state' }], total: 1, revision: 1, next_cursor: null }))
  await new Promise(resolve => setImmediate(resolve))
  assert.deepEqual(pager.items.value, [{ item_id: 'new_state' }])
  assert.equal(pager.loading.value, false)
  scope.stop()
})

test('post-command reload preserves opened page count and filters still reset cursor scope', async () => {
  const paths: string[] = []
  globalThis.fetch = async url => {
    const path = String(url)
    paths.push(path)
    const last = path.includes('cursor=next')
    return json({ items: [{ item_id: last ? 'item_second' : 'item_first' }], total: 2, revision: 1, next_cursor: last ? null : 'next' })
  }
  const scope = effectScope()
  const endpoint = ref('/jobs/job_a/items?status=failed')
  const pager = scope.run(() => usePager(endpoint, (item: { item_id: string }) => item.item_id))!
  await new Promise(resolve => setImmediate(resolve))
  await pager.more()
  assert.equal(pager.items.value.length, 2)
  await pager.reload()
  assert.equal(pager.items.value.length, 2)
  assert.deepEqual(paths.slice(2), ['/api/v1/jobs/job_a/items?status=failed&limit=50', '/api/v1/jobs/job_a/items?status=failed&limit=50&cursor=next'])
  endpoint.value = '/jobs/job_a/items?directory=other'
  await nextTick()
  await new Promise(resolve => setImmediate(resolve))
  assert.equal(pager.items.value.length, 1)
  assert.equal(paths.at(-1), '/api/v1/jobs/job_a/items?directory=other&limit=50')
  scope.stop()
})
