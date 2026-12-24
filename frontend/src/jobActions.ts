import { t, tr } from './i18n.ts'
import { computed, ref, shallowReactive, shallowRef } from 'vue'
import { id, unresolvedWrites, useCommand } from './api.ts'
import type { Capabilities, Job, JobItem } from './types.ts'

export type JobActionKind = 'cancel' | 'failed' | 'items' | 'unfinished'
type SelectedFailure = Readonly<Pick<JobItem, 'item_id' | 'relative_path' | 'sequence'>>
type Features = Pick<Capabilities, 'features'> | null

type Selection = Readonly<{ kind: 'failed' | 'unfinished' }> | Readonly<{ kind: 'items'; item_ids: readonly string[] }>
export interface JobConfirmation {
  readonly jobId: string
  readonly kind: JobActionKind
  readonly title: string
  readonly path: string
  readonly body: Readonly<{ expected_revision: number; selection?: Selection }>
  readonly scope: string
  readonly consequence: string
  readonly items: readonly SelectedFailure[]
}

// Eligibility comes only from capabilities AND server flags, not inferred counts/status.
export function jobEligibility(job: Job | null, caps: Features) {
  return {
    cancel: !!caps?.features.cancel && job?.can_cancel === true,
    failed: !!caps?.features.retry && job?.can_retry === true,
    unfinished: !!caps?.features.retry && job?.can_recover === true,
  }
}

export function prepareJobConfirmation(job: Job, caps: Features, kind: JobActionKind, selected: readonly SelectedFailure[] = []): JobConfirmation | null {
  const eligible = jobEligibility(job, caps)
  if (!(kind === 'cancel' ? eligible.cancel : kind === 'unfinished' ? eligible.unfinished : eligible.failed)) return null
  const items = Object.freeze([...new Map(selected.map(item => [item.item_id, Object.freeze({ ...item })])).values()])
  if (kind === 'items' && !items.length) return null
  const selection: Selection | undefined = kind === 'cancel' ? undefined : kind === 'items'
    ? Object.freeze({ kind, item_ids: Object.freeze(items.map(item => item.item_id)) })
    : Object.freeze({ kind })
  const title = { cancel: '取消本轮处理', failed: '全部失败重试', items: '选中失败重试', unfinished: '恢复未完成项' }[kind]
  const run = job.current_run
  const remaining = run ? Math.max(0, run.target_count - run.settled_count) : null
  const scope = kind === 'cancel'
    ? `仅取消本轮 ${run?.run_id || '当前执行轮次'} 的后续处理${remaining === null ? '' : `；本轮共 ${run!.target_count} 张，已结束 ${run!.settled_count} 张，尚未结束 ${remaining} 张`}。不影响其他任务或未选中的历史项。`
    : kind === 'failed' ? `整个任务的全部失败项，共 ${job.retryable_failed_count} 张；不受当前目录、筛选或已加载页数限制。`
    : kind === 'unfinished' ? `整个任务的未完成项，共 ${job.recoverable_unfinished_count} 张：失败 ${job.counts.failed}、中断 ${job.counts.interrupted}、未开始 ${job.counts.pending}。这三个范围不是与“全部失败重试”相加的数量。`
    : `仅下列明确选中的 ${items.length} 张失败图片，包括切换筛选前已选中的图片；不增加其他失败项。`
  const consequence = kind === 'cancel'
    ? `${run?.status === 'queued' ? '排队中的本轮将立即取消。' : '当前图片完成后停止后续图片，不强行中断当前图片；实际取消数量以停止后的状态为准。'}保留原图、素材、已保存成品与历史。已取消图片不能通过“恢复未完成项”继续；如需处理，请新建任务并重新检查输出冲突。`
    : '在原任务中新建一轮，按当前优先级排队；保留原始清单、模型与规则快照、已保存成品和历史。仅处理上述范围，不选择成功、跳过或已取消项。输入与输出冲突仍须服务校验；全任务进度可能回退，本轮进度单独显示。' + (kind === 'unfinished' ? '这不是“继续等待队列”：后者只放行已排队任务，不恢复本任务。' : '')
  const scopeEn = kind === 'cancel'
    ? 'Cancel only the remaining images in this run ' + (run?.run_id || '') + '. ' + (run ? run.settled_count + ' of ' + run.target_count + ' finished. ' + remaining + ' remaining.' : '')
    : kind === 'failed' ? 'Retry all ' + job.retryable_failed_count + ' failed images in this job, regardless of current filters and loaded pages.'
    : kind === 'unfinished' ? 'Resume ' + job.recoverable_unfinished_count + ' unfinished images. Failed ' + job.counts.failed + ', interrupted ' + job.counts.interrupted + ', pending ' + job.counts.pending + '.'
    : 'Retry only the ' + items.length + ' selected failures, including selections from other filters.'
  const consequenceEn = kind === 'cancel'
    ? (run?.status === 'queued' ? 'This run will be cancelled immediately.' : 'The current image will finish before the run stops.') + ' Files and history will be kept. Cancelled images need a new job.'
    : 'A new run will use the original files, settings and model. Saved, skipped and cancelled items are excluded. Overall job progress may decrease. ' + (kind === 'unfinished' ? 'This does not release the waiting queue.' : '')
  return Object.freeze({ jobId: job.job_id, kind, title, path: `/jobs/${id(job.job_id)}/${kind === 'cancel' ? 'cancel' : 'retry'}`, body: Object.freeze({ expected_revision: job.revision, ...(selection ? { selection } : {}) }), get scope() { return t(scope, scopeEn) }, get consequence() { return t(consequence, consequenceEn) }, items: kind === 'items' ? items : Object.freeze([]) })
}

