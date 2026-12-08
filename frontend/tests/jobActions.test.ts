import { beforeEach, test } from 'node:test'
import assert from 'node:assert/strict'
import { connection, unresolvedWrites, useCommand } from '../src/api.ts'
import { acquireJobActions, createJobActions, jobEligibility, pendingJobActions, prepareJobConfirmation } from '../src/jobActions.ts'
import type { Job, JobItem } from '../src/types.ts'

const caps = { features: { cancel: true, retry: true, incremental_skip: false } }
const json = (value: unknown, status = 200) => new Response(JSON.stringify(value), { status, headers: { 'Content-Type': 'application/json' } })
function job(overrides: Partial<Job> = {}): Job {
  return {
    job_id: 'job_original', type: 'folder', status: 'interrupted', revision: 40,
    created_at: '2026-12-07T12:00:00Z', updated_at: '2026-12-07T12:01:00Z',
    counts: { total: 8, pending: 2, processing: 0, succeeded: 1, failed: 2, skipped: 1, cancelled: 1, interrupted: 1 },
    progress: { settled: 4, total: 8, fraction: 0.5 },
    current_run: { run_id: 'run_initial', kind: 'initial', status: 'interrupted', queue_sequence: 1, queue_position: null, target_count: 8, settled_count: 4, started_at: null, finished_at: null, active_elapsed_ms: 1000 },
    can_cancel: false, can_retry: true, can_recover: true, retryable_failed_count: 2, recoverable_unfinished_count: 5,
    ...overrides,
  }
}
function item(itemId: string, status = 'failed'): JobItem {
  return { item_id: itemId, relative_path: `目录/${itemId}.png`, sequence: 2, status, stage: null, attempt_count: 1, last_finished_result: 'failed', input: null, output: null, effective_materials: null, elapsed_ms: null, error: null }
}

beforeEach(() => {
  Object.assign(globalThis, { window: globalThis })
  Object.assign(connection, { authorized: true, csrf: 'test-csrf', offline: false })
  unresolvedWrites.clear()
})

test('each command requires both its capability and the explicit server flag', () => {
  const allowed = job({ can_cancel: true })
  assert.deepEqual(jobEligibility(allowed, caps), { cancel: true, failed: true, unfinished: true })
  assert.deepEqual(jobEligibility(allowed, null), { cancel: false, failed: false, unfinished: false })
  assert.deepEqual(jobEligibility(allowed, { features: { cancel: false, retry: false, incremental_skip: false } }), { cancel: false, failed: false, unfinished: false })
  assert.deepEqual(jobEligibility(job({ can_cancel: false, can_retry: false, can_recover: false }), caps), { cancel: false, failed: false, unfinished: false })
  assert.equal(prepareJobConfirmation(allowed, { features: { ...caps.features, retry: false } }, 'unfinished'), null)
  assert.equal(prepareJobConfirmation(job({ can_retry: false }), caps, 'failed'), null)
  // Counts and a familiar status cannot substitute for missing server flags.
  assert.equal(jobEligibility({ ...allowed, can_retry: undefined } as unknown as Job, caps).failed, false)
})

test('recovery remains available with zero failed images and never selects cancelled items', () => {
  const current = job({ can_retry: false, retryable_failed_count: 0, recoverable_unfinished_count: 3 })
  current.counts.failed = 0
  assert.deepEqual(jobEligibility(current, caps), { cancel: false, failed: false, unfinished: true })
  const confirmation = prepareJobConfirmation(current, caps, 'unfinished')!
  assert.deepEqual(confirmation.body, { expected_revision: 40, selection: { kind: 'unfinished' } })
  assert.match(confirmation.scope, /共 3 张：失败 0、中断 1、未开始 2/)
  assert.match(confirmation.consequence, /不选择成功、跳过或已取消项/)
  assert.match(confirmation.consequence, /不是“继续等待队列”/)
})

test('failed, selected failures and unfinished produce distinct contract bodies', () => {
  const current = job()
  assert.deepEqual(prepareJobConfirmation(current, caps, 'failed')!.body, { expected_revision: 40, selection: { kind: 'failed' } })
  assert.deepEqual(prepareJobConfirmation(current, caps, 'unfinished')!.body, { expected_revision: 40, selection: { kind: 'unfinished' } })
  const selected = prepareJobConfirmation(current, caps, 'items', [item('itm_a'), item('itm_a'), item('itm_b')])!
  assert.deepEqual(selected.body, { expected_revision: 40, selection: { kind: 'items', item_ids: ['itm_a', 'itm_b'] } })
  assert.equal(selected.path, '/jobs/job_original/retry')
  assert.equal(prepareJobConfirmation(current, caps, 'items', []), null)
  assert.match(prepareJobConfirmation(current, caps, 'failed')!.scope, /整个任务.*2 张.*不受当前目录/)
})

