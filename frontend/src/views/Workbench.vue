<script setup lang="ts">
import { computed, nextTick, onBeforeUnmount, onMounted, reactive, ref, shallowRef, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { capabilities, id, query, request, asError, unresolvedWrites, useCommand } from '../api'
import { allPages, usePager, usePoll } from '../composables'
import { bytes, dateTime, label } from '../format'
import type { ApiErrorBody, AssetRef, Background, Issue, Job, Materials, OverlayRule, Override, Plan, ResolvedDirectory, Role, Rule, Scan, ScanDirectory, ScanItem, Upload } from '../types'
import { previewScope } from '../materialScope'
import { tr, t, preferences, errorText } from '../i18n'
import { groupProducts, localImageWarning, pickProducts, relevantOverrides, consistentIssues, validStartNumber, type Product } from '../products'
import ProductList from '../components/ProductList.vue'
import ExistingOutputs from '../components/ExistingOutputs.vue'
import MaterialPresets from '../components/MaterialPresets.vue'
import LayoutPreview from '../components/LayoutPreview.vue'
import AssetField from '../components/AssetField.vue'
import ErrorNotice from '../components/ErrorNotice.vue'
import MediaPreview from '../components/MediaPreview.vue'
import Pager from '../components/Pager.vue'
import ResolvedRules from '../components/ResolvedRules.vue'
import RuleField from '../components/RuleField.vue'
import StatusBadge from '../components/StatusBadge.vue'

defineOptions({ name: 'Workbench' })
const router = useRouter()
const route = useRoute()
function freshSettings() {
  return { outputRoot: '', globals: { background: { kind: 'solid', color: '#FFFFFF' }, logo: null, watermark: null } as Materials, ratio: 'original', brightness: 100, tuneBrightness: false }
}
const settingsBySource = { single: freshSettings(), folder: freshSettings() }
const draft = reactive({
  source: 'folder' as 'folder' | 'single', inputRoot: '', materialMode: 'uniform' as 'uniform' | 'per_directory',
  ...settingsBySource.folder,
  productMode: true, autoNumber: true, startNumber: 1 as number | string,
  overrides: Object.create(null) as Record<string, Override>,
})
const desktopDirectory = computed(() => capabilities.value?.desktop_directory || '')
let initializedOutput = false
watch(desktopDirectory, path => {
  if (!path || initializedOutput) return
  initializedOutput = true
  const single = draft.source === 'single' ? draft : settingsBySource.single
  if (!single.outputRoot) single.outputRoot = path
}, { immediate: true })
const productMode = computed(() => draft.source === 'folder' && draft.productMode)
const numberingValid = computed(() => !productMode.value || !draft.autoNumber || validStartNumber(draft.startNumber))
const productGroups = shallowRef<Product[]>([])
const selectedProducts = shallowRef<string[]>([])
// Keep a subset across rescans of the same root without silently expanding it.
let previousSelection: string[] | null = null
function selectProducts(paths: string[]) {
  selectedProducts.value = paths
  previousSelection = paths.length === productGroups.value.length ? null : paths
}
const loadingProducts = ref(false)
const productError = shallowRef<ApiErrorBody | null>(null)
const existingAction = ref<'skip' | 'replace' | null>(null)
const existingDialog = ref<InstanceType<typeof ExistingOutputs>>()
const selectedImages = computed(() => {
  const selection = new Set(selectedProducts.value)
  return productGroups.value.reduce((sum, product) => sum + (selection.has(product.path) ? product.files.length : 0), 0)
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
const picking = ref<{ started: number; operation: string; purpose: 'input' | 'output' }>()
const automaticSingle = ref(false)
const showLayout = ref(false)
const dragging = ref(false)
const presetBusy = ref(false)
const fileInput = ref<HTMLInputElement>()
const planPanel = ref<HTMLElement>()
const outputField = ref<HTMLInputElement>()
let autoSubmit = false
let revision = 0
const scanPending = computed(() => !!scan.value && ['queued', 'scanning'].includes(scan.value.status))
const planPending = computed(() => !!plan.value && ['queued', 'preparing'].includes(plan.value.status))
const locked = computed(() => !!picking.value || presetBusy.value || command.locked.value || scanPending.value || planPending.value || inspecting.value || Object.values(assetBusy).some(Boolean) || unresolvedWrites.size > 0)
const perDirectory = computed(() => draft.source === 'folder' && draft.materialMode === 'per_directory')
const activeOverrides = computed(() => perDirectory.value
  ? relevantOverrides(draft.overrides, productMode.value ? selectedProducts.value : null, productGroups.value)
  : [])
const editingChild = computed(() => perDirectory.value && selectedDirectory.value !== '.')
const scope = computed(() => previewScope(editingChild.value ? selectedDirectory.value : '.', draft.globals, draft.overrides))
const customCount = computed(() => Object.keys(draft.overrides).length)
const emptyOverride = (path: string): Override => ({ relative_path: path, background: { mode: 'inherit' }, logo: { mode: 'inherit' }, watermark: { mode: 'inherit' } })
const activeEngine = computed(() => capabilities.value?.runtime.active_engine || 'local')
const activeEngineLabel = computed(() => activeEngine.value === 'tencent' ? t('腾讯云 · 商品抠图', 'Tencent Cloud · Product cutout') : activeEngine.value === 'volcengine' ? t('火山引擎 · 智能抠图', 'Volcengine · Smart cutout') : activeEngine.value === 'fal' ? 'fal.ai · BiRefNet v2' : activeEngine.value === 'photoroom' ? 'Photoroom' : t('本机模型', 'Local model'))
const engineReady = computed(() => {
  const runtime = capabilities.value?.runtime
  if (runtime?.engines?.length) {
    return runtime.engines.some(entry => entry.id === activeEngine.value && entry.ready)
  }
  return !!runtime?.model_ready && !!runtime?.worker_ready && runtime.blocking_reasons.length === 0
})
watch(activeEngine, () => { invalidate() })
const currentOverride = computed(() => draft.overrides[selectedDirectory.value] || emptyOverride(selectedDirectory.value))
const inputAccept = computed(() => capabilities.value?.input_formats.map(format => format === 'jpeg' ? '.jpg,.jpeg' : `.${format}`).join(',') || '.png,.jpg,.jpeg,.bmp,.webp')

function backgroundValid(value: Background) { return value.kind === 'solid' ? /^#[\dA-Fa-f]{6}$/.test(value.color) : !!value.asset_id }
const missing = computed(() => {
  const problems: string[] = []
  if (!productMode.value && !draft.outputRoot.trim()) problems.push(tr('填写输出目录'))
  if (productMode.value && !numberingValid.value) problems.push(t('起始编号须为 1 至 999999 的整数', 'Use a starting ID between 1 and 999999'))
  if (productMode.value && scan.value?.status === 'completed' && !selectedProducts.value.length) problems.push(t('至少勾选一个产品', 'Select at least one product'))
  if (!backgroundValid(draft.globals.background)) problems.push(tr('选择背景图片或填写有效颜色'))
  for (const role of ['logo', 'watermark'] as const) if (draft.globals[role] && !draft.globals[role]?.asset_id) problems.push(t('选择' + (role === 'logo' ? ' Logo' : '水印') + '素材，或设为不添加', 'Select a ' + role + ' or disable it'))
  if (!capabilities.value?.ratios.includes(draft.ratio)) problems.push(tr('选择服务支持的输出比例'))
  if (!engineReady.value) problems.push(tr('选择可用的抠图引擎'))
  for (const override of activeOverrides.value) {
    if (override.background.mode === 'set' && !backgroundValid(override.background.value)) problems.push(override.relative_path + t('：补齐背景', ' · Set a background'))
    for (const role of ['logo', 'watermark'] as const) { const rule = override[role]; if (rule.mode === 'set' && !rule.value.asset_id) problems.push(override.relative_path + t('：补齐 ', ' · Select a ') + role) }
  }
  return problems
})
const incomplete = computed(() => !backgroundValid(draft.globals.background)
  || [draft.globals.logo, draft.globals.watermark].some(value => value && !value.asset_id)
  || !capabilities.value?.ratios.includes(draft.ratio))
function applyPreset(materials: Materials, ratio: string) {
  draft.globals = materials
  draft.ratio = ratio
  hint.value = perDirectory.value && customCount.value ? '已应用方案，子目录仍保留单独设置的素材。' : ''
}
async function browse(purpose: 'input' | 'output') {
  if (locked.value) return
  if (!capabilities.value?.folder_picker) {
    document.getElementById(purpose + '-root')?.focus()
    return
  }
  await command.execute<{ operation: string }>('/folders/' + purpose + '/browse', {}, result => {
    picking.value = { ...result, purpose, started: Date.now() }
  })
}
watch(() => capabilities.value?.model_setup, state => {
  const pending = picking.value
  if (!pending || !state) return
  if (state.operation !== pending.operation) {
    if (Date.now() - pending.started > 5000) {
      picking.value = undefined
      hint.value = '目录选择已结束，请重新选择。'
    }
    return
  }
  if (state.phase === 'browsing') return
  picking.value = undefined
  if (state.phase === 'failed') { hint.value = state.message || '请粘贴目录路径。'; return }
  if (!state.directory) return
  if (pending.purpose === 'input') {
    if (state.directory !== draft.inputRoot && customCount.value && !window.confirm(t('更换原图目录会清空子目录素材设置，继续吗？', 'Changing the source folder clears subfolder rules. Continue?'))) return
    draft.inputRoot = state.directory
    void startScan()
  } else draft.outputRoot = state.directory
})
const sourceReady = computed(() => draft.source === 'single' ? !!upload.value : scan.value?.status === 'completed' && !!scan.value.total_images)
const expired = computed(() => !!plan.value?.expires_at && new Date(plan.value.expires_at).getTime() <= now.value)
const warnings = computed(() => issues.value.filter(issue => issue.severity === 'warning'))
const blockers = computed(() => issues.value.filter(issue => issue.severity === 'blocking'))
const infos = computed(() => issues.value.filter(issue => issue.severity === 'info'))
const isolatedWarnings = computed(() => productMode.value ? warnings.value.filter(localImageWarning) : [])
const consentWarnings = computed(() => productMode.value ? warnings.value.filter(issue => !localImageWarning(issue)) : warnings.value)
const allWarningsChecked = computed(() => consentWarnings.value.length > 0 && consentWarnings.value.every(issue => acknowledged.value.includes(issue.issue_id)))
const someWarningsChecked = computed(() => consentWarnings.value.some(issue => acknowledged.value.includes(issue.issue_id)))
const existingCount = computed(() => plan.value?.summary?.existing_count ?? 0)
const protectedCount = computed(() => plan.value?.summary?.protected_count ?? 0)
const needsDecision = computed(() => productMode.value && existingCount.value + protectedCount.value > 0 && existingAction.value === null)
const replacing = computed(() => existingAction.value === 'replace' ? existingCount.value : 0)
const replaceableOutputs = computed(() => {
  const paths = new Map(productGroups.value.flatMap(group => group.files.map(file => [file.relative_path, file.output_relative_path!] as const)))
  return infos.value.filter(issue => issue.code === 'PRODUCT_EXISTS' && issue.relative_path).map(issue => paths.get(issue.relative_path!) ?? issue.relative_path!)
})
const canSubmit = computed(() => !needsDecision.value && plan.value?.status === 'ready' && !expired.value && issuesLoaded.value === plan.value.plan_id && plan.value.issue_counts.blocking === 0 && blockers.value.length === 0 && warnings.value.length === plan.value.issue_counts.warning && warnings.value.every(issue => acknowledged.value.includes(issue.issue_id)) && engineReady.value)

function invalidate() {
  revision++
  existingAction.value = null
  if (plan.value) stale.value = true
  plan.value = null; issues.value = []; acknowledged.value = []; issuesLoaded.value = ''; autoSubmit = false
}
watch(draft, invalidate, { deep: true, flush: 'sync' })
watch(() => draft.inputRoot.trim(), () => {
  scan.value = null
  previousSelection = null
  selectDirectory('.')
  draft.overrides = Object.create(null)
}, { flush: 'sync' })
watch([() => draft.productMode, () => draft.autoNumber, () => draft.startNumber], () => {
  if (!scan.value) return
  scan.value = null
  selectDirectory('.')
  showLayout.value = false
  hint.value = t('保存方式或编号已更改，请重新扫描。', 'Output mode or numbering changed. Scan the folder again.')
}, { flush: 'sync' })
watch(selectedProducts, () => { if (productMode.value) invalidate() }, { flush: 'sync' })
watch(() => capabilities.value?.runtime.model_id, (next, previous) => {
  if (previous !== undefined && next !== previous && !plan.value?.job_id) invalidate()
})
watch(upload, invalidate, { flush: 'sync' })
watch(() => capabilities.value?.ratios, values => { if (values?.length && !values.includes(draft.ratio) && !locked.value) draft.ratio = values[0]! })

const scanBase = computed(() => scan.value?.status === 'completed' ? `/scans/${id(scan.value.scan_id)}` : '')
const directories = usePager<ScanDirectory>(computed(() => scanBase.value ? `${scanBase.value}/directories` : ''), item => item.relative_path)
const files = usePager<ScanItem>(computed(() => scanBase.value && !draft.productMode ? query(`${scanBase.value}/items`, { directory: scanFilter.value, include_descendants: scanFilter.value ? includeDescendants.value : undefined }) : ''), item => item.scan_item_id)
const resolved = usePager<ResolvedDirectory>(computed(() => plan.value && ['ready', 'invalid', 'expired', 'consumed'].includes(plan.value.status) ? `/plans/${id(plan.value.plan_id)}/directories` : ''), item => item.relative_path)

async function loadProducts() {
  const current = scan.value
  const base = scanBase.value
  if (!draft.productMode || !current || !base) return
  loadingProducts.value = true
  productError.value = null
  try {
    const items = await allPages<ScanItem>(base + '/items')
    if (scan.value !== current) return
    productGroups.value = groupProducts(items, current.total_images ?? 0)
    selectedProducts.value = pickProducts(productGroups.value, previousSelection)
    if (previousSelection && !selectedProducts.value.length && productMode.value) {
      hint.value = t('之前勾选的产品已不在此目录，请重新选择。', 'Previously selected products are missing. Select products to continue.')
    }
  } catch (error) {
    if (scan.value === current) productError.value = asError(error)
  } finally {
    if (scan.value === current) loadingProducts.value = false
  }
}
watch(scanBase, () => {
  loadingProducts.value = false
  productGroups.value = []
  selectedProducts.value = []
  productError.value = null
  void loadProducts()
})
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
function selectDirectory(path: string) {
  selectedDirectory.value = path
  scanFilter.value = path === '.' ? '' : path
  includeDescendants.value = path !== '.'
}
function changeMode(mode: 'uniform' | 'per_directory') {
  if (locked.value || mode === draft.materialMode) return
  draft.materialMode = mode
  selectDirectory('.')
  hint.value = ''
}
function changeSource(source: 'folder' | 'single') {
  if (locked.value || draft.source === source) return
  settingsBySource[draft.source] = { globals: draft.globals, outputRoot: draft.outputRoot, ratio: draft.ratio, brightness: draft.brightness, tuneBrightness: draft.tuneBrightness }
  Object.assign(draft, settingsBySource[source])
  showLayout.value = false
  draft.source = source
  hint.value = ''
  stale.value = false
  command.error.value = null
}
watch([() => route.path, () => route.query.source, locked], ([path, source, busy]) => {
  if (path !== '/workbench' || busy || (source !== 'single' && source !== 'folder')) return
  changeSource(source)
  const query = { ...route.query }
  delete query.source
  void router.replace({ path, query })
}, { immediate: true })
async function startScan() {
  if (locked.value || !draft.inputRoot.trim() || !numberingValid.value) return
  if (!productMode.value && customCount.value) {
    if (!window.confirm(tr('重新扫描将清空子目录素材设置，继续吗？'))) return
    draft.overrides = Object.create(null)
  }
  showLayout.value = false
  invalidate(); selectDirectory('.')
  hint.value = ''
  await command.execute<Scan>('/scans', {
    input_root: draft.inputRoot.trim(),
    ...(productMode.value ? { product_mode: true, auto_number: draft.autoNumber, start_number: draft.autoNumber ? draft.startNumber : 1 } : {}),
  }, result => { scan.value = result })
}
async function createPlan(automatic = false) {
  if (locked.value || !sourceReady.value || missing.value.length || !engineReady.value || !capabilities.value) return
  invalidate(); stale.value = false; hint.value = ''
  autoSubmit = automatic
  const source = draft.source === 'single' ? { kind: 'single', upload_id: upload.value!.upload_id } : { kind: 'folder', scan_id: scan.value!.scan_id }
  await command.execute<Plan>('/plans', {
    source, output_root: productMode.value ? draft.inputRoot.trim() : draft.outputRoot.trim(),
    ...(productMode.value ? { product_mode: true, products: selectedProducts.value } : {}),
    material_mode: draft.source === 'single' ? 'uniform' : draft.materialMode,
    globals: draft.globals, overrides: activeOverrides.value,
    ratio: draft.ratio, brightness: draft.tuneBrightness ? draft.brightness : 100, engine: activeEngine.value, output_format: 'png', skip_policy: 'never', expected_capabilities_revision: capabilities.value.capabilities_revision,
  }, result => { plan.value = result })
}
const previewOpen = ref(false)
const previewBrightness = ref(100)
const previewLoading = ref(false)
const previewFailed = ref('')
const previewVersion = ref(0)
let previewTimer: ReturnType<typeof setTimeout> | undefined
let previewConfirmed = false
const previewUrl = computed(() => {
  if (!previewOpen.value || !plan.value) return ''
  return '/api/v1/plans/' + encodeURIComponent(plan.value.plan_id) + '/brightness-preview?brightness=' + previewBrightness.value + '&v=' + previewVersion.value
})
function openBrightnessPreview() {
  if (!plan.value) return
  previewBrightness.value = draft.brightness
  previewOpen.value = true
  previewFailed.value = ''
  previewLoading.value = true
  previewVersion.value++
}
function closeBrightnessPreview() {
  previewOpen.value = false
  previewConfirmed = false
  previewFailed.value = ''
  if (previewTimer) clearTimeout(previewTimer)
}
function schedulePreview() {
  if (!previewOpen.value) return
  previewLoading.value = true
  previewFailed.value = ''
  if (previewTimer) clearTimeout(previewTimer)
  previewTimer = setTimeout(() => { previewVersion.value++ }, 250)
}
function previewLoaded() { previewLoading.value = false }
function previewFailedToLoad() {
  previewLoading.value = false
  previewFailed.value = t('预览生成失败，请确认模型已就绪后重试。', 'Preview failed. Check that the model is ready and retry.')
}
async function confirmBrightness() {
  const current = plan.value
  if (!current) return
  const chosen = previewBrightness.value
  previewOpen.value = false
  previewConfirmed = true
  const frozen = Number(current.snapshot?.brightness ?? 100)
  if (frozen !== chosen) {
    draft.brightness = chosen
    await createPlan(true)
  } else {
    autoSubmit = false
    await doSubmitJob()
  }
}

async function submitJob() {
  if (!canSubmit.value || locked.value || !plan.value) return
  if (draft.tuneBrightness && !previewConfirmed) {
    autoSubmit = false
    openBrightnessPreview()
    return
  }
  await doSubmitJob()
}

async function doSubmitJob() {

  if (!canSubmit.value || locked.value || !plan.value) return
  autoSubmit = false
  const current = plan.value
  await command.execute<Job>('/jobs', {
    plan_id: current.plan_id, expected_plan_revision: current.revision,
    acknowledge_warning_ids: warnings.value.map(issue => issue.issue_id),
    ...(productMode.value && existingAction.value ? { existing_action: existingAction.value } : {}),
  }, async result => {
    previewConfirmed = false
    plan.value = { ...current, status: 'consumed', job_id: result.job_id }
    await router.push(`/jobs/${id(result.job_id)}`)
  })
}
watch(command.error, failure => {
  if (failure?.code === 'PLAN_ALREADY_CONSUMED') {
    const jobId = failure.job_id || failure.details?.find(detail => detail.job_id)?.job_id
    if (jobId) void router.push(`/jobs/${id(jobId)}`)
  }
  if (failure && ['PLAN_EXPIRED', 'PLAN_STALE', 'SCAN_STALE', 'PRODUCT_MAPPING_CHANGED', 'CAPABILITIES_CHANGED', 'OUTPUT_CONFLICT', 'RESOURCE_EXPIRED', 'REVISION_CONFLICT', 'PLAN_NOT_READY'].includes(failure.code)) {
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
  if (capabilities.value && file.size > capabilities.value.limits.upload_bytes) { hint.value = t('图片超过本机服务的上传限制', 'Photo exceeds the upload limit') + ' · ' + bytes(capabilities.value.limits.upload_bytes); return }
  const automatic = automaticSingle.value && missing.value.length === 0 && engineReady.value
  const data = new FormData(); data.append('file', file)
  invalidate(); upload.value = null; hint.value = '正在接收并校验原图…'
  await command.execute<Upload>('/uploads', data, async result => {
    upload.value = result
    showLayout.value = false
    hint.value = automatic ? '原图已接收，正在检查配置。' : ''
    if (automatic) await createPlan(true)
    else if (!draft.outputRoot.trim()) outputField.value?.focus({ preventScroll: true })
  })
}
async function nextImage() {
  showLayout.value = false
  await nextTick()
  fileInput.value?.click()
}
function chooseFile(event: Event) { const input = event.target as HTMLInputElement; if (input.files) void acceptFiles(input.files); input.value = '' }
function leaveDrop(event: DragEvent) {
  if (!(event.relatedTarget instanceof Node && (event.currentTarget as Element).contains(event.relatedTarget))) dragging.value = false
}
function drop(event: DragEvent) {
  dragging.value = false
  if (locked.value || !event.dataTransfer) return
  const entries = Array.from(event.dataTransfer.items)
  if (entries.some(item => item.webkitGetAsEntry?.()?.isDirectory)) { hint.value = '不接收拖入的目录，请使用文件夹批量并填写路径。'; return }
  void acceptFiles(event.dataTransfer.files)
}
async function chooseExisting(action: 'skip' | 'replace') {
  if (!needsDecision.value || locked.value || expired.value || (action === 'replace' && !existingCount.value)) return
  existingAction.value = action
  if (canSubmit.value) await submitJob()
  else planPanel.value?.scrollIntoView({ block: 'nearest' })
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
    if (!consistentIssues(current, issues.value)) throw new Error(t('预检问题数量与摘要不一致，请重新读取，暂不允许提交。', 'Issue count mismatch. Reload the list before submitting.'))
    issuesLoaded.value = current.plan_id
    acknowledged.value = isolatedWarnings.value.map(issue => issue.issue_id)
    if (autoSubmit && consentWarnings.value.length) { autoSubmit = false; hint.value = '预检有警告，已停止自动提交。请逐项确认后开始处理。' }
  } finally { inspecting.value = false }
  if (current.status === 'ready' && needsDecision.value) {
    autoSubmit = false
    await nextTick()
    existingDialog.value?.show()
  } else if (autoSubmit && canSubmit.value) await submitJob()
  else if (blockers.value.length || warnings.value.length || current.status === 'ready') {
    planPanel.value?.scrollIntoView({ block: 'nearest' })
  }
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
function toggleAllWarnings(event: Event) {
  const checked = (event.target as HTMLInputElement).checked
  const ids = new Set(consentWarnings.value.map(issue => issue.issue_id))
  acknowledged.value = checked
    ? [...new Set([...acknowledged.value, ...ids])]
    : acknowledged.value.filter(value => !ids.has(value))
}
function preventDraftLoss(event: BeforeUnloadEvent) {
  const single = draft.source === 'single' ? draft.outputRoot : settingsBySource.single.outputRoot
  const folder = draft.source === 'folder' ? draft.outputRoot : settingsBySource.folder.outputRoot
  if (upload.value || draft.inputRoot || folder || (single && single !== desktopDirectory.value)) {
    event.preventDefault()
    event.returnValue = ''
  }
}
onMounted(() => window.addEventListener('beforeunload', preventDraftLoss))
onBeforeUnmount(() => window.removeEventListener('beforeunload', preventDraftLoss))
const roles: Role[] = ['background', 'logo', 'watermark']
</script>

<template>
  <div class="workbench">
    <div class="page-intro">
      <div class="segmented slide-choice source-choice" :aria-label="tr('输入方式')">
        <button :class="{ selected: draft.source === 'folder' }" :aria-pressed="draft.source === 'folder'" :disabled="locked" @click="changeSource('folder')">
          <svg viewBox="0 0 24 24"><path d="M3 6h7l2 2h9v12H3zM3 10h18"/></svg>{{ tr('文件夹批量') }}
        </button>
        <button :class="{ selected: draft.source === 'single' }" :aria-pressed="draft.source === 'single'" :disabled="locked" @click="changeSource('single')">
          <svg viewBox="0 0 24 24"><rect x="3" y="3" width="18" height="18" rx="3"/><path d="M3 17l6-6 5 5 3-3 4 4"/><circle cx="15" cy="8" r="1"/></svg>{{ tr('单图处理') }}
        </button>
      </div>
      <MaterialPresets :materials="draft.globals" :ratio="draft.ratio" :disabled="locked || editingChild" :incomplete="incomplete" @apply="applyPreset" @busy="presetBusy = $event" />
    </div>
    <p v-if="picking" class="notice" role="status">{{ tr('请在系统窗口中选择') }}{{ picking.purpose === 'input' ? tr('原图') : tr('成品') }}{{ tr('文件夹。') }}</p>
    <ErrorNotice :error="command.error.value" :retry="command.retryable.value" :busy="command.busy.value" @retry="command.retry" />
    <ErrorNotice :error="poll.error.value" />
    <div v-if="hint" class="notice" :role="hint.includes('一次') || hint.includes('请选择') || hint.includes('不接收') || hint.includes('超过') ? 'alert' : 'status'">{{ tr(hint) }}</div>
    <div class="workbench-grid">
      <section class="panel source-panel">
        <div class="section-heading">
          <h2>{{ draft.source === 'single' ? tr('商品原图') : tr('图片来源') }}</h2>
          <span v-if="scan && draft.source === 'folder'" class="muted">{{ label(scan.status) }}</span>
          <label v-if="draft.source === 'single'" class="check auto-option"><input v-model="automaticSingle" type="checkbox" :disabled="locked" />{{ tr('选图后自动处理') }}</label>
        </div>
        <div v-if="draft.source === 'folder'" class="field path-field">
          <label for="input-root">{{ tr('输入目录') }}</label>
          <div class="input-action"><input id="input-root" v-model="draft.inputRoot" :disabled="locked" :placeholder="tr('粘贴原图文件夹路径')" autocomplete="off" spellcheck="false" @keydown.enter.prevent="startScan()" />
            <button v-if="capabilities?.folder_picker" :disabled="locked" @click="browse('input')">{{ tr('选择文件夹') }}</button>
            <button v-if="draft.inputRoot || !capabilities?.folder_picker" :disabled="locked || !draft.inputRoot.trim() || !numberingValid" @click="startScan()">{{ scanPending ? tr('扫描中…') : scan ? tr('重新扫描') : tr('扫描') }}</button>
          </div>
        </div>
        <template v-if="draft.source === 'folder'">
          <div class="batch-options">
            <label class="check"><input id="product-mode" v-model="draft.productMode" type="checkbox" :disabled="locked" />
              {{ t('保存到各产品的「产品成图」文件夹', 'Save in each product’s “产品成图” folder') }}
            </label>
            <template v-if="productMode">
              <label class="check"><input id="auto-number" v-model="draft.autoNumber" type="checkbox" :disabled="locked" />
                {{ t('按顺序自动编号', 'Auto-number products') }}
              </label>
              <label v-if="draft.autoNumber" class="start-id" for="start-number">{{ t('起始编号', 'First ID') }}
                <input id="start-number" v-model.number="draft.startNumber" type="number" min="1" max="999999" step="1" :aria-invalid="!numberingValid" :disabled="locked" />
              </label>
            </template>
          </div>
          <p v-if="!numberingValid" class="validation">{{ t('起始编号须为 1 至 999999 的整数。', 'Enter a whole number from 1 to 999999.') }}</p>
          <p v-else-if="productMode" class="path-help">
            {{ t('每个一级子目录对应一个产品，原文件夹和原图不改名。取消保存勾选可改用独立输出目录。', 'Each top-level subfolder is one product. Originals keep their names. Uncheck the save option for a separate output folder.') }}
            <span v-if="draft.autoNumber">{{ t('已有编号保持不变。', 'Assigned IDs stay unchanged.') }}</span>
          </p>
          <p v-if="productMode && draft.autoNumber && numberingValid && !scan" class="path-help">
            {{ t('新产品示例', 'Example') }} · {{ t('产品文件夹', 'Product folder') }}/产品成图/{{ String(draft.startNumber).padStart(3, '0') }}-01.png
          </p>
        </template>
        <div v-if="!productMode" class="field path-field">
          <div class="section-heading">
            <label for="output-root">{{ tr('输出目录') }}</label>
            <template v-if="draft.source === 'single' && desktopDirectory">
              <small v-if="draft.outputRoot === desktopDirectory">{{ t('默认保存到桌面','Desktop by default') }}</small>
              <button v-else type="button" class="text-button" :disabled="locked" @click="draft.outputRoot = desktopDirectory">{{ t('恢复桌面','Use Desktop') }}</button>
            </template>
          </div>
          <div class="input-action"><input id="output-root" ref="outputField" v-model="draft.outputRoot" :disabled="locked" :placeholder="tr('成品保存位置，例如 E:\\商品成品')" autocomplete="off" spellcheck="false" />
            <button v-if="capabilities?.folder_picker" :disabled="locked" @click="browse('output')">{{ tr('选择目录') }}</button>
          </div>
        </div>
        <p v-if="draft.source === 'folder' && !productMode" class="path-help">{{ tr('保留原有子目录结构。输入与输出目录需分开，不能相互包含。') }}</p>
        <p v-if="draft.source === 'single' && capabilities && !desktopDirectory && !draft.outputRoot" class="path-help">{{ t('无法使用本机桌面，请选择其他保存目录。','Desktop unavailable. Choose a local output folder.') }}</p>
        <p v-if="draft.source === 'single'" class="path-help">
          {{ preferences.single_priority ? t('单图优先，批量处理完当前图片后会先处理单图。', 'Single images take priority after the current batch image finishes.') : t('按提交顺序处理，可在系统设置开启单图优先。', 'Processed in submission order. Enable single-image priority in Settings.') }}
          {{ t('单图素材和输出位置单独保存。', 'Single-image settings are independent of the batch.') }}
        </p>
        <p v-if="draft.source === 'single' && automaticSingle" class="path-help">{{ tr('配置齐全时，选图后通过检查且无警告就会自动开始。') }}</p>
        <div class="canvas-tools">
          <strong>{{ showLayout ? tr('排版示意') : productMode ? t('产品清单','Products') : draft.source === 'folder' ? tr('文件清单') : tr('原图预览') }}</strong>
          <button class="text-button" :aria-pressed="showLayout" @click="showLayout = !showLayout">{{ showLayout ? (productMode ? t('返回产品清单','Back to products') : draft.source === 'folder' ? t('返回文件清单','Back to files') : t('返回原图','Back to original')) : t('查看排版示意','Preview layout') }}</button>
        </div>
        <LayoutPreview v-if="showLayout" :materials="scope.materials" :ratio="draft.ratio" :source="draft.source === 'single' ? upload : null" />
        <template v-else-if="draft.source === 'single'">
          <input id="single-file" tabindex="-1" ref="fileInput" class="sr-only file-control" :aria-label="tr('选择一张商品图片')" type="file" :accept="inputAccept" :disabled="locked" @change="chooseFile" />
          <div class="drop-zone" :class="{ disabled: locked, dragging }" @dragover.prevent="dragging = !locked" @dragleave="leaveDrop" @drop.prevent="drop">
            <template v-if="upload">
              <MediaPreview :media-id="upload.thumbnail_media_id" :name="upload.original_name + tr(' 原图')" />
              <div class="selected-file"><span class="path">{{ upload.original_name }}<small>{{ upload.width }} × {{ upload.height }} · {{ bytes(upload.bytes) }}</small></span>
                <button :disabled="locked" @click="fileInput?.click()">{{ tr('换一张') }}</button>
                <button class="quiet" :disabled="locked" @click="upload = null; hint = ''">{{ tr('移除') }}</button>
              </div>
            </template>
            <button v-else class="pick-area" :disabled="locked" @click="fileInput?.click()">
              <svg viewBox="0 0 96 80" aria-hidden="true"><rect x="14" y="15" width="58" height="49" rx="7" fill="#ccdbff" transform="rotate(-12 43 40)"/><rect x="24" y="18" width="61" height="50" rx="7" fill="white" stroke="#7895ec" stroke-width="2"/><circle cx="67" cy="31" r="5" fill="#f7bf6a"/><path d="m29 59 18-23 14 17 8-10 11 16z" fill="#7292ef"/></svg>
              <strong>{{ tr('拖入一张商品图，或点击选择') }}</strong>
              <small>{{ tr('JPG、PNG、WebP、BMP · 单张最大') }} {{ bytes(capabilities?.limits.upload_bytes || 0) }}</small>
              <span>{{ tr('选择图片') }}</span>
            </button>
          </div>
        </template>
        <template v-else>
          <button v-if="!scan" class="pick-area batch" :disabled="locked || !numberingValid" @click="draft.inputRoot.trim() ? startScan() : browse('input')">
            <svg viewBox="0 0 96 80" aria-hidden="true"><path fill="#5476dd" d="M11 21q0-5 5-5h23l8 8h32q5 0 5 5v34H11z"/><rect x="21" y="20" width="49" height="37" rx="4" fill="#eef3ff" transform="rotate(-9 45 39)"/><rect x="28" y="13" width="48" height="39" rx="4" fill="white" stroke="#92abf1" stroke-width="1.5" transform="rotate(9 52 33)"/><circle cx="63" cy="25" r="4" fill="#f5be66"/><path d="m32 39 12-14 10 11 6-5 13 11" fill="#93b1f8"/><path d="M8 38q0-4 5-4h70q5 0 4 5l-5 24q-1 5-6 5H19q-5 0-6-5z" fill="#abc4ff" stroke="#7699ee"/><path d="M41 51h13m-6.5-6.5v13" stroke="#fff" stroke-width="3" stroke-linecap="round"/></svg>
            <strong>{{ tr('批量处理整个文件夹') }}</strong><small>{{ tr('支持 JPG、PNG、WebP、BMP，原图保持不变') }}</small>
            <span>{{ draft.inputRoot.trim() ? tr('扫描文件夹') : capabilities?.folder_picker ? tr('选择原图文件夹') : tr('填写输入目录') }}</span>
          </button>
          <div v-else-if="scanPending" class="empty-state" role="status"><h3>{{ tr('已发现') }} {{ scan.discovered_images }} {{ tr('张图片') }}</h3><p class="path">{{ tr('正在读取：') }}{{ scan.current_directory || tr('等待扫描执行器') }}</p><p>{{ tr('扫描完成前总量未知，不显示估算百分比。') }}</p></div>
          <ErrorNotice :error="scan?.error" />
          <template v-if="scan?.status === 'completed' && productMode">
            <details v-if="scan.inaccessible_paths?.length" class="notice warning">
              <summary>{{ t('已跳过无权读取的路径，请检查权限后重扫', 'Access denied. Check permissions and rescan these skipped paths') }} · {{ scan.inaccessible_paths.length }}</summary>
              <div v-for="path in scan.inaccessible_paths" :key="path" class="path">{{ path }}</div>
            </details>
            <details v-if="scan.unowned_folders?.length" class="notice warning">
              <summary>{{ t('已排除并保护未由本程序管理的成图目录', 'Unmanaged output folders excluded and protected') }} · {{ scan.unowned_folders.length }}</summary>
              <div v-for="path in scan.unowned_folders" :key="path" class="path">{{ path }}</div>
            </details>
            <div v-if="loadingProducts" class="empty-inline" role="status">{{ t('正在读取完整产品清单…','Loading all products…') }}</div>
            <template v-else-if="productError">
              <ErrorNotice :error="productError" />
              <button :disabled="locked" @click="loadProducts">{{ t('重新读取产品清单','Reload products') }}</button>
            </template>
            <ProductList v-else :key="scan.scan_id" :products="productGroups" :selected="selectedProducts" :disabled="locked" :per-directory="perDirectory"
              :current="selectedDirectory" @select="selectProducts" @configure="selectDirectory" />
          </template>
          <template v-else-if="scan?.status === 'completed'">
            <div class="scan-summary">{{ scan.total_images }} {{ tr('张候选图片 ·') }} {{ scan.directory_count }} {{ tr('个目录 · 忽略') }} {{ scan.ignored_non_images }} {{ tr('个非图片文件') }}</div>
            <div class="scan-layout" :class="{ 'with-directories': draft.materialMode === 'per_directory' }">
              <div v-if="perDirectory" class="directory-list">
                <h3>{{ tr('选择要配置的目录') }}</h3>
                <ul class="directory-buttons">
                  <li v-for="directory in directories.items.value" :key="directory.relative_path">
                    <button :class="{ selected: selectedDirectory === directory.relative_path }" :aria-pressed="selectedDirectory === directory.relative_path" :disabled="locked" @click="selectDirectory(directory.relative_path)">
                      <span class="path">{{ directory.relative_path === '.' ? tr('全局默认') : directory.relative_path }}</span>
                      <small>{{ directory.subtree_image_count }} {{ tr('张（含子目录）') }}{{ draft.overrides[directory.relative_path] ? tr(' · 已单独设置') : '' }}</small>
                    </button>
                  </li>
                </ul>
                <button v-if="directories.next.value" class="quiet" :disabled="directories.loading.value" @click="directories.more">{{ tr('更多目录') }}</button>
              </div>
              <div class="min-zero">
                <p v-if="perDirectory" class="scope-files path">{{ editingChild ? selectedDirectory + tr('（含子目录）') : tr('全部目录') }} {{ tr('· 仅筛选清单，提交时处理整批图片') }}</p>
                <div v-else class="filters"><div class="field"><label for="scan-directory-filter">{{ tr('文件目录范围') }}</label><select id="scan-directory-filter" v-model="scanFilter"><option value="">{{ tr('全部目录') }}</option><option v-for="directory in directories.items.value" :key="directory.relative_path" :value="directory.relative_path">{{ directory.relative_path }}</option></select></div><label v-if="scanFilter" class="check"><input v-model="includeDescendants" type="checkbox" />{{ tr('含后代目录') }}</label></div>
                <button v-if="directories.next.value && draft.materialMode === 'uniform'" class="quiet" :disabled="directories.loading.value" @click="directories.more">{{ tr('加载更多目录选项') }}</button>
                <ErrorNotice v-if="draft.materialMode === 'uniform'" :error="directories.error.value" />
                <div class="file-rows"><div v-for="file in files.items.value" :key="file.scan_item_id" class="file-row"><span class="sequence">{{ file.sequence }}</span><span class="path">{{ file.relative_path }}</span><small>{{ bytes(file.bytes) }}</small></div></div>
                <p v-if="files.total.value === 0" class="empty-inline">{{ tr('此范围没有候选图片。') }}</p><Pager :count="files.count.value" :total="files.total.value" :next="files.next.value" :loading="files.loading.value" :error="files.error.value" @more="files.more" @refresh="files.refresh" />
              </div>
            </div>
          </template>
        </template>
      </section>
      <section class="panel configuration" aria-labelledby="materials-heading">
        <div class="section-heading">
          <h2 id="materials-heading">{{ tr('素材配置') }}</h2>
          <span class="muted">{{ perDirectory ? customCount + tr(' 个目录已单独设置') : draft.source === 'folder' ? tr('整批生效') : tr('当前图片') }}</span>
        </div>
        <template v-if="draft.source === 'folder'">
          <div class="segmented slide-choice material-mode" role="group" :aria-label="tr('素材模式')">
            <button :class="{ selected: !perDirectory }" :aria-pressed="!perDirectory" :disabled="locked" @click="changeMode('uniform')">{{ tr('统一素材') }}</button>
            <button :class="{ selected: perDirectory }" :aria-pressed="perDirectory" :disabled="locked" @click="changeMode('per_directory')">{{ tr('按子目录配置') }}</button>
          </div>
          <div class="mode-guide" aria-live="polite">
            <p v-if="!perDirectory">{{ tr('整批共用一套背景、Logo 和水印。若不同商品需要不同素材，先分好文件夹，再选「按子目录配置」。') }}<span v-if="customCount">{{ tr('已保留') }} {{ customCount }} {{ tr('个子目录的设置，切回后生效。') }}</span></p>
            <p v-else-if="!scanBase">{{ tr('先扫描原图文件夹，再选子目录单独设置。例如鞋子用白底，箱包用蓝底。') }}</p>
            <p v-else-if="scan?.directory_count === 1">{{ tr('当前文件夹没有子目录，所有图片都用全局默认。') }}</p>
            <p v-else-if="!editingChild">{{ tr('先设全局默认，再选一个子目录，只改不同的素材。例如仅给「箱包」换蓝底。') }}</p>
            <p v-else>{{ tr('点「单独设置」只改这一项。下级目录会沿用这里的设置，也可以分别修改。') }}</p>
          </div>
          <div v-if="perDirectory && scanBase && scan?.directory_count !== 1" class="scope-select">
            <label class="path" for="directory-select">{{ tr('正在配置') }}{{ editingChild ? ' · ' + selectedDirectory : '' }}</label>
            <select id="directory-select" :value="selectedDirectory" :disabled="locked" @change="selectDirectory(($event.target as HTMLSelectElement).value)">
              <option value=".">{{ tr('全局默认') }}</option>
              <option v-if="editingChild && !directories.items.value.some(item => item.relative_path === selectedDirectory)" :value="selectedDirectory">{{ selectedDirectory }}</option>
              <option v-for="directory in directories.items.value.filter(item => item.relative_path !== '.')" :key="directory.relative_path" :value="directory.relative_path">{{ directory.relative_path }} · {{ directory.subtree_image_count }} {{ tr('张') }}{{ draft.overrides[directory.relative_path] ? tr(' · 已单独设置') : '' }}</option>
            </select>
            <button v-if="directories.next.value" class="quiet" :disabled="directories.loading.value" @click="directories.more">{{ tr('加载更多目录') }}</button>
            <ErrorNotice :error="directories.error.value" />
          </div>
        </template>
        <div v-if="editingChild" :key="selectedDirectory" class="material-fields">
          <RuleField v-for="role in roles" :key="role" :role="role" :model-value="currentOverride[role]" :source="scope.sources[role]" :effective="scope.materials[role]" :disabled="locked" @update:model-value="setRule(role, $event)" @busy="assetBusy[role] = $event" />
          <small class="muted">{{ t('单独设置只对选中范围内的图片生效。', 'Custom materials only affect images included in the batch.') }}</small>
        </div>
        <div v-else :key="draft.source" class="material-fields"><AssetField v-for="role in roles" :key="role" :role="role" :model-value="draft.globals[role]" :disabled="locked" @update:model-value="setGlobal(role, $event)" @busy="assetBusy[role] = $event" /></div>
        <div class="output-settings">
          <div class="split"><strong>{{ tr('画布比例') }}<small v-if="perDirectory" class="muted"> {{ tr('· 整批') }}</small></strong>
            <div class="segmented" :class="{ 'slide-choice': (capabilities?.ratios.length ?? 0) >= 2, triple: capabilities?.ratios.length === 3 }" :aria-label="tr('画布比例')"><button v-for="ratio in capabilities?.ratios" :key="ratio" :class="{ selected: draft.ratio === ratio }" :aria-pressed="draft.ratio === ratio" :disabled="locked" @click="draft.ratio = ratio">{{ ratio === 'original' ? tr('原图') : ratio }}</button></div>
          </div>
          <p class="muted">{{ tr('输出 PNG ·') }} {{ draft.ratio === 'original' ? tr('保留原图尺寸') : tr('扩展画布，保留完整前景') }}</p>
          <div class="split engine-row"><strong>{{ tr('抠图引擎') }}</strong>
            <span class="engine-current">{{ activeEngineLabel }}</span>
          </div>
          <p v-if="activeEngine !== 'local'" class="muted engine-note">{{ t('图片会离开本机并发送给所选厂商，由用户自行承担厂商条款、费用与额度；可在顶部「模型设置」切换。', 'Images leave this computer for the selected provider; provider terms, fees and quotas are your responsibility. Switch in Model settings.') }}</p>
          <p v-else class="muted engine-note">{{ t('在顶部「模型设置」可切换本机模型或外部 API 模型。', 'Switch local models or external API models in Model settings.') }}</p>
          <div class="split"><strong>{{ t('亮度调节', 'Brightness tuning') }}</strong>
            <label class="tune-toggle"><input type="checkbox" v-model="draft.tuneBrightness" :disabled="locked" :aria-label="t('亮度调节', 'Brightness tuning')" /></label>
          </div>
          <details v-if="capabilities"><summary>{{ tr('Logo 与水印位置') }}</summary><p>{{ t('Logo：左上角，宽 ', 'Logo: top left, width ') }}{{ capabilities.layout_profile.logo.width_fraction * 100 }}{{ t('%，左边距 ', '%, left margin ') }}{{ capabilities.layout_profile.logo.margin_x_fraction * 100 }}{{ t('%、上边距 ', '%, top margin ') }}{{ capabilities.layout_profile.logo.margin_y_fraction * 100 }}{{ t('%；水印：居中，宽 ', '%; watermark: centred, width ') }}{{ capabilities.layout_profile.watermark.width_fraction * 100 }}{{ t('%，在商品上方；商品：最大 ', '%, over the product; product: max ') }}{{ capabilities.layout_profile.product.max_width_fraction * 100 }}%×{{ capabilities.layout_profile.product.max_height_fraction * 100 }}{{ t('%，垂直中心 ', '%, vertical centre ') }}{{ capabilities.layout_profile.product.center_y_fraction * 100 }}%</p><small>{{ capabilities.layout_profile.id }}</small></details>
        </div>
      </section>
    </div>
    <section v-if="plan" ref="planPanel" class="panel plan-panel" aria-labelledby="plan-heading">
      <div class="section-heading"><h2 id="plan-heading">{{ tr('处理前检查') }}</h2><StatusBadge :status="expired && plan.status === 'ready' ? 'expired' : plan.status" /></div>
      <p v-if="planPending" role="status">{{ tr('正在校验来源、素材和输出位置；尚未开始处理。') }}</p>
      <ErrorNotice :error="plan.error" />
      <p v-if="plan.summary" class="summary-line">
        {{ t('候选','Candidates') }} <strong>{{ plan.summary.candidate_count }}</strong> · {{ t('排除素材','Excluded assets') }} {{ plan.summary.excluded_asset_count }} ·
        {{ t('待处理','To process') }} <strong>{{ plan.summary.will_process + replacing }}</strong> · {{ t('跳过','Skip') }} {{ plan.summary.will_skip - replacing }}
        <template v-if="plan.summary.preflight_failed_items"> · {{ t('预知失败','Detected issues') }} {{ plan.summary.preflight_failed_items }}</template>
      </p>
      <ExistingOutputs v-if="needsDecision && plan.status === 'ready'" ref="existingDialog" :key="plan.plan_id"
        :existing="existingCount" :protected-count="protectedCount" :total="plan.summary?.total_items ?? 0" :outputs="replaceableOutputs"
        :disabled="locked || expired || !engineReady" @choose="chooseExisting" />
      <p v-if="existingAction === 'replace' && !plan.job_id" class="notice warning">
        {{ t('已确认覆盖成图','Verified outputs to replace') }} · {{ existingCount }}
      </p>
      <p v-if="plan.expires_at" class="muted">{{ tr('可提交至') }} {{ dateTime(plan.expires_at) }}{{ tr('。任何配置修改都需要重新检查。') }}</p>
      <div v-for="issue in blockers" :key="issue.issue_id" class="notice danger" role="alert">
        <strong>{{ errorText(issue) }}</strong><small class="path">{{ issue.relative_path || issue.field }} · {{ issue.code }}</small>
      </div>
      <details v-if="isolatedWarnings.length" class="notice warning">
        <summary>{{ t('以下图片将记为失败，其余图片继续处理。', 'These images will be marked as failed. Others will continue.') }} · {{ isolatedWarnings.length }}</summary>
        <p v-for="issue in isolatedWarnings" :key="issue.issue_id" class="path">{{ issue.relative_path }} · {{ errorText(issue) }}</p>
      </details>
      <div v-if="consentWarnings.length" class="warning-list">
        <div class="warning-head">
          <h3>{{ t('请确认以下警告', 'Confirm these warnings') }} · {{ consentWarnings.length }}</h3>
          <label class="check warning-select-all">
            <input type="checkbox" :checked="allWarningsChecked" :indeterminate.prop="someWarningsChecked && !allWarningsChecked" :disabled="locked" @change="toggleAllWarnings" />
            <span>{{ allWarningsChecked ? t('取消全选', 'Deselect all') : t('全选', 'Select all') }}</span>
          </label>
        </div>
        <label v-for="issue in consentWarnings" :key="issue.issue_id" class="check warning-check">
          <input type="checkbox" :checked="acknowledged.includes(issue.issue_id)" :disabled="locked" @change="confirmWarning(issue.issue_id, $event)" />
          <span>{{ errorText(issue) }}<small class="path">{{ issue.relative_path || issue.field }} · {{ issue.code }}</small></span>
        </label>
      </div>
      <details v-if="infos.length" class="info-issues">
        <summary>{{ t('检查说明','Check details') }} · {{ infos.length }}</summary>
        <p v-for="issue in infos" :key="issue.issue_id" class="path">{{ issue.relative_path }} · {{ errorText(issue) }} <small>{{ issue.code }}</small></p>
      </details>
      <p v-if="inspecting" role="status">{{ tr('正在读取完整问题清单，完成前不能提交。') }}</p>
      <template v-if="['ready', 'invalid', 'expired', 'consumed'].includes(plan.status)"><h3 class="ruled-heading">{{ tr('实际生效规则') }} <small>{{ tr('由服务端解析') }}</small></h3><ResolvedRules :directories="resolved.items.value" /><Pager :count="resolved.count.value" :total="resolved.total.value" :next="resolved.next.value" :loading="resolved.loading.value" :error="resolved.error.value" @more="resolved.more" @refresh="resolved.refresh" /></template>
      <dl v-if="plan.snapshot" class="facts snapshot"><dt>{{ tr('计划模型') }}</dt><dd>{{ plan.snapshot.model_id || tr('未选择') }}{{ tr('（实验用途）') }}</dd><dt>{{ tr('比例 / 流水线') }}</dt><dd>{{ label(plan.snapshot.ratio) }} / {{ plan.snapshot.pipeline_version || tr('未返回') }}</dd></dl>
    </section>
    <div class="submit-bar">
      <div class="min-zero">
        <strong v-if="productMode && scanBase">{{ t('已选产品', 'Selected products') }} {{ selectedProducts.length }} · {{ selectedImages }} {{ t('张原图','originals') }}</strong>
        <strong v-else-if="draft.source === 'folder'">{{ scan ? (scan.total_images ?? scan.discovered_images) + t(' 张候选图片',' candidate images') : t('尚未添加图片','No images yet') }}</strong>
        <strong v-else>{{ upload?.original_name || t('尚未选择原图','No image selected') }}</strong>
        <p v-if="plan?.job_id" class="muted">{{ t('任务已提交，可以继续添加图片。','Job submitted. You can add more images.') }}</p>
        <p v-else-if="scanPending || loadingProducts" class="muted">{{ t('正在扫描文件夹…','Scanning folder…') }}</p>
        <p v-else-if="productError" class="validation">{{ t('请重新读取产品清单。','Please reload products.') }}</p>
        <p v-else-if="!sourceReady" class="muted">{{ draft.source === 'single' ? t('选择一张商品图片开始。','Select an image to begin.') : t('选择包含原图的文件夹并扫描。','Choose a source folder and scan it.') }}</p>
        <p v-else-if="missing.length" class="validation">{{ missing.join(' · ') }}</p>
        <p v-else-if="!engineReady" class="validation">{{ t('请在顶部「模型设置」选择并启用可用的模型，等它就绪后再检查配置。','Choose and enable an available model in Model settings, then check again.') }}</p>
        <p v-else-if="stale" class="validation">{{ t('配置已修改，请重新检查。','Settings changed. Please check again.') }}</p>
        <p v-else-if="planPending" class="muted">{{ t('正在检查配置…','Checking settings…') }}</p>
        <p v-else-if="plan?.status === 'invalid'" class="validation">{{ t('请修正上方问题，再重新检查。','Resolve the issues above and check again.') }}</p>
        <p v-else-if="needsDecision" class="muted">{{ t('请选择如何处理已有成图。','Choose how to handle existing outputs.') }}</p>
        <p v-else-if="consentWarnings.length && !canSubmit" class="muted">{{ t('请逐项确认检查结果中的警告。','Please confirm all warnings.') }}</p>
        <p v-else-if="productMode" class="muted">{{ t('通过检查后自动开始，已有成图将先询问。','Starts after checks pass. You will be asked about existing outputs.') }}</p>
        <p v-else class="muted">{{ t('成品将保存到输出目录。','Images will be saved to the output folder.') }}</p>
      </div>
      <div class="actions">
        <button v-if="plan?.job_id && draft.source === 'single'" :disabled="locked" @click="nextImage">{{ t('处理下一张','Next image') }}</button>
        <RouterLink v-if="plan?.job_id" :to="'/jobs/' + id(plan.job_id)" class="button primary">{{ t('查看已提交任务','View job') }}</RouterLink>
        <template v-else-if="plan?.status === 'ready' && !expired">
          <button class="quiet" :disabled="locked" @click="createPlan(false)">{{ t('重新检查','Check again') }}</button>
          <button v-if="draft.tuneBrightness" class="quiet" :disabled="locked || !canSubmit" @click="openBrightnessPreview">{{ t('调节亮度','Adjust brightness') }}</button>
          <button v-if="needsDecision" class="primary" :disabled="locked || issuesLoaded !== plan.plan_id" @click="existingDialog?.show()">{{ t('确认已有成图','Review existing outputs') }}</button>
          <button v-else class="primary" :disabled="locked || !canSubmit" @click="submitJob">{{ command.busy.value ? t('正在提交…','Submitting…') : t('开始处理','Start processing') + ' · ' + ((plan.summary?.will_process ?? 0) + replacing) }}</button>
        </template>
        <button v-else class="primary" :disabled="locked || !sourceReady || !!missing.length || !engineReady" @click="createPlan(productMode || draft.source === 'single')">
          {{ command.busy.value || planPending ? t('正在检查…','Checking…') : productMode ? t('检查并开始批量处理','Review and start batch') : draft.source === 'single' ? t('检查并处理','Check and process') : t('检查配置','Check settings') }}
        </button>
      </div>
    </div>
    <div v-if="previewOpen" class="preview-overlay" role="dialog" aria-modal="true" :aria-label="t('确认产品亮度', 'Confirm product brightness')">
      <section class="preview-dialog">
        <h2>{{ t('确认产品亮度', 'Confirm product brightness') }}</h2>
        <p class="muted">{{ t('使用第一张可处理的产品图预览。确认后，剩余图片按同一亮度产出到桌面或目标文件夹。', 'Preview uses the first processable product. After confirming, all images use this brightness.') }}</p>
        <div class="preview-stage">
          <img v-if="previewUrl" :src="previewUrl" alt="" @load="previewLoaded" @error="previewFailedToLoad" />
          <span v-if="previewLoading" class="preview-status">{{ t('正在生成预览…', 'Rendering preview…') }}</span>
          <span v-if="previewFailed" class="preview-status error">{{ previewFailed }}</span>
        </div>
        <label class="preview-slider"><strong>{{ t('产品亮度', 'Product brightness') }}</strong> <span>{{ previewBrightness }}%</span>
          <input type="range" min="50" max="200" step="5" v-model.number="previewBrightness" @input="schedulePreview" :aria-label="t('产品亮度', 'Product brightness')" />
        </label>
        <div class="preview-actions">
          <button class="quiet" @click="closeBrightnessPreview">{{ t('取消', 'Cancel') }}</button>
          <button class="primary" :disabled="previewLoading || !!previewFailed" @click="confirmBrightness">{{ t('确认亮度并开始处理', 'Confirm and start') }}</button>
        </div>
      </section>
    </div>
  </div>
</template>

<style scoped>
.tune-toggle { display: inline-flex; gap: 6px; align-items: center; font-size: 13px; margin: 0; }
.engine-row { align-items: center; margin-top: 4px; }
.engine-current { font-size: 13px; font-weight: 600; }
.engine-note { margin: 4px 0 8px; }
.preview-overlay { position: fixed; inset: 0; z-index: 60; display: grid; place-items: center; background: #0f1b2d73; padding: 20px; }
.preview-dialog { width: min(860px, 94vw); max-height: 92vh; overflow: auto; background: #fff; border-radius: 14px; padding: 22px; box-shadow: 0 20px 60px #0d1a2e3d; }
.preview-dialog h2 { margin: 0 0 8px; font-size: 19px; }
.preview-stage { position: relative; display: grid; place-items: center; margin: 14px 0; min-height: 220px; background: #f3f6fb; border-radius: 10px; }
.preview-stage img { max-width: 100%; max-height: 52vh; object-fit: contain; }
.preview-status { position: absolute; background: #ffffffe8; padding: 6px 12px; border-radius: 999px; font-size: 13px; color: #4a6087; }
.preview-status.error { color: #b42318; }
.preview-slider { display: grid; gap: 6px; font-size: 14px; }
.preview-slider strong { font-weight: 600; }
.preview-slider input { width: 100%; accent-color: var(--blue); }
.preview-actions { display: flex; justify-content: flex-end; gap: 10px; margin-top: 16px; }
.batch-options { display: flex; flex-wrap: wrap; gap: 10px 16px; align-items: center; margin: 10px 0; padding: 12px; background: #f5f8fe; border-radius: 9px; }
.batch-options label { font-size: 13px; margin: 0; }
.start-id { display: flex; gap: 8px; align-items: center; }
.start-id input[type=number] { min-height: 32px; padding: 4px 8px; width: 94px; }
.path-help + .path-help { margin-top: 5px; }
</style>
