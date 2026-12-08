<script setup lang="ts">
import { computed, nextTick, onBeforeUnmount, ref, shallowRef, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { asError, capabilities, connection, id, query, refreshSystem, request } from '../api'
import { usePager, usePoll } from '../composables'
import { acquireJobActions, jobEligibility, type JobActionKind } from '../jobActions'
import { dateTime, elapsed, label, materialText, outputPath } from '../format'
import type { ApiErrorBody, Attempt, Job, JobDirectory, JobItem, Run } from '../types'
import ErrorNotice from '../components/ErrorNotice.vue'
import MediaPreview from '../components/MediaPreview.vue'
import Pager from '../components/Pager.vue'
import ProgressSummary from '../components/ProgressSummary.vue'
import ResolvedRules from '../components/ResolvedRules.vue'
import StatusBadge from '../components/StatusBadge.vue'
const route = useRoute()
const router = useRouter()
// App keys details by route.path. Capture identity so late reads/writes cannot
// target whichever job happens to occupy the router later.
const jobId = String(route.params.id)
const base = computed(() => `/jobs/${id(jobId)}`)
let disposed = false
const isCurrentPage = () => !disposed && String(route.params.id) === jobId
const job = shallowRef<Job | null>(null)
const lease = acquireJobActions(jobId)
const operations = lease.actions
const eligible = computed(() => jobEligibility(job.value, capabilities.value))
const refreshingAction = ref(false)
const refreshActionError = shallowRef<ApiErrorBody | null>(null)
const actionLocked = computed(() => operations.locked.value || refreshingAction.value || !!refreshActionError.value || !connection.authorized)
const selectionLocked = computed(() => actionLocked.value || operations.editingLocked.value)
const confirmationHeading = ref<HTMLElement | null>(null)
let confirmationTrigger: HTMLElement | null = null
async function prepareAction(kind: JobActionKind, event: Event) {
  if (!job.value || actionLocked.value) return
  confirmationTrigger = event.currentTarget as HTMLElement
  operations.prepare(job.value, capabilities.value, kind)
  await nextTick()
  confirmationHeading.value?.focus()
}
function dismissAction() { operations.dismiss(); confirmationTrigger?.focus() }
function selectFailure(item: JobItem, event: Event) {
  if (job.value && !selectionLocked.value) operations.select(item, (event.target as HTMLInputElement).checked, job.value, capabilities.value)
}
onBeforeUnmount(() => { disposed = true; lease.release() })
const status = ref('')
const directory = ref('')
const includeDescendants = ref(false)
const statuses = ['pending', 'processing', 'succeeded', 'failed', 'skipped', 'cancelled', 'interrupted']
const items = usePager<JobItem>(computed(() => query(`${base.value}/items`, { status: status.value, directory: directory.value, include_descendants: directory.value ? includeDescendants.value : undefined })), item => item.item_id)
const directories = usePager<JobDirectory>(computed(() => `${base.value}/directories`), item => item.relative_path)
const runs = usePager<Run>(computed(() => `${base.value}/runs`), run => run.run_id)
const selectedId = computed(() => isCurrentPage() && typeof route.query.item === 'string' ? route.query.item : '')
let openedSinglePreview = !!selectedId.value
watch([job, items.items], () => {
  if (isCurrentPage() && !openedSinglePreview && job.value?.type === 'single' && items.items.value[0]) {
    openedSinglePreview = true
    void router.replace({ query: { ...route.query, item: items.items.value[0].item_id } })
  }
})
const selected = shallowRef<JobItem | null>(null)
const itemError = shallowRef<ApiErrorBody | null>(null)
const attempts = usePager<Attempt>(computed(() => selectedId.value ? `${base.value}/items/${id(selectedId.value)}/attempts` : ''), attempt => attempt.attempt_id)
const previewMode = ref<'original' | 'result'>('result')
const previewHeading = ref<HTMLElement | null>(null)
const pathInput = ref<HTMLInputElement | null>(null)
const copyMessage = ref('')
const downloadBusy = ref(false)
const actionError = shallowRef<ApiErrorBody | null>(null)
let trigger: HTMLElement | null = null
const savedPath = computed(() => outputPath(job.value?.output_root, selected.value?.output?.relative_path))
let itemReadVersion = 0
async function readItem() {
  const version = ++itemReadVersion
  const target = selectedId.value
  if (!target) return
  try {
    const item = await request<JobItem>(`${base.value}/items/${id(target)}`)
    if (isCurrentPage() && version === itemReadVersion && target === selectedId.value) { selected.value = item; itemError.value = null }
  } catch (error) { if (isCurrentPage() && version === itemReadVersion && target === selectedId.value) itemError.value = asError(error) }
}
watch(selectedId, async () => {
  selected.value = null; itemError.value = null; copyMessage.value = ''; actionError.value = null; previewMode.value = 'result'
  await readItem()
}, { immediate: true })
async function openItem(itemId: string, event: Event) {
  trigger = event.currentTarget as HTMLElement
  await router.replace({ query: { ...route.query, item: itemId } })
  await nextTick(); previewHeading.value?.focus(); previewHeading.value?.scrollIntoView({ block: 'start' })
}
async function closeItem() {
  const { item: _, ...rest } = route.query
  await router.replace({ query: rest })
  trigger?.focus()
}
async function readDetails(force = false) {
  const result = await request<Job>(base.value)
  if (!isCurrentPage()) return
  if (!job.value || result.revision >= job.value.revision) job.value = result
  await Promise.all([
    force ? items.reload() : items.refresh(), force ? directories.reload() : directories.refresh(), force ? runs.reload() : runs.refresh(),
    ...(selectedId.value ? [readItem(), force ? attempts.reload() : attempts.refresh()] : []),
    ...(force ? [refreshSystem()] : []),
  ])
}
const poll = usePoll(() => readDetails())
async function refreshAfterAction() {
  if (!isCurrentPage()) return
  refreshingAction.value = true
  refreshActionError.value = null
  try { await readDetails(true) }
  catch (error) { if (isCurrentPage()) refreshActionError.value = asError(error) }
  finally { refreshingAction.value = false }
}
watch(operations.refreshVersion, () => { void refreshAfterAction() })
async function copyPath() {
  if (!savedPath.value) return
  try { await navigator.clipboard.writeText(savedPath.value); copyMessage.value = '保存路径已复制。' }
  catch { pathInput.value?.focus(); pathInput.value?.select(); copyMessage.value = '浏览器未允许自动复制，已选中路径。请按 Ctrl+C（macOS 使用 Command+C）。' }
}
async function downloadCopy() {
  const mediaId = selected.value?.output?.content_media_id
  if (!mediaId || downloadBusy.value) return
  const filename = selected.value?.output?.relative_path.split('/').pop() || 'BackdropCraft.png'
  downloadBusy.value = true; actionError.value = null
  try {
    const blob = await request<Blob>(`/media/${id(mediaId)}?download=true`, {}, 'blob')
    const url = URL.createObjectURL(blob)
    const anchor = document.createElement('a')
    anchor.href = url; anchor.download = filename
    document.body.append(anchor); anchor.click(); anchor.remove()
    window.setTimeout(() => URL.revokeObjectURL(url), 1000)
  } catch (error) { actionError.value = asError(error) }
  finally { downloadBusy.value = false }
}
</script>
<template>
  <div class="page-intro"><RouterLink to="/jobs">返回任务列表</RouterLink><span class="muted path">{{ route.params.id }}</span></div>
  <ErrorNotice :error="poll.error.value" />
  <template v-if="job">
    <section class="panel job-overview">
      <div class="section-heading"><h2>{{ job.type === 'single' ? '单图处理' : '文件夹批量' }}</h2><button v-if="job.counts.failed" @click="status = 'failed'">查看失败项</button></div>
      <p class="muted">创建于 {{ dateTime(job.created_at) }} · 状态更新 {{ dateTime(job.updated_at) }}</p>
      <div aria-live="polite" class="sr-only">任务状态：{{ label(job.status) }}<template v-if="job.current_item">，{{ label(job.current_item.stage) }}</template></div>
      <ProgressSummary :job="job" /><ErrorNotice :error="job.error" />
      <p v-if="job.status === 'interrupted'" class="notice warning">任务已中断，已保存的成品与记录保留。恢复本任务需单独确认“恢复未完成项”；“继续等待队列”只放行已排队任务，不会恢复本任务。</p>
      <p v-if="job.status === 'cancelling'" class="notice warning" role="status">已请求取消：当前图片完成后停止后续图片，已保存成品保留。请等待本轮结束。</p>
      <div class="job-actions">
        <h3>任务操作</h3>
        <div class="actions">
          <button v-if="eligible.cancel" :disabled="selectionLocked" @click="prepareAction('cancel', $event)">取消本轮处理</button>
          <button v-if="eligible.failed" :disabled="selectionLocked" @click="prepareAction('failed', $event)">全部失败重试（{{ job.retryable_failed_count }} 张）</button>
          <button v-if="eligible.failed" :disabled="selectionLocked || !operations.selection.value.length" @click="prepareAction('items', $event)">选中失败重试（{{ operations.selection.value.length }} 张）</button>
          <button v-if="eligible.unfinished" :disabled="selectionLocked" @click="prepareAction('unfinished', $event)">恢复未完成项（{{ job.recoverable_unfinished_count }} 张）</button>
        </div>
        <p class="muted footnote">操作以本机服务能力与任务资格为准。全部失败重试与恢复未完成项针对整个任务，不受下方筛选影响；两者范围可能重叠，不相加。</p>
        <p v-if="!eligible.cancel && !eligible.failed && !eligible.unfinished" class="muted">当前没有可用的取消、重试或恢复操作。</p>
        <p v-if="job.counts.cancelled" class="muted">{{ job.counts.cancelled }} 张已取消图片不在恢复范围内。如需处理，请新建任务并重新检查输出冲突。</p>
        <section v-if="operations.confirmation.value" class="notice command-confirmation" aria-labelledby="command-confirmation-title" @keydown.esc="dismissAction">
          <h3 id="command-confirmation-title" ref="confirmationHeading" tabindex="-1">确认{{ operations.confirmation.value.title }}</h3>
          <p class="path">任务 {{ operations.confirmation.value.jobId }} · 确认版本 {{ operations.confirmation.value.body.expected_revision }}</p>
          <p>{{ operations.confirmation.value.scope }}</p>
          <ul v-if="operations.confirmation.value.items.length" class="command-scope"><li v-for="item in operations.confirmation.value.items" :key="item.item_id" class="path">第 {{ item.sequence }} 张：{{ item.relative_path }} <small>（{{ item.item_id }}）</small></li></ul>
          <p>{{ operations.confirmation.value.consequence }}</p>
          <p v-if="operations.command.locked.value" role="status">{{ operations.command.busy.value ? '正在确认原请求结果…' : '结果尚未确认。范围、版本和幂等键已冻结；只能重试原请求，不能更改选择或发起其他写操作。' }}</p>
          <div v-else class="actions"><button class="primary" :disabled="actionLocked" @click="operations.submit">确认{{ operations.confirmation.value.title }}</button><button :disabled="actionLocked" @click="dismissAction">暂不操作</button></div>
        </section>
        <ErrorNotice :error="operations.command.error.value" :retry="operations.command.retryable.value" :busy="operations.command.busy.value" @retry="operations.retry" />
        <p v-if="operations.message.value" class="notice" role="status">{{ operations.message.value }}</p>
        <p v-if="refreshingAction" class="muted" role="status">正在刷新任务、图片、执行轮次与等待队列…</p>
        <ErrorNotice :error="refreshActionError" />
        <button v-if="refreshActionError" :disabled="refreshingAction" @click="refreshAfterAction">刷新状态后重新核对</button>
      </div>
    </section>
    <section class="panel"><div class="section-heading"><h2>图片明细</h2><span class="muted">按原清单顺序</span></div><div class="filters"><div class="field"><label for="item-status">图片状态</label><select id="item-status" v-model="status"><option value="">全部状态</option><option v-for="value in statuses" :key="value" :value="value">{{ label(value) }}</option></select></div><div class="field"><label for="item-directory">目录范围</label><select id="item-directory" v-model="directory"><option value="">全部目录</option><option v-for="entry in directories.items.value" :key="entry.relative_path" :value="entry.relative_path">{{ entry.relative_path }}</option></select></div><label v-if="directory" class="check"><input v-model="includeDescendants" type="checkbox" />包含后代目录</label><button v-if="directories.next.value" :disabled="directories.loading.value" @click="directories.more">加载更多目录选项</button></div>
      <div v-if="eligible.failed || operations.selection.value.length" class="selection-summary">
        <div class="actions"><strong>已选 {{ operations.selection.value.length }} 张失败图片</strong><button :disabled="selectionLocked || !operations.selection.value.length" @click="operations.clearSelection">清空选择</button></div>
        <p class="muted">逐张勾选需要重试的失败图片。切换目录、筛选或加载更多不会扩大或清空选择。</p>
        <details v-if="operations.selection.value.length"><summary>查看全部已选图片（包含当前筛选外）</summary><ul class="command-scope"><li v-for="item in operations.selection.value" :key="item.item_id" class="path">第 {{ item.sequence }} 张：{{ item.relative_path }} <button class="text-button" :disabled="selectionLocked" @click="operations.remove(item.item_id)">移除<span class="sr-only"> {{ item.relative_path }}</span></button></li></ul></details>
      </div>
      <div class="item-list"><article v-for="item in items.items.value" :key="item.item_id" class="item-row" :class="{ 'with-selection': eligible.failed || operations.selection.value.length }"><div class="item-thumbnail"><label v-if="eligible.failed || operations.selection.value.length" class="check"><input type="checkbox" :checked="operations.selection.value.some(entry => entry.item_id === item.item_id)" :disabled="selectionLocked || !eligible.failed || item.status !== 'failed'" @change="selectFailure(item, $event)" /><span class="sr-only">选择失败图片 {{ item.relative_path }} 以重试</span></label><MediaPreview :media-id="item.output?.thumbnail_media_id || item.input?.thumbnail_media_id" :name="`${item.relative_path} 缩略图`" compact /></div><div class="min-zero"><button class="text-button path" @click="openItem(item.item_id, $event)">{{ item.relative_path }}</button><small class="muted">第 {{ item.sequence }} 张 · {{ item.attempt_count }} 次尝试</small></div><div><StatusBadge :status="item.status" /><small>{{ item.stage ? label(item.stage) : elapsed(item.elapsed_ms) }}</small></div><button @click="openItem(item.item_id, $event)">查看<span class="sr-only"> {{ item.relative_path }}</span></button></article></div>
      <p v-if="items.total.value === 0" class="empty-inline">此筛选范围没有图片。</p><Pager :count="items.count.value" :total="items.total.value" :next="items.next.value" :loading="items.loading.value" :error="items.error.value" @more="items.more" @refresh="items.refresh" />
    </section>
    <section v-if="selectedId" class="panel item-detail" aria-labelledby="preview-title" @keydown.esc="closeItem"><div class="section-heading"><h2 id="preview-title" ref="previewHeading" tabindex="-1" class="path">{{ selected?.relative_path || '读取图片详情…' }}</h2><button @click="closeItem">关闭详情</button></div><ErrorNotice :error="itemError" /><template v-if="selected"><div class="detail-preview-grid"><div><div class="preview-toolbar"><div class="segmented" aria-label="图片预览类型"><button :class="{ selected: previewMode === 'original' }" :aria-pressed="previewMode === 'original'" @click="previewMode = 'original'">原图</button><button :class="{ selected: previewMode === 'result' }" :aria-pressed="previewMode === 'result'" @click="previewMode = 'result'">成品</button></div><span class="muted">{{ previewMode === 'result' ? selected.output ? `${selected.output.width} × ${selected.output.height}` : '暂无成品' : selected.input?.width ? `${selected.input.width} × ${selected.input.height}` : '尺寸未读取' }}</span></div><MediaPreview :media-id="previewMode === 'result' ? selected.output?.preview_media_id || selected.output?.thumbnail_media_id : selected.input?.thumbnail_media_id" :name="`${selected.relative_path} ${previewMode === 'result' ? '成品' : '原图缩略图'}`" :empty="previewMode === 'result' ? '尚无已验证成品，请查看处理状态与错误。' : '原图缩略图尚不可用。'" /><p class="muted footnote">原图仅提供受控缩略图；成品可能扩展画布，不做误导性的叠加比较。</p></div><div class="result-info"><StatusBadge :status="selected.status" /><p v-if="selected.stage">当前阶段：{{ label(selected.stage) }}</p><p>最近已结束结果：{{ label(selected.last_finished_result) }}<br />耗时：{{ elapsed(selected.elapsed_ms) }}</p><ErrorNotice :error="selected.error" /><h3>实际使用素材</h3><dl class="facts"><template v-for="role in (['background', 'logo', 'watermark'] as const)" :key="role"><dt>{{ role === 'background' ? '背景' : role === 'logo' ? 'Logo' : '水印' }}</dt><dd class="path">{{ materialText(selected.effective_materials, role) }}</dd></template></dl><template v-if="savedPath"><label for="saved-path">已保存位置</label><input id="saved-path" ref="pathInput" :value="savedPath" readonly @focus="($event.target as HTMLInputElement).select()" /><p class="path">{{ savedPath }}</p><div class="actions"><button @click="copyPath">复制保存路径</button><button v-if="selected.output?.content_media_id" :disabled="downloadBusy" @click="downloadCopy">{{ downloadBusy ? '读取成品…' : '另存副本' }}</button></div><p v-if="copyMessage" role="status">{{ copyMessage }}</p><small class="muted">浏览器下载只保存一份副本，不更改原保存目录。</small></template><ErrorNotice :error="actionError" /></div></div>
      <h3 class="ruled-heading">图片尝试记录</h3><div v-for="attempt in attempts.items.value" :key="attempt.attempt_id" class="history-row"><div><strong>第 {{ attempt.attempt_number }} 次</strong><StatusBadge :status="attempt.status" /></div><span>{{ dateTime(attempt.started_at) }} 至 {{ dateTime(attempt.finished_at) }}</span><small>{{ elapsed(attempt.elapsed_ms) }} · {{ attempt.stage ? label(attempt.stage) : '已结束' }}</small><ErrorNotice :error="attempt.error" /></div><p v-if="attempts.total.value === 0" class="muted">尚未实际开始读取图片，没有执行尝试。</p><Pager :count="attempts.count.value" :total="attempts.total.value" :next="attempts.next.value" :loading="attempts.loading.value" :error="attempts.error.value" @more="attempts.more" @refresh="attempts.refresh" />
    </template></section>
    <section class="panel"><div class="section-heading"><h2>目录进度与生效规则</h2></div><div v-for="entry in directories.items.value" :key="entry.relative_path" class="directory-progress"><strong class="path">{{ entry.relative_path }}</strong><span>本目录 {{ entry.direct_counts.succeeded + entry.direct_counts.failed + entry.direct_counts.skipped }} / {{ entry.direct_counts.total }}</span><span>整棵子树 {{ entry.subtree_counts.succeeded + entry.subtree_counts.failed + entry.subtree_counts.skipped }} / {{ entry.subtree_counts.total }}</span><ResolvedRules :directories="[entry]" /></div><p class="muted">子树计数存在包含关系，不相加作为任务总量。</p><Pager :count="directories.count.value" :total="directories.total.value" :next="directories.next.value" :loading="directories.loading.value" :error="directories.error.value" @more="directories.more" @refresh="directories.refresh" /></section>
    <div class="history-grid"><section class="panel"><div class="section-heading"><h2>执行轮次</h2></div><div v-for="run in runs.items.value" :key="run.run_id" class="history-row"><div><strong>{{ label(run.kind) }}</strong><StatusBadge :status="run.status" /><span>{{ run.settled_count }} / {{ run.target_count }}</span></div><small>{{ dateTime(run.started_at) }} 至 {{ dateTime(run.finished_at) }} · 活跃 {{ elapsed(run.active_elapsed_ms) }}</small><ErrorNotice :error="run.error" /></div><p class="muted">轮次只统计本轮选中图片；单轮完成不等于整个任务完成。</p><Pager :count="runs.count.value" :total="runs.total.value" :next="runs.next.value" :loading="runs.loading.value" :error="runs.error.value" @more="runs.more" @refresh="runs.refresh" /></section><section class="panel"><div class="section-heading"><h2>只读任务配置</h2></div><dl class="facts"><dt>输入目录</dt><dd class="path">{{ job.input_root || '单张上传图片' }}</dd><dt>输出目录</dt><dd class="path">{{ job.output_root || '服务未返回' }}</dd><template v-if="job.snapshot"><dt>模型</dt><dd>{{ job.snapshot.model_id || '未返回' }}（实验用途）</dd><dt>模型摘要</dt><dd class="path">{{ job.snapshot.model_digest || '未返回' }}</dd><dt>比例 / 格式</dt><dd>{{ label(job.snapshot.ratio) }} / {{ job.snapshot.output_format || '未返回' }}</dd><dt>流水线</dt><dd>{{ job.snapshot.pipeline_version || '未返回' }}</dd><dt>排版</dt><dd>{{ job.snapshot.layout_profile_id || '未返回' }}</dd></template></dl><p v-if="!job.snapshot" class="muted">服务未提供任务 snapshot；不使用当前工作台草稿推断历史配置。</p></section></div>
  </template>
  <div v-else-if="!poll.error.value" class="empty-state" role="status">正在从任务 URL 恢复已保存的任务…</div>
</template>