test('confirmation freezes item IDs, displayed paths, counts and revision before sending', () => {
  const current = job()
  const selected = [item('itm_a')]
  const confirmation = prepareJobConfirmation(current, caps, 'items', selected)!
  selected[0].relative_path = 'changed.png'
  selected.push(item('itm_b'))
  current.revision = 99
  current.retryable_failed_count = 999
  assert.equal(confirmation.body.expected_revision, 40)
  assert.equal(confirmation.items[0].relative_path, '目录/itm_a.png')
  assert.deepEqual(confirmation.body.selection, { kind: 'items', item_ids: ['itm_a'] })
  assert.ok(Object.isFrozen(confirmation.body.selection))
  assert.ok(Object.isFrozen(confirmation.items))
  assert.match(confirmation.scope, /仅下列明确选中的 1 张/)
})

test('selection is explicit, deduplicated, unaffected by filtered/polled items and never selects other states', () => {
  const actions = createJobActions('job_original')
  const current = job()
  for (const state of ['pending', 'interrupted', 'cancelled', 'succeeded', 'skipped', 'processing']) actions.select(item(state, state), true, current, caps)
  actions.select(item('itm_a'), true, current, caps)
  actions.select(item('itm_a'), true, current, caps)
  actions.select(item('itm_b'), true, current, caps)
  // A new filtered page and a newer job read do not replace the explicit selection.
  const polled = job({ revision: 41, retryable_failed_count: 20 })
  actions.prepare(polled, caps, 'items')
  assert.deepEqual(actions.confirmation.value!.body, { expected_revision: 41, selection: { kind: 'items', item_ids: ['itm_a', 'itm_b'] } })
  actions.select(item('newly_visible'), true, polled, caps)
  actions.remove('itm_a')
  assert.equal(actions.selection.value.length, 2, 'confirmation locks edits')
  actions.dismiss()
  actions.remove('itm_a')
  assert.deepEqual(actions.selection.value.map(value => value.item_id), ['itm_b'])
})

test('network retry preserves frozen selection/revision/key despite polling, changed flags and filters', async () => {
  const sent: { path: string; init: RequestInit }[] = []
  globalThis.fetch = async (path, init) => {
    sent.push({ path: String(path), init: init! })
    if (sent.length === 1) throw new TypeError('response lost')
    return json(job({ revision: 42, status: 'queued' }), 202)
  }
  const actions = createJobActions('job_original')
  const current = job()
  actions.select(item('itm_a'), true, current, caps)
  actions.prepare(current, caps, 'items')
  await actions.submit()
  assert.equal(actions.command.retryable.value, true)
  current.revision = 101
  current.retryable_failed_count = 9
  current.can_retry = false
  actions.select(item('itm_added_by_poll'), true, current, caps)
  actions.prepare(current, caps, 'unfinished')
  await actions.submit()
  await actions.retry()
  assert.equal(sent.length, 2)
  assert.equal(sent[0].path, sent[1].path)
  assert.equal(sent[0].init.body, sent[1].init.body)
  assert.deepEqual(sent[0].init.headers, sent[1].init.headers)
  assert.deepEqual(JSON.parse(String(sent[1].init.body)), { expected_revision: 40, selection: { kind: 'items', item_ids: ['itm_a'] } })
  assert.equal(actions.selection.value.length, 0)
  assert.equal(actions.confirmation.value, null)
  assert.equal(actions.refreshVersion.value, 1)
  assert.equal(unresolvedWrites.size, 0)
})

test('revision conflict refreshes but requires a fresh explicit scope confirmation, never auto resends', async () => {
  const sent: RequestInit[] = []
  globalThis.fetch = async (_, init) => {
    sent.push(init!)
    // Even an incorrectly broad retryable hint must not replay a stale revision.
    return json({ error: { code: 'REVISION_CONFLICT', message: 'stale', retryable: true } }, 409)
  }
  const actions = createJobActions('job_original')
  const current = job()
  actions.select(item('itm_a'), true, current, caps)
  actions.prepare(current, caps, 'items')
  current.revision = 41
  await actions.submit()
  assert.equal(actions.confirmation.value, null)
  assert.equal(actions.command.retryable.value, false)
  assert.equal(actions.refreshVersion.value, 1)
  assert.match(actions.message.value, /再次明确确认/)
  assert.match(actions.message.value, /不会使用新版本自动重发/)
  await actions.submit()
  await actions.retry()
  assert.equal(sent.length, 1)
  actions.prepare(current, caps, 'items')
  assert.deepEqual(actions.confirmation.value!.body, { expected_revision: 41, selection: { kind: 'items', item_ids: ['itm_a'] } })
  assert.notEqual(actions.confirmation.value!.body.expected_revision, JSON.parse(String(sent[0].body)).expected_revision)
  assert.equal(sent.length, 1, 'preparing a confirmation does not submit it')
})

