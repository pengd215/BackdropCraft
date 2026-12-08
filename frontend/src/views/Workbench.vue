<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, reactive, ref, shallowRef, watch } from 'vue'
import { useRouter } from 'vue-router'
import { capabilities, id, query, request, runtimeReady, unresolvedWrites, useCommand } from '../api'
import { allPages, usePager, usePoll } from '../composables'
import { bytes, dateTime, label } from '../format'
import type { AssetRef, Background, Issue, Job, Materials, OverlayRule, Override, Plan, ResolvedDirectory, Role, Rule, Scan, ScanDirectory, ScanItem, Upload } from '../types'
import AssetField from '../components/AssetField.vue'
import ErrorNotice from '../components/ErrorNotice.vue'
import MediaPreview from '../components/MediaPreview.vue'
import Pager from '../components/Pager.vue'
import ResolvedRules from '../components/ResolvedRules.vue'
import RuleField from '../components/RuleField.vue'
import StatusBadge from '../components/StatusBadge.vue'

defineOptions({ name: 'Workbench' })
const router = useRouter()
const draft = reactive({
  source: 'folder' as 'folder' | 'single', inputRoot: '', outputRoot: '', materialMode: 'uniform' as 'uniform' | 'per_directory',
  globals: { background: { kind: 'solid', color: '#FFFFFF' }, logo: null, watermark: null } as Materials,
  overrides: {} as Record<string, Override>, ratio: 'original',
})
const scan = shallowRef<Scan | null>(null)
const upload = shallowRef<Upload | null>(null)
const plan = shallowRef<Plan | null>(null)
const selectedDirectory = ref('.')
const scanFilter = ref('')
const includeDescendants = ref(false)
const issues = shallowRef<Issue[]>([])
const acknowledged = ref<string[]>([])
const issuesLoaded = ref('')
const inspecting = ref(false)
const hint = ref('')
const stale = ref(false)
const now = ref(Date.now())
const assetBusy = reactive<Record<string, boolean>>({})
const command = useCommand()
let autoSubmit = false
let revision = 0
const scanPending = computed(() => !!scan.value && ['queued', 'scanning'].includes(scan.value.status))
const planPending = computed(() => !!plan.value && ['queued', 'preparing'].includes(plan.value.status))
const locked = computed(() => command.locked.value || scanPending.value || planPending.value || inspecting.value || Object.values(assetBusy).some(Boolean) || unresolvedWrites.size > 0)
const editingChild = computed(() => draft.source === 'folder' && draft.materialMode === 'per_directory' && selectedDirectory.value !== '.')
const emptyOverride = (path: string): Override => ({ relative_path: path, background: { mode: 'inherit' }, logo: { mode: 'inherit' }, watermark: { mode: 'inherit' } })
const currentOverride = computed(() => draft.overrides[selectedDirectory.value] || emptyOverride(selectedDirectory.value))
const inputAccept = computed(() => capabilities.value?.input_formats.map(format => format === 'jpeg' ? '.jpg,.jpeg' : `.${format}`).join(',') || '.png,.jpg,.jpeg,.bmp,.webp')

