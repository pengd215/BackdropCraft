<script setup lang="ts">
import { tr, t } from '../i18n'
import { computed, nextTick, onBeforeUnmount, ref, shallowRef, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { assets } from '../assetStore'
import { asError, capabilities, connection, id, query, refreshSystem, request } from '../api'
import { usePager, usePoll } from '../composables'
import { acquireJobActions, jobEligibility, type JobActionKind } from '../jobActions'
import { dateTime, elapsed, label, materialText, outputPath } from '../format'
import type { ApiErrorBody, Asset, Attempt, Job, JobDirectory, JobItem, Role, Run } from '../types'
import ErrorNotice from '../components/ErrorNotice.vue'
import ImageCompare from '../components/ImageCompare.vue'
import MediaPreview from '../components/MediaPreview.vue'
import Pager from '../components/Pager.vue'
import ProductProgress from '../components/ProductProgress.vue'
import RepairImage from '../components/RepairImage.vue'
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
function materialName(role: Role) {
  const materials = selected.value?.effective_materials
  const value = materials?.[role]
  if (value && 'asset_id' in value) return assets[value.asset_id]?.original_name || tr('图片素材')
  return materialText(materials, role)
}
watch(() => selected.value?.item_id, () => {
  for (const value of Object.values(selected.value?.effective_materials || {})) {
    if (value && 'asset_id' in value && !assets[value.asset_id]) {
      void request<Asset>('/assets/' + id(value.asset_id)).then(asset => {
        assets[asset.asset_id] = asset
      }).catch(() => {})
    }
  }
})
const itemError = shallowRef<ApiErrorBody | null>(null)
const attempts = usePager<Attempt>(computed(() => selectedId.value ? `${base.value}/items/${id(selectedId.value)}/attempts` : ''), attempt => attempt.attempt_id)
const selectedIndex = computed(() => items.items.value.findIndex(row => row.item_id === selectedId.value))
async function adjacent(offset: number) {
  const index = selectedIndex.value + offset
  if (index === items.items.value.length && items.next.value) await items.more()
  const item = items.items.value[index]
  if (item && isCurrentPage()) await router.replace({ query: { ...route.query, item: item.item_id } })
}
const previewHeading = ref<HTMLElement | null>(null)
const pathInput = ref<HTMLInputElement | null>(null)
const copyMessage = ref('')
const copied = ref(false)
let copyTimer: number | undefined
onBeforeUnmount(() => window.clearTimeout(copyTimer))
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
  selected.value = null; itemError.value = null; copied.value = false; copyMessage.value = ''; actionError.value = null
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
  const path = savedPath.value
  if (!path) return
  try {
    await navigator.clipboard.writeText(path)
    if (path !== savedPath.value) return
    copyMessage.value = ''
    copied.value = true
    window.clearTimeout(copyTimer)
    copyTimer = window.setTimeout(() => { copied.value = false }, 1800)
  } catch {
    if (path !== savedPath.value) return
    copied.value = false
    pathInput.value?.focus()
    pathInput.value?.select()
    copyMessage.value = '浏览器未允许自动复制，已选中路径。请按 Ctrl+C（macOS 使用 Command+C）。'
  }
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
  <div class="page-intro"><RouterLink to="/jobs">{{ tr('返回任务列表') }}</RouterLink><div class="actions"><RouterLink v-if="job?.type === 'folder'" class="button" to="/workbench?source=single">{{ t('处理临时单图', 'Process a single image') }}</RouterLink><RouterLink class="button primary" to="/workbench">{{ tr('继续处理图片') }}</RouterLink></div></div>
  <ErrorNotice :error="poll.error.value" />
  <template v-if="job">
    <div v-if="job.status === 'completed' && job.counts.succeeded === 1 && job.type === 'single' && selectedId && !operations.message.value && !operations.confirmation.value && !operations.command.error.value && !refreshActionError" class="finished-line">
      <StatusBadge :status="job.status" /><span>{{ tr('已保存 1 张成品') }}</span><small>{{ dateTime(job.updated_at) }}</small>
    </div>
    <section v-else class="panel job-overview">
      <div class="section-heading"><h2>{{ job.type === 'single' ? tr('单图处理') : tr('文件夹批量') }}</h2><button v-if="job.counts.failed" @click="status = 'failed'">{{ tr('查看失败项') }}</button></div>
      <p class="muted">{{ tr('创建于') }} {{ dateTime(job.created_at) }} {{ tr('· 状态更新') }} {{ dateTime(job.updated_at) }}</p>
      <div aria-live="polite" class="sr-only">{{ tr('任务状态：') }}{{ label(job.status) }}<template v-if="job.current_item">，{{ label(job.current_item.stage) }}</template></div>
      <ProgressSummary :job="job" :compact="job.status === 'completed'" /><ErrorNotice :error="job.error" />
      <ProductProgress v-if="job.product_groups" :job="job" />
      <p v-if="job.status === 'interrupted'" class="notice warning">{{ tr('任务已中断，已保存的成品与记录保留。恢复本任务需单独确认“恢复未完成项”；“继续等待队列”只放行已排队任务，不会恢复本任务。') }}</p>
      <p v-if="job.status === 'cancelling'" class="notice warning" role="status">{{ tr('已请求取消：当前图片完成后停止后续图片，已保存成品保留。请等待本轮结束。') }}</p>
      <div v-if="eligible.cancel || eligible.failed || eligible.unfinished || operations.confirmation.value || operations.command.error.value || operations.message.value || refreshingAction || refreshActionError || job.counts.cancelled" class="job-actions">
        <h3>{{ tr('任务操作') }}</h3>
        <div class="actions">
          <button v-if="eligible.cancel" :disabled="selectionLocked" @click="prepareAction('cancel', $event)">{{ tr('取消本轮处理') }}</button>
          <button v-if="eligible.failed" :disabled="selectionLocked" @click="prepareAction('failed', $event)">{{ tr('全部失败重试（') }}{{ job.retryable_failed_count }} {{ tr('张）') }}</button>
          <button v-if="eligible.failed" :disabled="selectionLocked || !operations.selection.value.length" @click="prepareAction('items', $event)">{{ tr('选中失败重试（') }}{{ operations.selection.value.length }} {{ tr('张）') }}</button>
          <button v-if="eligible.unfinished" :disabled="selectionLocked" @click="prepareAction('unfinished', $event)">{{ tr('恢复未完成项（') }}{{ job.recoverable_unfinished_count }} {{ tr('张）') }}</button>
        </div>
        <p class="muted footnote">{{ tr('操作以本机服务能力与任务资格为准。全部失败重试与恢复未完成项针对整个任务，不受下方筛选影响；两者范围可能重叠，不相加。') }}</p>
        <p v-if="!eligible.cancel && !eligible.failed && !eligible.unfinished" class="muted">{{ tr('当前没有可用的取消、重试或恢复操作。') }}</p>
        <p v-if="job.counts.cancelled" class="muted">{{ job.counts.cancelled }} {{ tr('张已取消图片不在恢复范围内。如需处理，请新建任务并重新检查输出冲突。') }}</p>
        <section v-if="operations.confirmation.value" class="notice command-confirmation" aria-labelledby="command-confirmation-title" @keydown.esc="dismissAction">
          <h3 id="command-confirmation-title" ref="confirmationHeading" tabindex="-1">{{ tr('确认') }}{{ tr(operations.confirmation.value.title) }}</h3>
          <p class="path">{{ tr('任务') }} {{ operations.confirmation.value.jobId }} {{ tr('· 确认版本') }} {{ operations.confirmation.value.body.expected_revision }}</p>
          <p>{{ operations.confirmation.value.scope }}</p>
          <ul v-if="operations.confirmation.value.items.length" class="command-scope"><li v-for="item in operations.confirmation.value.items" :key="item.item_id" class="path">{{ tr('第') }} {{ item.sequence }} {{ tr('张：') }}{{ item.relative_path }} <small>（{{ item.item_id }}）</small></li></ul>
          <p>{{ operations.confirmation.value.consequence }}</p>
          <p v-if="operations.command.locked.value" role="status">{{ operations.command.busy.value ? tr('正在确认原请求结果…') : tr('结果尚未确认。范围、版本和幂等键已冻结；只能重试原请求，不能更改选择或发起其他写操作。') }}</p>
          <div v-else class="actions"><button class="primary" :disabled="actionLocked" @click="operations.submit">{{ tr('确认') }}{{ tr(operations.confirmation.value.title) }}</button><button :disabled="actionLocked" @click="dismissAction">{{ tr('暂不操作') }}</button></div>
        </section>
        <ErrorNotice :error="operations.command.error.value" :retry="operations.command.retryable.value" :busy="operations.command.busy.value" @retry="operations.retry" />
        <p v-if="operations.message.value" class="notice" role="status">{{ tr(operations.message.value) }}</p>
        <p v-if="refreshingAction" class="muted" role="status">{{ tr('正在刷新任务、图片、执行轮次与等待队列…') }}</p>
        <ErrorNotice :error="refreshActionError" />
        <button v-if="refreshActionError" :disabled="refreshingAction" @click="refreshAfterAction">{{ tr('刷新状态后重新核对') }}</button>
      </div>
    </section>
    <section v-if="selectedId" class="panel item-detail" aria-labelledby="preview-title" @keydown.esc="closeItem"><div class="section-heading"><h2 id="preview-title" ref="previewHeading" tabindex="-1" class="path">{{ selected?.relative_path || tr('读取图片详情…') }}</h2><div class="actions"><template v-if="job.type === 'folder' && selectedIndex >= 0">
          <button :disabled="selectedIndex === 0 || items.loading.value" @click="adjacent(-1)">{{ tr('上一张') }}</button>
          <span>{{ selectedIndex + 1 }} / {{ items.total.value }}</span>
          <button :disabled="items.loading.value || (selectedIndex + 1 >= items.items.value.length && !items.next.value)" @click="adjacent(1)">{{ tr('下一张') }}</button>
        </template><button @click="closeItem">{{ tr('关闭详情') }}</button></div></div><ErrorNotice :error="itemError" /><template v-if="selected"><div class="detail-preview-grid"><ImageCompare :key="selected.item_id" :item="selected" /><div class="result-info"><StatusBadge :status="selected.status" /><p v-if="selected.stage">{{ tr('当前阶段：') }}{{ label(selected.stage) }}</p><p>{{ tr('最近已结束结果：') }}{{ label(selected.last_finished_result) }}<br />{{ tr('耗时：') }}{{ elapsed(selected.elapsed_ms) }}</p><ErrorNotice :error="selected.error" />
            <small v-if="selected.skip_reason">{{ selected.skip_reason === 'verified' ? t('按本次选择保留了旧成图。','Kept the existing output as requested.') : t('成图来源未确认或已被修改，已保护原文件。','Unverified or modified output. Original file protected.') }}</small>
            <RepairImage v-if="job.product_mode && selected.status === 'failed' && job.can_retry" :key="selected.item_id" :job="job" :item="selected" />
            <h3>{{ tr('实际使用素材') }}</h3><dl class="facts"><template v-for="role in (['background', 'logo', 'watermark'] as const)" :key="role"><dt>{{ role === 'background' ? tr('背景') : role === 'logo' ? 'Logo' : tr('水印') }}</dt><dd class="path">{{ materialName(role) }}</dd></template></dl><template v-if="savedPath"><label for="saved-path">{{ tr('已保存位置') }}</label><input id="saved-path" ref="pathInput" :value="savedPath" readonly @focus="($event.target as HTMLInputElement).select()" /><div class="actions"><button class="copy-path" :class="{ copied }" @click="copyPath">
            <svg viewBox="0 0 20 20" width="16" height="16" aria-hidden="true">
              <path v-if="copied" class="tick" pathLength="1" d="M3 10l4 4 10-10" />
              <path v-else d="M7 7h10v10H7z M4 13H3V3h10v1" />
            </svg><span aria-live="polite">{{ copied ? tr('已复制') : tr('复制保存路径') }}</span>
          </button><button class="primary" v-if="selected.output?.content_media_id" :disabled="downloadBusy" @click="downloadCopy">{{ downloadBusy ? tr('读取成品…') : tr('另存副本') }}</button></div><p v-if="copyMessage" role="status">{{ tr(copyMessage) }}</p><small class="muted">{{ tr('浏览器下载只保存一份副本，不更改原保存目录。') }}</small></template><ErrorNotice :error="actionError" /></div></div>
      <h3 class="ruled-heading">{{ tr('图片尝试记录') }}</h3><div v-for="attempt in attempts.items.value" :key="attempt.attempt_id" class="history-row"><div><strong>{{ tr('第') }} {{ attempt.attempt_number }} {{ tr('次') }}</strong><StatusBadge :status="attempt.status" /></div><span>{{ dateTime(attempt.started_at) }} {{ tr('至') }} {{ dateTime(attempt.finished_at) }}</span><small>{{ elapsed(attempt.elapsed_ms) }} · {{ attempt.stage ? label(attempt.stage) : tr('已结束') }}</small><ErrorNotice :error="attempt.error" /></div><p v-if="attempts.total.value === 0" class="muted">{{ tr('尚未实际开始读取图片，没有执行尝试。') }}</p><Pager :count="attempts.count.value" :total="attempts.total.value" :next="attempts.next.value" :loading="attempts.loading.value" :error="attempts.error.value" @more="attempts.more" @refresh="attempts.refresh" />
    </template></section>
    <section class="panel"><div class="section-heading"><h2>{{ tr('图片明细') }}</h2><span class="muted">{{ tr('按原清单顺序') }}</span></div><div v-if="job.type === 'folder'" class="filters"><div class="field"><label for="item-status">{{ tr('图片状态') }}</label><select id="item-status" v-model="status"><option value="">{{ tr('全部状态') }}</option><option v-for="value in statuses" :key="value" :value="value">{{ label(value) }}</option></select></div><div class="field"><label for="item-directory">{{ tr('目录范围') }}</label><select id="item-directory" v-model="directory"><option value="">{{ tr('全部目录') }}</option><option v-for="entry in directories.items.value" :key="entry.relative_path" :value="entry.relative_path">{{ entry.relative_path }}</option></select></div><label v-if="directory" class="check"><input v-model="includeDescendants" type="checkbox" />{{ tr('包含后代目录') }}</label><button v-if="directories.next.value" :disabled="directories.loading.value" @click="directories.more">{{ tr('加载更多目录选项') }}</button></div>
      <div v-if="eligible.failed || operations.selection.value.length" class="selection-summary">
        <div class="actions"><strong>{{ tr('已选') }} {{ operations.selection.value.length }} {{ tr('张失败图片') }}</strong><button :disabled="selectionLocked || !operations.selection.value.length" @click="operations.clearSelection">{{ tr('清空选择') }}</button></div>
        <p class="muted">{{ tr('逐张勾选需要重试的失败图片。切换目录、筛选或加载更多不会扩大或清空选择。') }}</p>
        <details v-if="operations.selection.value.length"><summary>{{ tr('查看全部已选图片（包含当前筛选外）') }}</summary><ul class="command-scope"><li v-for="item in operations.selection.value" :key="item.item_id" class="path">{{ tr('第') }} {{ item.sequence }} {{ tr('张：') }}{{ item.relative_path }} <button class="text-button" :disabled="selectionLocked" @click="operations.remove(item.item_id)">{{ tr('移除') }}<span class="sr-only"> {{ item.relative_path }}</span></button></li></ul></details>
      </div>
      <div class="item-list"><article v-for="item in items.items.value" :key="item.item_id" class="item-row" :class="{ 'with-selection': eligible.failed || operations.selection.value.length }"><div class="item-thumbnail"><label v-if="eligible.failed || operations.selection.value.length" class="check"><input type="checkbox" :checked="operations.selection.value.some(entry => entry.item_id === item.item_id)" :disabled="selectionLocked || !eligible.failed || item.status !== 'failed'" @change="selectFailure(item, $event)" /><span class="sr-only">{{ tr('选择失败图片') }} {{ item.relative_path }} {{ tr('以重试') }}</span></label><MediaPreview :media-id="item.output?.thumbnail_media_id || item.input?.thumbnail_media_id" :name="item.relative_path + t(' 缩略图', ' thumbnail')" compact /></div><div class="min-zero"><button class="text-button path" @click="openItem(item.item_id, $event)">{{ item.relative_path }}</button><small class="muted">{{ tr('第') }} {{ item.sequence }} {{ tr('张 ·') }} {{ item.attempt_count }} {{ tr('次尝试') }}</small></div><div><StatusBadge :status="item.status" /><small>{{ item.stage ? label(item.stage) : elapsed(item.elapsed_ms) }}</small></div><button @click="openItem(item.item_id, $event)">{{ tr('查看') }}<span class="sr-only"> {{ item.relative_path }}</span></button></article></div>
      <p v-if="items.total.value === 0" class="empty-inline">{{ tr('此筛选范围没有图片。') }}</p><Pager :count="items.count.value" :total="items.total.value" :next="items.next.value" :loading="items.loading.value" :error="items.error.value" @more="items.more" @refresh="items.refresh" />
    </section>
    <section class="panel"><div class="section-heading"><h2>{{ tr('目录进度与生效规则') }}</h2></div><div v-for="entry in directories.items.value" :key="entry.relative_path" class="directory-progress"><strong class="path">{{ entry.relative_path }}</strong><span>{{ tr('本目录') }} {{ entry.direct_counts.succeeded + entry.direct_counts.failed + entry.direct_counts.skipped }} / {{ entry.direct_counts.total }}</span><span>{{ tr('整棵子树') }} {{ entry.subtree_counts.succeeded + entry.subtree_counts.failed + entry.subtree_counts.skipped }} / {{ entry.subtree_counts.total }}</span><ResolvedRules :directories="[entry]" /></div><p class="muted">{{ tr('子树计数存在包含关系，不相加作为任务总量。') }}</p><Pager :count="directories.count.value" :total="directories.total.value" :next="directories.next.value" :loading="directories.loading.value" :error="directories.error.value" @more="directories.more" @refresh="directories.refresh" /></section>
    <div class="history-grid"><section class="panel"><div class="section-heading"><h2>{{ tr('执行轮次') }}</h2></div><div v-for="run in runs.items.value" :key="run.run_id" class="history-row"><div><strong>{{ label(run.kind) }}</strong><StatusBadge :status="run.status" /><span>{{ run.settled_count }} / {{ run.target_count }}</span></div><small>{{ dateTime(run.started_at) }} {{ tr('至') }} {{ dateTime(run.finished_at) }} {{ tr('· 活跃') }} {{ elapsed(run.active_elapsed_ms) }}</small><ErrorNotice :error="run.error" /></div><p class="muted">{{ tr('轮次只统计本轮选中图片；单轮完成不等于整个任务完成。') }}</p><Pager :count="runs.count.value" :total="runs.total.value" :next="runs.next.value" :loading="runs.loading.value" :error="runs.error.value" @more="runs.more" @refresh="runs.refresh" /></section><section class="panel"><div class="section-heading"><h2>{{ tr('只读任务配置') }}</h2></div><dl class="facts"><dt>{{ tr('输入目录') }}</dt><dd class="path">{{ job.input_root || tr('单张上传图片') }}</dd><dt>{{ tr('输出目录') }}</dt><dd class="path">{{ job.output_root || tr('服务未返回') }}</dd><template v-if="job.snapshot"><dt>{{ tr('模型') }}</dt><dd>{{ job.snapshot.model_id || tr('未返回') }}{{ tr('（实验用途）') }}</dd><dt>{{ tr('模型摘要') }}</dt><dd class="path">{{ job.snapshot.model_digest || tr('未返回') }}</dd><dt>{{ tr('比例 / 格式') }}</dt><dd>{{ label(job.snapshot.ratio) }} / {{ job.snapshot.output_format || tr('未返回') }}</dd><dt>{{ tr('流水线') }}</dt><dd>{{ job.snapshot.pipeline_version || tr('未返回') }}</dd><dt>{{ tr('排版') }}</dt><dd>{{ job.snapshot.layout_profile_id || tr('未返回') }}</dd></template></dl><p v-if="!job.snapshot" class="muted">{{ tr('服务未提供任务 snapshot；不使用当前工作台草稿推断历史配置。') }}</p></section></div>
  </template>
  <div v-else-if="!poll.error.value" class="empty-state" role="status">{{ tr('正在从任务 URL 恢复已保存的任务…') }}</div>
</template>