test('a network replay that returns a revision conflict stops without broadening the selection', async () => {
  const sent: RequestInit[] = []
  globalThis.fetch = async (_, init) => {
    sent.push(init!)
    if (sent.length === 1) throw new TypeError('offline')
    return json({ error: { code: 'REVISION_CONFLICT', message: 'stale', retryable: false } }, 409)
  }
  const actions = createJobActions('job_original')
  const current = job()
  actions.select(item('itm_a'), true, current, caps)
  actions.prepare(current, caps, 'items')
  await actions.submit()
  current.revision = 99
  current.retryable_failed_count = 30
  await actions.retry()
  assert.equal(sent[0].body, sent[1].body)
  assert.deepEqual(sent[0].headers, sent[1].headers)
  assert.equal(actions.command.retryable.value, false)
  assert.equal(actions.confirmation.value, null)
  actions.prepare(current, caps, 'items')
  assert.deepEqual(actions.confirmation.value!.body, { expected_revision: 99, selection: { kind: 'items', item_ids: ['itm_a'] } })
  assert.equal(sent.length, 2)
})

test('all-failed and recovery scopes retain the confirmed version even if counts grow before sending', async () => {
  for (const kind of ['failed', 'unfinished'] as const) {
    const sent: RequestInit[] = []
    globalThis.fetch = async (_, init) => { sent.push(init!); return json(job({ status: 'queued' }), 202) }
    const actions = createJobActions('job_original')
    const current = job()
    actions.prepare(current, caps, kind)
    const originalScope = actions.confirmation.value!.scope
    current.revision = 99
    current.retryable_failed_count = 30
    current.recoverable_unfinished_count = 60
    assert.equal(actions.confirmation.value!.scope, originalScope)
    await actions.submit()
    assert.deepEqual(JSON.parse(String(sent[0].body)), { expected_revision: 40, selection: { kind } })
  }
})

test('in-progress response can only retry the same command and cannot expand to all failures', async () => {
  const sent: RequestInit[] = []
  globalThis.fetch = async (_, init) => { sent.push(init!); return json({ error: { code: 'REQUEST_IN_PROGRESS', message: 'pending', retryable: false } }, 409) }
  const actions = createJobActions('job_original')
  actions.select(item('itm_a'), true, job(), caps)
  actions.prepare(job(), caps, 'items')
  await actions.submit()
  actions.prepare(job({ revision: 50 }), caps, 'failed')
  await actions.retry()
  assert.equal(sent.length, 2)
  assert.equal(sent[0].body, sent[1].body)
  assert.deepEqual(sent[0].headers, sent[1].headers)
  assert.equal(actions.confirmation.value!.kind, 'items')
})

test('definitive output conflict keeps selected IDs for review but removes confirmation and never auto resends', async () => {
  let writes = 0
  globalThis.fetch = async () => { writes++; return json({ error: { code: 'OUTPUT_CONFLICT', message: 'unknown output', retryable: false } }, 409) }
  const actions = createJobActions('job_original')
  actions.select(item('itm_a'), true, job(), caps)
  actions.prepare(job(), caps, 'items')
  await actions.submit()
  assert.equal(actions.command.locked.value, false)
  assert.equal(actions.confirmation.value, null)
  assert.equal(actions.selection.value[0].item_id, 'itm_a')
  assert.equal(actions.refreshVersion.value, 1)
  await actions.submit()
  assert.equal(writes, 1)
})

test('all other writes are locked while the first write is in flight and while its outcome is uncertain', async () => {
  let rejectFirst!: (error: Error) => void
  let writes = 0
  globalThis.fetch = async () => { writes++; return new Promise<Response>((_, reject) => { rejectFirst = reject }) }
  const actions = createJobActions('job_original')
  actions.prepare(job(), caps, 'unfinished')
  const sending = actions.submit()
  assert.equal(unresolvedWrites.size, 1)
  const other = useCommand()
  await other.execute('/queue/confirm-recovery', { expected_revision: 8 }, () => assert.fail('must stay locked'))
  assert.equal(writes, 1)
  rejectFirst(new TypeError('lost response'))
  await sending
  await other.execute('/jobs', {}, () => assert.fail('must stay locked'))
  assert.equal(writes, 1)
  assert.equal(actions.command.retryable.value, true)
})