function backgroundValid(value: Background) { return value.kind === 'solid' ? /^#[\dA-Fa-f]{6}$/.test(value.color) : !!value.asset_id }
const missing = computed(() => {
  const problems: string[] = []
  if (!draft.outputRoot.trim()) problems.push('填写输出目录')
  if (!backgroundValid(draft.globals.background)) problems.push('选择背景图片或填写有效颜色')
  for (const role of ['logo', 'watermark'] as const) if (draft.globals[role] && !draft.globals[role]?.asset_id) problems.push(`选择${role === 'logo' ? ' Logo' : '水印'}素材，或设为不添加`)
  if (!capabilities.value?.ratios.includes(draft.ratio)) problems.push('选择服务支持的输出比例')
  if (draft.source === 'folder' && draft.materialMode === 'per_directory') for (const override of Object.values(draft.overrides)) {
    if (override.background.mode === 'set' && !backgroundValid(override.background.value)) problems.push(`${override.relative_path}：补齐背景`)
    for (const role of ['logo', 'watermark'] as const) { const rule = override[role]; if (rule.mode === 'set' && !rule.value.asset_id) problems.push(`${override.relative_path}：补齐 ${role}`) }
  }
  return problems
})
const sourceReady = computed(() => draft.source === 'single' ? !!upload.value : scan.value?.status === 'completed' && !!scan.value.total_images)
const expired = computed(() => !!plan.value?.expires_at && new Date(plan.value.expires_at).getTime() <= now.value)
const warnings = computed(() => issues.value.filter(issue => issue.severity === 'warning'))
const blockers = computed(() => issues.value.filter(issue => issue.severity === 'blocking'))
const infos = computed(() => issues.value.filter(issue => issue.severity === 'info'))
const canSubmit = computed(() => plan.value?.status === 'ready' && !expired.value && issuesLoaded.value === plan.value.plan_id && plan.value.issue_counts.blocking === 0 && blockers.value.length === 0 && warnings.value.length === plan.value.issue_counts.warning && warnings.value.every(issue => acknowledged.value.includes(issue.issue_id)) && runtimeReady.value)

function invalidate() {
  revision++
  if (plan.value) stale.value = true
  plan.value = null; issues.value = []; acknowledged.value = []; issuesLoaded.value = ''; autoSubmit = false
}
watch(draft, invalidate, { deep: true, flush: 'sync' })
watch(() => draft.inputRoot, () => { scan.value = null; selectedDirectory.value = '.'; scanFilter.value = ''; draft.overrides = {} }, { flush: 'sync' })
watch(upload, invalidate, { flush: 'sync' })
watch(() => capabilities.value?.ratios, values => { if (values?.length && !values.includes(draft.ratio) && !locked.value) draft.ratio = values[0]! })

const scanBase = computed(() => scan.value?.status === 'completed' ? `/scans/${id(scan.value.scan_id)}` : '')
const directories = usePager<ScanDirectory>(computed(() => scanBase.value ? `${scanBase.value}/directories` : ''), item => item.relative_path)
const files = usePager<ScanItem>(computed(() => scanBase.value ? query(`${scanBase.value}/items`, { directory: scanFilter.value, include_descendants: scanFilter.value ? includeDescendants.value : undefined }) : ''), item => item.scan_item_id)
const resolved = usePager<ResolvedDirectory>(computed(() => plan.value && ['ready', 'invalid', 'expired', 'consumed'].includes(plan.value.status) ? `/plans/${id(plan.value.plan_id)}/directories` : ''), item => item.relative_path)

function setGlobal(role: Role, value: Background | AssetRef | null) {
  if (role === 'background' && value) draft.globals.background = value as Background
  else if (role !== 'background') draft.globals[role] = value as AssetRef | null
}
function setRule(role: Role, value: Rule<Background> | OverlayRule) {
  const entry = structuredClone(JSON.parse(JSON.stringify(currentOverride.value))) as Override
  if (role === 'background') entry.background = value as Rule<Background>
  else entry[role] = value as OverlayRule
  draft.overrides[selectedDirectory.value] = entry
  if ([entry.background, entry.logo, entry.watermark].every(rule => rule.mode === 'inherit')) delete draft.overrides[selectedDirectory.value]
}
function changeMode(event: Event) {
  const target = event.target as HTMLSelectElement
  if (target.value === 'uniform' && Object.keys(draft.overrides).length && !window.confirm('本次使用统一素材，子目录设置不生效。确定清空子目录覆盖吗？')) { target.value = draft.materialMode; return }
  draft.materialMode = target.value as 'uniform' | 'per_directory'
  if (draft.materialMode === 'uniform') { draft.overrides = {}; selectedDirectory.value = '.' }
}
function changeSource(source: 'folder' | 'single') {
  if (locked.value) return
  draft.source = source; hint.value = ''; selectedDirectory.value = '.'
}
async function startScan() {
  if (locked.value || !draft.inputRoot.trim()) return
  invalidate(); draft.overrides = {}; selectedDirectory.value = '.'; scanFilter.value = ''
  await command.execute<Scan>('/scans', { input_root: draft.inputRoot.trim() }, result => { scan.value = result })
}
async function createPlan(automatic = false) {
  if (locked.value || !sourceReady.value || missing.value.length || !runtimeReady.value || !capabilities.value) return
  invalidate(); stale.value = false; hint.value = ''
  autoSubmit = automatic
  const source = draft.source === 'single' ? { kind: 'single', upload_id: upload.value!.upload_id } : { kind: 'folder', scan_id: scan.value!.scan_id }
  await command.execute<Plan>('/plans', {
    source, output_root: draft.outputRoot.trim(), material_mode: draft.source === 'single' ? 'uniform' : draft.materialMode,
    globals: draft.globals, overrides: draft.source === 'folder' && draft.materialMode === 'per_directory' ? Object.values(draft.overrides) : [],
    ratio: draft.ratio, output_format: 'png', skip_policy: 'never', expected_capabilities_revision: capabilities.value.capabilities_revision,
  }, result => { plan.value = result })
}
async function submitJob() {
  if (!canSubmit.value || locked.value || !plan.value) return
  autoSubmit = false
  const current = plan.value
  await command.execute<Job>('/jobs', { plan_id: current.plan_id, expected_plan_revision: current.revision, acknowledge_warning_ids: warnings.value.map(issue => issue.issue_id) }, async result => {
    plan.value = { ...current, status: 'consumed', job_id: result.job_id }
    await router.push(`/jobs/${id(result.job_id)}`)
  })
}
watch(command.error, failure => {
  if (failure?.code === 'PLAN_ALREADY_CONSUMED') {
    const jobId = failure.job_id || failure.details?.find(detail => detail.job_id)?.job_id
    if (jobId) void router.push(`/jobs/${id(jobId)}`)
  }
  if (failure && ['PLAN_EXPIRED', 'PLAN_STALE', 'SCAN_STALE', 'CAPABILITIES_CHANGED', 'OUTPUT_CONFLICT', 'RESOURCE_EXPIRED', 'REVISION_CONFLICT', 'PLAN_NOT_READY'].includes(failure.code)) {
    invalidate()
    hint.value = '来源、计划或输出位置已失效。请按错误说明修正后重新扫描或检查配置。'
  }
})
async function acceptFiles(fileList: FileList | File[]) {
  if (locked.value) return
  const incoming = Array.from(fileList)
  if (incoming.length !== 1) { hint.value = '一次只接收 1 张图片。多张图片请使用文件夹批量模式。'; return }
  const file = incoming[0]!
  if (!file.size || !inputAccept.value.split(',').some(ext => file.name.toLowerCase().endsWith(ext))) { hint.value = '请选择一张服务支持的静态图片，不接收目录、动画或 SVG。'; return }
  if (capabilities.value && file.size > capabilities.value.limits.upload_bytes) { hint.value = `图片超过本机服务的上传限制（${bytes(capabilities.value.limits.upload_bytes)}）。`; return }
  const automatic = missing.value.length === 0 && runtimeReady.value
  const data = new FormData(); data.append('file', file)
  invalidate(); upload.value = null; hint.value = '正在接收并校验原图…'
  await command.execute<Upload>('/uploads', data, async result => {
    upload.value = result
    hint.value = automatic ? '原图已接收，正在检查配置。' : '原图已暂存。请补齐配置与运行条件，再明确点击“检查配置”。'
    if (automatic) await createPlan(true)
  })
}
function chooseFile(event: Event) { const input = event.target as HTMLInputElement; if (input.files) void acceptFiles(input.files); input.value = '' }
function drop(event: DragEvent) {
  if (locked.value || !event.dataTransfer) return
  const entries = Array.from(event.dataTransfer.items)
  if (entries.some(item => item.webkitGetAsEntry?.()?.isDirectory)) { hint.value = '不接收拖入的目录，请使用文件夹批量并填写路径。'; return }
  void acceptFiles(event.dataTransfer.files)
}
async function inspectPlan() {
  const current = plan.value
  if (!current || inspecting.value || issuesLoaded.value === current.plan_id || !['ready', 'invalid', 'expired', 'consumed'].includes(current.status)) return
  const stamp = revision
  inspecting.value = true
  try {
    const result = await allPages<Issue>(`/plans/${id(current.plan_id)}/issues`)
    if (stamp !== revision || plan.value?.plan_id !== current.plan_id) return
    issues.value = [...new Map(result.map(issue => [issue.issue_id, issue])).values()]
    if (issues.value.filter(issue => issue.severity === 'warning').length !== current.issue_counts.warning || issues.value.filter(issue => issue.severity === 'blocking').length !== current.issue_counts.blocking) throw new Error('预检问题数量与摘要不一致，请重新读取，暂不允许提交。')
    issuesLoaded.value = current.plan_id
    if (autoSubmit && warnings.value.length) { autoSubmit = false; hint.value = '预检有警告，已停止自动提交。请逐项确认后开始处理。' }
  } finally { inspecting.value = false }
  if (autoSubmit && canSubmit.value) await submitJob()
}
const poll = usePoll(async () => {
  now.value = Date.now()
  if (scanPending.value && scan.value) scan.value = await request<Scan>(`/scans/${id(scan.value.scan_id)}`)
  const current = plan.value
  if (current && ['queued', 'preparing'].includes(current.status)) {
    const stamp = revision
    const result = await request<Plan>(`/plans/${id(current.plan_id)}`)
    if (stamp === revision) plan.value = result
  }
  await inspectPlan()
  if (autoSubmit && canSubmit.value && !locked.value) await submitJob()
})
function confirmWarning(issueId: string, event: Event) {
  acknowledged.value = (event.target as HTMLInputElement).checked ? [...acknowledged.value, issueId] : acknowledged.value.filter(value => value !== issueId)
}
function preventDraftLoss(event: BeforeUnloadEvent) { if (upload.value || draft.inputRoot || draft.outputRoot) { event.preventDefault(); event.returnValue = '' } }
onMounted(() => window.addEventListener('beforeunload', preventDraftLoss))
onBeforeUnmount(() => window.removeEventListener('beforeunload', preventDraftLoss))
const roles: Role[] = ['background', 'logo', 'watermark']
</script>

<template>
  <div class="workbench">
    <div class="page-intro"><p>选定本地来源，确认素材，再检查真实成品。</p><div class="segmented" aria-label="输入方式"><button :class="{ selected: draft.source === 'folder' }" :aria-pressed="draft.source === 'folder'" :disabled="locked" @click="changeSource('folder')">文件夹批量</button><button :class="{ selected: draft.source === 'single' }" :aria-pressed="draft.source === 'single'" :disabled="locked" @click="changeSource('single')">单图处理</button></div></div>
    <section class="panel path-panel" aria-label="本地输入输出路径">
      <div v-if="draft.source === 'folder'" class="field"><label for="input-root">输入目录</label><div class="input-action"><input id="input-root" v-model="draft.inputRoot" :disabled="locked" placeholder="例如 E:\商品原图" autocomplete="off" spellcheck="false" /><button :disabled="locked || !draft.inputRoot.trim()" @click="startScan">{{ scanPending ? '扫描中…' : scan ? '重新扫描' : '扫描文件夹' }}</button></div></div>
      <div class="field"><label for="output-root">输出目录</label><input id="output-root" v-model="draft.outputRoot" :disabled="locked" placeholder="例如 E:\商品成品" autocomplete="off" spellcheck="false" /><small class="muted">填写本机绝对路径；批量输入与输出目录不能相同或互相包含。</small></div>
    </section>
    <ErrorNotice :error="command.error.value" :retry="command.retryable.value" :busy="command.busy.value" @retry="command.retry" />
    <ErrorNotice :error="poll.error.value" />
    <div v-if="hint" class="notice" :role="hint.includes('一次') || hint.includes('请选择') || hint.includes('不接收') || hint.includes('超过') ? 'alert' : 'status'">{{ hint }}</div>
    <div class="workbench-grid">
      <section class="panel source-panel">
        <div class="section-heading"><h2>{{ draft.source === 'single' ? '原图' : '文件清单' }}</h2><span v-if="scan && draft.source === 'folder'" class="muted">{{ label(scan.status) }}</span><span v-if="upload && draft.source === 'single'" class="muted">{{ upload.width }} × {{ upload.height }}</span></div>
        <template v-if="draft.source === 'single'">
          <div class="drop-zone" :class="{ disabled: locked }" @dragover.prevent @drop.prevent="drop">
            <MediaPreview :media-id="upload?.thumbnail_media_id" :name="upload ? `${upload.original_name} 原图` : '商品原图'" empty="拖入 1 张商品图片" />
            <div class="drop-caption"><strong>{{ upload?.original_name || 'PNG / JPG 等静态图片' }}</strong><p>{{ !missing.length && runtimeReady ? '拖入或选择 1 张，校验通过且无警告后自动加入处理队列。' : '原图将先暂存；补齐配置后需要明确确认，不会自动开始。' }}</p><label for="single-file">{{ upload ? '另选一张原图' : '选择一张图片' }}</label><input id="single-file" type="file" :accept="inputAccept" :disabled="locked" @change="chooseFile" /></div>
          </div>
          <p class="muted footnote">这里只显示真实原图缩略图。处理完成后，在任务详情切换原图与成品；两者画布尺寸可能不同。</p>
        </template>
        <template v-else>
          <div v-if="!scan" class="empty-state"><svg width="44" height="36" viewBox="0 0 44 36" fill="none" aria-hidden="true"><path d="M3 10V5h14l5 5h19v23H3V10Z" stroke="currentColor" stroke-width="1.5"/><path d="M3 14h38" stroke="currentColor"/></svg><h3>从输入目录建立清单</h3><p>填写上方完整路径并扫描。保留子目录结构，不修改原图。</p></div>
          <div v-else-if="scanPending" class="empty-state" role="status"><h3>已发现 {{ scan.discovered_images }} 张图片</h3><p class="path">正在读取：{{ scan.current_directory || '等待扫描执行器' }}</p><p>扫描完成前总量未知，不显示估算百分比。</p></div>
          <ErrorNotice :error="scan?.error" />
          <template v-if="scan?.status === 'completed'">
            <div class="scan-summary">{{ scan.total_images }} 张候选图片 · {{ scan.directory_count }} 个目录 · 忽略 {{ scan.ignored_non_images }} 个非图片文件</div>
            <div class="scan-layout" :class="{ 'with-directories': draft.materialMode === 'per_directory' }">
              <div v-if="draft.materialMode === 'per_directory'" class="directory-list"><h3>配置目录</h3><label class="small-label" for="directory-select">当前目录（含完整路径）</label><select id="directory-select" v-model="selectedDirectory" :disabled="locked"><option value=".">根目录 · 全局配置</option><option v-for="directory in directories.items.value.filter(item => item.relative_path !== '.')" :key="directory.relative_path" :value="directory.relative_path">{{ directory.relative_path }}{{ draft.overrides[directory.relative_path] ? ' · 已单独设置' : '' }}（直属 {{ directory.direct_image_count }} / 子树 {{ directory.subtree_image_count }}）</option></select><p class="muted">设置同时作用于未覆盖的后代。比例对整批生效。</p><ul class="directory-buttons"><li v-for="directory in directories.items.value" :key="directory.relative_path"><button :class="{ selected: selectedDirectory === directory.relative_path }" :disabled="locked" @click="selectedDirectory = directory.relative_path"><span class="path">{{ directory.relative_path }}</span><small>直属 {{ directory.direct_image_count }} / 子树 {{ directory.subtree_image_count }}<br v-if="draft.overrides[directory.relative_path]" />{{ draft.overrides[directory.relative_path] ? '已单独设置' : '' }}</small></button></li></ul><Pager :count="directories.count.value" :total="directories.total.value" :next="directories.next.value" :loading="directories.loading.value" :error="directories.error.value" @more="directories.more" @refresh="directories.refresh" /></div>
              <div class="min-zero"><div class="filters"><div class="field"><label for="scan-directory-filter">文件目录范围</label><select id="scan-directory-filter" v-model="scanFilter"><option value="">全部目录</option><option v-for="directory in directories.items.value" :key="directory.relative_path" :value="directory.relative_path">{{ directory.relative_path }}</option></select></div><label v-if="scanFilter" class="check"><input v-model="includeDescendants" type="checkbox" />含后代目录</label></div>
                <button v-if="directories.next.value && draft.materialMode === 'uniform'" class="quiet" :disabled="directories.loading.value" @click="directories.more">加载更多目录选项</button>
                <ErrorNotice v-if="draft.materialMode === 'uniform'" :error="directories.error.value" />
                <div class="file-rows"><div v-for="file in files.items.value" :key="file.scan_item_id" class="file-row"><span class="sequence">{{ file.sequence }}</span><span class="path">{{ file.relative_path }}</span><small>{{ bytes(file.bytes) }}</small></div></div>
                <p v-if="files.total.value === 0" class="empty-inline">此范围没有候选图片。</p><Pager :count="files.count.value" :total="files.total.value" :next="files.next.value" :loading="files.loading.value" :error="files.error.value" @more="files.more" @refresh="files.refresh" />
              </div>
            </div>
          </template>
        </template>
      </section>
      <section class="panel configuration" aria-labelledby="materials-heading">
        <div class="section-heading"><h2 id="materials-heading">素材配置</h2><span class="muted">{{ editingChild ? '子目录覆盖' : '全局默认' }}</span></div>
        <div v-if="draft.source === 'folder'" class="field"><label for="material-mode">素材模式</label><select id="material-mode" :value="draft.materialMode" :disabled="locked" @change="changeMode"><option value="uniform">统一素材</option><option value="per_directory">按子目录配置</option></select></div>
        <p v-if="draft.materialMode === 'per_directory' && draft.source === 'folder'" class="current-directory path">当前目录：{{ selectedDirectory === '.' ? '根目录（编辑全局）' : selectedDirectory }}</p>
        <div v-if="editingChild" :key="selectedDirectory" class="material-fields"><RuleField v-for="role in roles" :key="role" :role="role" :model-value="currentOverride[role]" :disabled="locked" @update:model-value="setRule(role, $event)" @busy="assetBusy[role] = $event" /><small class="muted">草稿规则待服务校验，最终来源见下方“实际生效规则”。</small></div>
        <div v-else class="material-fields"><AssetField v-for="role in roles" :key="role" :role="role" :model-value="draft.globals[role]" :disabled="locked" @update:model-value="setGlobal(role, $event)" @busy="assetBusy[role] = $event" /></div>
        <div class="output-settings"><h3>整批输出</h3><label for="ratio">画布比例</label><select id="ratio" v-model="draft.ratio" :disabled="locked || !capabilities"><option v-for="ratio in capabilities?.ratios" :key="ratio" :value="ratio">{{ label(ratio) }}</option></select><p class="muted">PNG 成品 · 扩展画布保留完整前景，背景铺满。不覆盖来源不明的同名文件。</p>
          <details v-if="capabilities"><summary>固定排版参数</summary><p v-for="role in (['logo', 'watermark'] as const)" :key="role">{{ role === 'logo' ? 'Logo' : '水印' }}：{{ label(capabilities.layout_profile[role].anchor) }}，宽度 {{ capabilities.layout_profile[role].width_fraction * 100 }}%，不透明度 {{ capabilities.layout_profile[role].opacity * 100 }}%</p><p>边距：短边的 {{ capabilities.layout_profile.margin_fraction_of_short_side * 100 }}%</p><small>{{ capabilities.layout_profile.id }}</small></details>
        </div>
      </section>
    </div>
    <section v-if="plan" class="panel plan-panel" aria-labelledby="plan-heading">
      <div class="section-heading"><h2 id="plan-heading">处理前检查</h2><StatusBadge :status="expired && plan.status === 'ready' ? 'expired' : plan.status" /></div>
      <p v-if="planPending" role="status">正在校验来源、素材和输出位置；尚未开始处理。</p>
      <ErrorNotice :error="plan.error" />
      <p v-if="plan.summary" class="summary-line">候选 <strong>{{ plan.summary.candidate_count }}</strong> 张 / 排除素材 <strong>{{ plan.summary.excluded_asset_count }}</strong> 张 / 待处理 <strong>{{ plan.summary.will_process }}</strong> 张 / 跳过 {{ plan.summary.will_skip }} 张<template v-if="plan.summary.preflight_failed_items"> / 预知失败 {{ plan.summary.preflight_failed_items }} 张</template></p>
      <p v-if="plan.expires_at" class="muted">可提交至 {{ dateTime(plan.expires_at) }}。任何配置修改都需要重新检查。</p>
      <div v-for="issue in blockers" :key="issue.issue_id" class="notice danger" role="alert"><strong>不可开始：{{ issue.message }}</strong><small class="path">{{ issue.relative_path || issue.field }} · {{ issue.code }}</small></div>
      <div v-if="warnings.length" class="warning-list"><h3>请确认全部 {{ warnings.length }} 项警告</h3><label v-for="issue in warnings" :key="issue.issue_id" class="check warning-check"><input type="checkbox" :checked="acknowledged.includes(issue.issue_id)" :disabled="locked" @change="confirmWarning(issue.issue_id, $event)" /><span>{{ issue.message }}<small class="path">{{ issue.relative_path || issue.field }} · {{ issue.code }}</small></span></label></div>
      <details v-if="infos.length" class="info-issues"><summary>{{ infos.length }} 项说明（含素材排除）</summary><p v-for="issue in infos" :key="issue.issue_id" class="path">{{ issue.relative_path }}：{{ issue.message }} <small>{{ issue.code }}</small></p></details>
      <p v-if="inspecting" role="status">正在读取完整问题清单，完成前不能提交。</p>
      <template v-if="['ready', 'invalid', 'expired', 'consumed'].includes(plan.status)"><h3 class="ruled-heading">实际生效规则 <small>由服务端解析</small></h3><ResolvedRules :directories="resolved.items.value" /><Pager :count="resolved.count.value" :total="resolved.total.value" :next="resolved.next.value" :loading="resolved.loading.value" :error="resolved.error.value" @more="resolved.more" @refresh="resolved.refresh" /></template>
      <dl v-if="plan.snapshot" class="facts snapshot"><dt>计划模型</dt><dd>{{ plan.snapshot.model_id || '未选择' }}（实验用途）</dd><dt>比例 / 流水线</dt><dd>{{ label(plan.snapshot.ratio) }} / {{ plan.snapshot.pipeline_version || '未返回' }}</dd></dl>
    </section>
    <div class="submit-bar">
      <div class="min-zero"><strong>{{ draft.source === 'folder' ? `${scan?.total_images ?? '—'} 张候选图片` : upload?.original_name || '尚未选择原图' }}</strong><p v-if="missing.length" class="validation">还需要：{{ missing.join('；') }}</p><p v-else-if="!sourceReady" class="muted">{{ draft.source === 'folder' ? '请先扫描一个包含图片的目录。' : '选择一张原图后开始。' }}</p><p v-else-if="!runtimeReady" class="validation">请在本机启动器显式选择并确认实验模型，且确保 worker 就绪。</p><p v-else-if="stale" class="validation">配置已修改，旧计划已废弃。请重新检查。</p><p v-else class="muted">{{ planPending ? '正在检查配置…' : plan?.status === 'invalid' ? '请先修正阻断问题，再重新检查配置。' : '未提交草稿只保留在当前页面会话，刷新可能丢失。' }}</p></div>
      <div class="actions"><RouterLink v-if="plan?.job_id" :to="`/jobs/${id(plan.job_id)}`" class="button primary">查看已提交任务</RouterLink><template v-else-if="plan?.status === 'ready' && !expired"><button class="quiet" :disabled="locked" @click="createPlan(false)">重新检查</button><button class="primary" :disabled="locked || !canSubmit" @click="submitJob">{{ command.busy.value ? '正在提交…' : `开始处理 ${plan.summary?.total_items ?? '—'} 张` }}</button></template><button v-else class="primary" :disabled="locked || !sourceReady || !!missing.length || !runtimeReady" @click="createPlan(false)">{{ command.busy.value || planPending ? '正在检查…' : '检查配置' }}</button></div>
    </div>
  </div>
</template>