// No route/component callbacks are retained here. A pending command belongs to one
// immutable job ID even after its detail page has been unmounted.
export function createJobActions(jobId: string, settled: () => void = () => {}) {
  const command = useCommand()
  const selection = shallowRef<readonly SelectedFailure[]>([])
  const confirmation = shallowRef<JobConfirmation | null>(null)
  const message = ref('')
  const refreshVersion = ref(0)
  const locked = computed(() => command.locked.value || unresolvedWrites.size > 0)
  const editingLocked = computed(() => locked.value || confirmation.value !== null)

  function select(item: JobItem, checked: boolean, job: Job, caps: Features) {
    if (editingLocked.value || job.job_id !== jobId || !jobEligibility(job, caps).failed) return
    if (!checked) { remove(item.item_id); return }
    if (item.status !== 'failed' || selection.value.some(value => value.item_id === item.item_id)) return
    selection.value = [...selection.value, Object.freeze({ item_id: item.item_id, relative_path: item.relative_path, sequence: item.sequence })]
  }
  function remove(itemId: string) {
    if (!editingLocked.value) selection.value = selection.value.filter(item => item.item_id !== itemId)
  }
  function clearSelection() { if (!editingLocked.value) selection.value = [] }
  function prepare(job: Job, caps: Features, kind: JobActionKind) {
    if (locked.value || job.job_id !== jobId) return
    confirmation.value = prepareJobConfirmation(job, caps, kind, selection.value)
    if (confirmation.value) { message.value = ''; command.error.value = null }
  }
  function dismiss() { if (!locked.value) confirmation.value = null }
  function afterSend() {
    if (!command.locked.value && command.error.value) {
      confirmation.value = null
      message.value = command.error.value.code === 'REVISION_CONFLICT'
        ? '任务版本已变化，原请求未执行。请刷新并重新核对范围，再次明确确认；不会使用新版本自动重发。'
        : '请求未被接受。请按错误说明检查依赖、输入或输出位置，刷新并重新核对范围后再确认；不会自动提交。'
      refreshVersion.value++
    }
    settled()
  }
  async function submit() {
    const operation = confirmation.value
    if (!operation || locked.value) return
    // The confirmation (including revision) is captured, not rebuilt from polling.
    await command.execute<Job>(operation.path, operation.body, result => {
      if (result.job_id !== jobId) throw new Error('响应任务与原请求不一致，请刷新原任务核对。')
      selection.value = []
      confirmation.value = null
      message.value = operation.kind === 'cancel'
        ? result.status === 'cancelling' ? '取消请求已接受：当前图片完成后停止后续图片，已保存成品保留。' : '本轮取消已确认，已保存成品与历史保留。请以全任务状态核对其他历史项。'
        : t(operation.title + '已接受。新一轮已加入原任务，按当前优先级排队。', tr(operation.title) + ' accepted. A new run was queued for the same job.')
      refreshVersion.value++
    })
    afterSend()
  }
  async function retry() {
    if (!command.retryable.value) return
    await command.retry()
    afterSend()
  }
  function leave() {
    selection.value = []
    if (!command.locked.value) { confirmation.value = null; message.value = ''; command.error.value = null }
  }
  return { jobId, command, selection, confirmation, message, refreshVersion, locked, editingLocked, select, remove, clearSelection, prepare, dismiss, submit, retry, leave }
}

type JobActions = ReturnType<typeof createJobActions>
const contexts = shallowReactive(new Map<string, { actions: JobActions; users: number }>())
export const pendingJobActions = computed(() => [...contexts.values()].map(entry => entry.actions).filter(actions => actions.command.locked.value))
export function acquireJobActions(jobId: string) {
  function prune() {
    const entry = contexts.get(jobId)
    if (entry && !entry.users && !entry.actions.command.locked.value) contexts.delete(jobId)
  }
  let entry = contexts.get(jobId)
  if (!entry) { entry = { actions: createJobActions(jobId, prune), users: 0 }; contexts.set(jobId, entry) }
  entry.users++
  let released = false
  return { actions: entry.actions, release() {
    if (released) return
    released = true
    entry.users--
    entry.actions.leave()
    prune()
  } }
}