test('queued cancellation sends only expected_revision and accepts 200 without deleting history', async () => {
  const current = job({ status: 'queued', can_cancel: true, can_retry: false, can_recover: false })
  current.current_run = { ...current.current_run!, status: 'queued', target_count: 2, settled_count: 0 }
  const confirmation = prepareJobConfirmation(current, caps, 'cancel')!
  assert.equal(confirmation.path, '/jobs/job_original/cancel')
  assert.deepEqual(confirmation.body, { expected_revision: 40 })
  assert.match(confirmation.scope, /本轮共 2 张，已结束 0 张，尚未结束 2 张/)
  assert.match(confirmation.consequence, /立即取消.*保留原图、素材、已保存成品与历史/)
  globalThis.fetch = async (_, init) => { assert.deepEqual(JSON.parse(String(init!.body)), { expected_revision: 40 }); return json(job({ status: 'cancelled' }), 200) }
  const actions = createJobActions('job_original')
  actions.prepare(current, caps, 'cancel')
  await actions.submit()
  assert.match(actions.message.value, /取消已确认/)
  assert.equal(actions.refreshVersion.value, 1)
})

test('active cancellation accepts 202 and clearly waits until the current image finishes', async () => {
  const current = job({ status: 'running', can_cancel: true })
  current.current_run = { ...current.current_run!, status: 'running' }
  const confirmation = prepareJobConfirmation(current, caps, 'cancel')!
  assert.match(confirmation.consequence, /当前图片完成后停止后续图片，不强行中断当前图片/)
  globalThis.fetch = async () => json(job({ status: 'cancelling' }), 202)
  const actions = createJobActions('job_original')
  actions.prepare(current, caps, 'cancel')
  await actions.submit()
  assert.match(actions.message.value, /当前图片完成后停止后续图片，已保存成品保留/)
})

test('leaving a resolved detail clears selections and unsent confirmation without submitting', () => {
  const first = acquireJobActions('job_original')
  first.actions.select(item('itm_a'), true, job(), caps)
  first.actions.prepare(job(), caps, 'items')
  first.release()
  assert.equal(first.actions.selection.value.length, 0)
  assert.equal(first.actions.confirmation.value, null)
  const second = acquireJobActions('job_original')
  assert.notEqual(first.actions, second.actions)
  assert.equal(second.actions.selection.value.length, 0)
  second.release()
})

test('route switch retains only the unresolved original-job command and never applies it to the new job', async () => {
  const sent: { path: string; init: RequestInit }[] = []
  globalThis.fetch = async (path, init) => {
    sent.push({ path: String(path), init: init! })
    if (sent.length === 1) throw new TypeError('lost response')
    return json(job({ status: 'queued' }), 202)
  }
  const original = acquireJobActions('job_original')
  original.actions.select(item('itm_a'), true, job(), caps)
  original.actions.prepare(job(), caps, 'items')
  await original.actions.submit()
  original.release()
  assert.equal(original.actions.selection.value.length, 0)
  assert.equal(pendingJobActions.value[0].jobId, 'job_original')
  const other = acquireJobActions('job_other')
  other.actions.prepare(job({ job_id: 'job_other' }), caps, 'unfinished')
  assert.equal(other.actions.confirmation.value, null)
  await other.actions.submit()
  const reopened = acquireJobActions('job_original')
  assert.equal(reopened.actions, original.actions)
  assert.equal(reopened.actions.confirmation.value!.items[0].item_id, 'itm_a')
  await reopened.actions.retry()
  assert.equal(sent.length, 2)
  assert.equal(sent[1].path, '/api/v1/jobs/job_original/retry')
  assert.equal(sent[0].init.body, sent[1].init.body)
  assert.deepEqual(sent[0].init.headers, sent[1].init.headers)
  assert.equal(other.actions.refreshVersion.value, 0)
  assert.equal(pendingJobActions.value.length, 0)
  reopened.release(); other.release()
})

test('a response arriving after leaving its detail never becomes the new detail context', async () => {
  let respond!: (response: Response) => void
  globalThis.fetch = async () => new Promise<Response>(resolve => { respond = resolve })
  const original = acquireJobActions('job_original')
  original.actions.prepare(job(), caps, 'failed')
  const sending = original.actions.submit()
  original.release()
  const other = acquireJobActions('job_other')
  respond(json(job({ status: 'queued' }), 202))
  await sending
  assert.equal(other.actions.message.value, '')
  assert.equal(other.actions.refreshVersion.value, 0)
  assert.equal(pendingJobActions.value.length, 0)
  const reopened = acquireJobActions('job_original')
  assert.notEqual(reopened.actions, original.actions, 'resolved detached context is discarded')
  reopened.release(); other.release()
})

test('opening details, selecting, preparing and dismissing never auto recovers or submits', () => {
  let calls = 0
  globalThis.fetch = async () => { calls++; return json(job()) }
  const actions = createJobActions('job_original')
  actions.select(item('itm_a'), true, job(), caps)
  actions.prepare(job(), caps, 'unfinished')
  actions.dismiss()
  assert.equal(calls, 0)
  assert.equal(actions.refreshVersion.value, 0)
})
