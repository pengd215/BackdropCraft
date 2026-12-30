<script setup lang="ts">
import { computed, onBeforeUnmount, ref, watch } from 'vue'
import { asError, connection, queue, request, unresolvedWrites, useCommand } from '../api'
import { errorText, language, t } from '../i18n'
import { downloadActive, downloadPercent, recommended, releaseNotes, releasePage, sizeMb, type Release, type UpdateDownloadState, type UpdatePreferences, type UpdateState } from '../updates'
import ErrorNotice from './ErrorNotice.vue'

const emit = defineEmits<{ available: [value: boolean] }>()
const panel = ref<HTMLDialogElement>()
const state = ref<UpdateState>()
const selected = ref('')
const checking = ref(false)
const failed = ref(false)
const command = useCommand()
const locked = computed(() => checking.value || command.locked.value || unresolvedWrites.size > 0)
const suggestion = computed(() => state.value && recommended(state.value))
const available = computed(() => !!suggestion.value?.installer && !state.value?.offline && !failed.value)
watch(available, value => emit('available', value))
const choice = computed(() => state.value?.releases.find(r => r.tag === selected.value))
const skipped = computed(() => choice.value?.tag === state.value?.preferences.skipped)
const download = computed(() => choice.value?.installer
  ? releasePage + '/download/' + encodeURIComponent(choice.value.tag) + '/' + encodeURIComponent(choice.value.installer.name)
  : '')
const lastCheck = computed(() => state.value?.checked_at
  ? new Date(state.value.checked_at * 1000).toLocaleString(language.value, { dateStyle: 'medium', timeStyle: 'short' })
  : '')
const status = computed(() => {
  const data = state.value
  if (checking.value) return t('正在检查更新…', 'Checking for updates…')
  if (failed.value || data?.offline) return t('检查失败。若无法访问 GitHub，请先开启系统代理后重试；本地处理不受影响。', 'Check failed. If GitHub is unreachable, enable your system proxy and try again. Local processing is unaffected.')
  if (!data?.source) return t('尚未检查', 'Not checked yet')
  if (data.source === 'feed') return t('仅获取到最近的发布记录，无法确认版本类型和附件。', 'Recent releases only. Channels and downloads could not be verified.')
  if (available.value) return t('有新的稳定版', 'Stable update available')
  if (data.releases.length) return t('发现其他版本', 'Other versions available')
  return t('没有发现更高版本', 'No newer releases found')
})
function label(r: Release) {
  if (r.channel === 'unknown') return t('类型待确认', 'Unconfirmed')
  if (r.channel === 'preview') return t('体验版', 'Preview')
  return t('稳定版', 'Stable')
}

const installer = ref<UpdateDownloadState>()
const actionError = ref('')
const actionLoading = ref(false)
const installing = ref(false)
let pollTimer: number | undefined
let pollBusy = false
let revision = 0
let pollRevision = 0
const queueBusy = computed(() => !!queue.value?.active_job_id || !!queue.value?.queued_count)
const currentDownload = computed(() => installer.value && choice.value && installer.value.tag === choice.value.tag ? installer.value : undefined)
const anyDownloadActive = computed(() => downloadActive(installer.value))
const currentActive = computed(() => !!currentDownload.value && ['downloading', 'verifying', 'cancelling'].includes(currentDownload.value.phase))
const ready = computed(() => currentDownload.value?.phase === 'ready')
const canInstall = computed(() => ready.value && !installing.value && !actionLoading.value && !queueBusy.value && unresolvedWrites.size === 0 && connection.authorized)
const showStart = computed(() => !!choice.value?.installer && !currentActive.value && !ready.value && !installing.value && currentDownload.value?.phase !== 'installing')
const startLabel = computed(() => {
  if (actionLoading.value) return t('正在准备下载…', 'Starting download…')
  const retry = currentDownload.value?.phase === 'failed' || currentDownload.value?.phase === 'cancelled'
  const prefix = retry ? t('重试应用内下载', 'Retry in-app download') : t('应用内下载', 'Download in app')
  return prefix + (choice.value?.installer ? ' · ' + sizeMb(choice.value.installer.size) + ' MB' : '')
})

function applyDownload(next: UpdateDownloadState) {
  installer.value = next
  if (next.tag && downloadActive(next) && state.value?.releases.some(r => r.tag === next.tag)) {
    selected.value = next.tag
  }
  syncPolling()
}
function stopPolling() {
  pollRevision++
  if (pollTimer !== undefined) {
    window.clearInterval(pollTimer)
    pollTimer = undefined
  }
}
function syncPolling() {
  const active = connection.authorized && !!panel.value?.open && downloadActive(installer.value)
  if (active && pollTimer === undefined) {
    pollTimer = window.setInterval(() => { void pollDownload() }, 500)
  } else if (!active) stopPolling()
}
async function refreshDownload() {
  if (!connection.authorized) return
  const id = ++pollRevision
  try {
    const next = await request<UpdateDownloadState>('/updates/download')
    if (id === pollRevision) applyDownload(next)
  } catch {
    // Status polling errors are shown by the connection banner; keep the last known state.
  }
}
async function pollDownload() {
  if (pollBusy || !connection.authorized) return
  pollBusy = true
  const id = pollRevision
  try {
    const next = await request<UpdateDownloadState>('/updates/download')
    if (id === pollRevision) applyDownload(next)
  } catch {
    // Keep polling while the local connection state handles the interruption.
  } finally { pollBusy = false }
}
async function postJson<T>(path: string, data: unknown): Promise<T> {
  return request<T>(path, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json', 'Idempotency-Key': crypto.randomUUID(), 'X-CSRF-Token': connection.csrf },
    body: JSON.stringify(data),
  })
}

async function load(mode: 'local' | 'manual' | 'automatic') {
  const id = ++revision
  checking.value = true
  failed.value = false
  try {
    const path = mode === 'local' ? '/updates' : '/updates/check' + (mode === 'automatic' ? '?automatic=true' : '')
    const result = await request<UpdateState>(path)
    if (id !== revision) return
    state.value = result
    selected.value = recommended(result)?.tag ?? result.releases.find(r => r.channel === 'stable')?.tag ?? result.releases[0]?.tag ?? ''
    void refreshDownload()
    if (mode === 'local' && result.preferences.automatic) void load('automatic')
  } catch {
    if (id === revision) failed.value = true
  } finally {
    if (id === revision) checking.value = false
  }
}
watch(() => connection.authorized, authorized => {
  if (authorized) void load('local')
  else {
    revision++
    stopPolling()
    panel.value?.close()
    state.value = undefined
    installer.value = undefined
    actionError.value = ''
    installing.value = false
  }
}, { immediate: true })

function open() {
  panel.value?.showModal()
  actionError.value = ''
  if (!checking.value && !command.locked.value) void load('manual')
  else void refreshDownload()
  syncPolling()
}
function close() {
  if (!command.busy.value && !installing.value) panel.value?.close()
}
function closed() {
  stopPolling()
}
function save(patch: Partial<UpdatePreferences>) {
  if (locked.value || !state.value) return
  void command.execute<UpdatePreferences>('/updates/preferences', { ...state.value.preferences, ...patch }, saved => {
    if (state.value) state.value.preferences = saved
  })
}
async function startDownload() {
  if (!choice.value?.installer || actionLoading.value || !connection.authorized) return
  actionLoading.value = true
  actionError.value = ''
  try {
    const next = await postJson<UpdateDownloadState>('/updates/download', { tag: choice.value.tag })
    applyDownload(next)
  } catch (cause) {
    actionError.value = errorText(asError(cause))
  } finally { actionLoading.value = false }
}
async function cancelDownload() {
  if (actionLoading.value || !connection.authorized) return
  actionLoading.value = true
  actionError.value = ''
  try {
    const next = await postJson<UpdateDownloadState>('/updates/download/cancel', {})
    applyDownload(next)
  } catch (cause) {
    actionError.value = errorText(asError(cause))
  } finally { actionLoading.value = false }
}
async function installNow() {
  if (!choice.value || !canInstall.value) return
  installing.value = true
  actionError.value = ''
  try {
    const next = await postJson<UpdateDownloadState>('/updates/install', { tag: choice.value.tag })
    installer.value = next
    stopPolling()
  } catch (cause) {
    installing.value = false
    actionError.value = errorText(asError(cause))
    void refreshDownload()
  }
}
onBeforeUnmount(stopPolling)
</script>

<template>
  <div class="split update-row">
    <div>
      <strong>{{ t('软件更新', 'Software updates') }}</strong>
      <div v-if="state" class="muted">v{{ state.current }}<span v-if="available"> · {{ t('有新版本', 'Update available') }}</span></div>
    </div>
    <button type="button" aria-haspopup="dialog" @click="open">{{ t('检查更新', 'Check for updates') }}</button>
  </div>
  <dialog ref="panel" aria-labelledby="update-title" @cancel.prevent="close" @close="closed">
    <div class="split">
      <h2 id="update-title">{{ t('软件更新', 'Software updates') }}</h2>
      <button class="quiet dismiss" type="button" :aria-label="t('关闭更新', 'Close updates')" :disabled="command.busy.value || installing" @click="close">×</button>
    </div>
    <div v-if="state" class="muted">BackdropCraft · {{ t('当前版本', 'Installed') }} v{{ state.current }}</div>
    <section class="summary" aria-live="polite">
      <strong>{{ status }}</strong>
      <div v-if="!checking && state?.recent" class="muted">
        <span v-if="state.latest">{{ state.offline || failed ? t('上次记录的稳定版', 'Last known stable') : t('最新稳定版', 'Latest stable') }} {{ state.latest }}</span>
        <span v-else>{{ t('最近发布', 'Recent release') }} {{ state.recent }}</span>
      </div>
      <div v-if="lastCheck" class="muted">{{ t('上次成功检查', 'Last successful check') }} · {{ lastCheck }}</div>
    </section>
    <div v-if="state && choice && !checking" class="versions">
      <label for="version-choice">{{ t('选择版本', 'Choose a version') }}</label>
      <select id="version-choice" v-model="selected" :disabled="command.locked.value || anyDownloadActive || installing">
        <option v-for="r in state.releases" :key="r.tag" :value="r.tag">
          {{ r.tag }} · {{ label(r) }} {{ r.date }}
          {{ r.tag === state.preferences.skipped ? t('（已跳过）', '(Skipped)') : r.tag === suggestion?.tag && r.installer ? t('（推荐）', '(Recommended)') : '' }}
        </option>
      </select>
      <p v-if="choice.channel === 'preview'" class="caution">{{ t('体验版可能不稳定，请先用副本测试。', 'Previews can be unstable. Test with copies first.') }}</p>
      <h3>{{ t('更新说明', 'Release notes') }}</h3>
      <div :key="selected" class="notes" tabindex="0">{{ releaseNotes(choice.notes, language) || t('此版本暂无说明。', 'No notes for this version.') }}</div>
      <template v-if="!state.offline && !failed">
        <template v-if="choice.installer">
          <p class="muted">{{ t('推荐使用应用内下载：校验成功后点击「退出并安装」，程序会在任务空闲后自动退出并启动安装程序。也可使用浏览器下载。', 'Recommended: download in the app, then choose Exit and install. Once no jobs are running, the app exits and starts the installer. You can still download in your browser.') }}</p>
          <div v-if="currentDownload" class="download-box" role="status">
            <template v-if="currentDownload.phase === 'downloading' || currentDownload.phase === 'cancelling'">
              <div class="split">
                <strong>{{ currentDownload.phase === 'cancelling' ? t('正在取消下载…', 'Cancelling download…') : t('正在下载安装包', 'Downloading installer') }}</strong>
                <span>{{ downloadPercent(currentDownload) }}%</span>
              </div>
              <progress :value="currentDownload.received" :max="currentDownload.total || 1" :aria-label="t('安装包下载进度', 'Installer download progress')"></progress>
              <small>{{ sizeMb(currentDownload.received) }} MB / {{ sizeMb(currentDownload.total) }} MB · {{ t('关闭此窗口后下载会在后台继续。', 'The download continues in the background if you close this window.') }}</small>
              <div class="links">
                <button type="button" :disabled="actionLoading || currentDownload.phase === 'cancelling'" @click="cancelDownload">{{ t('取消下载', 'Cancel download') }}</button>
              </div>
            </template>
            <template v-else-if="currentDownload.phase === 'verifying'">
              <strong>{{ t('正在校验安装包 SHA256…', 'Verifying installer SHA256…') }}</strong>
              <progress :aria-label="t('正在校验安装包', 'Verifying installer')"></progress>
            </template>
            <template v-else-if="currentDownload.phase === 'ready'">
              <strong class="success-text">{{ t('安装包已下载并通过 SHA256 校验。', 'Installer downloaded and SHA256 verified.') }}</strong>
              <small>{{ currentDownload.name }} · {{ sizeMb(currentDownload.total) }} MB</small>
              <p v-if="queueBusy" class="warning">{{ t('还有任务正在处理或排队，请等任务完成后重试；不会强制中断任务。', 'Jobs are still processing or queued. Wait for them to finish; running work is never interrupted.') }}</p>
              <p v-else-if="unresolvedWrites.size" class="warning">{{ t('有写入操作尚未完成，请稍后再试。', 'A write operation is still finishing. Try again shortly.') }}</p>
              <p v-if="installing" class="muted">{{ t('正在退出并启动安装程序，请不要关闭窗口…', 'Exiting and starting the installer. Do not close the window…') }}</p>
              <div class="links">
                <button type="button" class="primary" :disabled="!canInstall" @click="installNow">{{ installing ? t('正在退出并安装…', 'Exiting and installing…') : t('退出并安装', 'Exit and install') }}</button>
              </div>
            </template>
            <template v-else-if="currentDownload.phase === 'failed'">
              <strong class="failure">{{ errorText({ code: currentDownload.code || 'UPDATE_DOWNLOAD_FAILED', message: currentDownload.message || '' }) }}</strong>
            </template>
            <template v-else-if="currentDownload.phase === 'cancelled'">
              <strong>{{ t('已取消下载。', 'Download cancelled.') }}</strong>
            </template>
            <template v-else-if="currentDownload.phase === 'installing'">
              <strong class="success-text">{{ t('正在退出并启动安装程序，请不要关闭窗口…', 'Exiting and starting the installer. Do not close the window…') }}</strong>
            </template>
          </div>
          <p v-if="actionError" class="failure" role="alert">{{ actionError }}</p>
          <div v-if="showStart" class="links">
            <button type="button" class="primary" :disabled="actionLoading || anyDownloadActive || installing || !connection.authorized" @click="startDownload">{{ startLabel }}</button>
          </div>
          <div class="links fallback">
            <a :href="download" target="_blank" rel="noopener noreferrer">{{ t('浏览器下载安装包', 'Download installer in browser') }}</a>
            <a :href="download + '.sha256'" target="_blank" rel="noopener noreferrer">SHA256</a>
            <small class="muted">{{ sizeMb(choice.installer.size) }} MB</small>
          </div>
          <p class="muted">{{ t('安装前请等任务结束；安装程序尚未签名，Windows 可能显示安全提示。历史、模型与设置会保留。', 'Finish running jobs before installing. The installer is unsigned and Windows may show a warning. History, models and settings are kept.') }}</p>
        </template>
        <p v-else class="muted">{{ t('未确认 Windows 安装包和校验文件，请查看发布详情。', 'Windows installer and checksum not confirmed. See release details.') }}</p>
      </template>
      <div class="split">
        <a :href="releasePage + '/tag/' + encodeURIComponent(choice.tag)" target="_blank" rel="noopener noreferrer">{{ t('发布详情 ↗', 'Release details ↗') }}</a>
        <button v-if="choice.installer && (choice.tag === suggestion?.tag || skipped)" type="button" class="text-button" :disabled="locked || installing" @click="save({ skipped: skipped ? null : choice.tag })">
          {{ skipped ? t('恢复提醒', 'Restore reminder') : t('跳过此版本', 'Skip this version') }}
        </button>
      </div>
    </div>
    <p class="muted update-hint">{{ t('检查更新和下载安装包需要访问 GitHub；无法打开时请先开启系统代理后重试。', 'Update checks and downloads need GitHub. If it cannot be reached, enable your system proxy and try again.') }}</p>
    <div v-if="state" class="auto">
      <label><input type="checkbox" :checked="state.preferences.automatic" :disabled="locked" @click.prevent="save({ automatic: !state.preferences.automatic })" />
        {{ t('启动时自动检查更新（每天最多一次）', 'Check on startup (once a day at most)') }}</label>
      <div class="muted">{{ t('只查询 GitHub 公开版本，不上传图片或任务信息。', 'Checks public GitHub releases. No photos or job data are sent.') }}</div>
    </div>
    <ErrorNotice v-if="command.error.value" :error="command.error.value" :busy="command.busy.value" :retry="command.retryable.value" @retry="command.retry" />
    <div class="split footer">
      <a :href="releasePage" target="_blank" rel="noopener noreferrer">{{ t('全部版本 ↗', 'All releases ↗') }}</a>
      <button type="button" :disabled="checking || command.locked.value || anyDownloadActive || installing" @click="load('manual')">{{ t('重新检查', 'Check again') }}</button>
      <button type="button" class="primary" :disabled="command.busy.value || installing" @click="close">{{ available ? t('稍后再说', 'Later') : t('完成', 'Done') }}</button>
    </div>
  </dialog>
</template>

<style scoped>
.update-row, .auto { border-top: 1px solid var(--line); padding-top: 16px; margin-top: 16px; }
dialog { width: min(94vw, 490px); max-height: 90dvh; padding: 24px; margin: auto; border: 0; border-radius: 16px; color: var(--ink); font-size: 13px; }
dialog::backdrop { background: #14204466; backdrop-filter: blur(3px); }
.dismiss { font-size: 22px; }
.summary { margin: 16px 0; background: #f1f5ff; padding: 12px 14px; border-radius: 10px; }
.summary strong { color: var(--blue); font-size: 15px; }
label { margin-bottom: 5px; font-weight: 600; }
.auto label, .links { display: flex; align-items: center; gap: 8px; flex-wrap: wrap; }
.auto input { margin: 0; accent-color: var(--blue); }
.notes { white-space: pre-wrap; overflow-wrap: anywhere; max-height: 20vh; overflow: auto; }
.caution { color: var(--warning); }
h3 { margin: 14px 0 5px; font-size: 14px; }
.versions p, .versions .split { margin: 10px 0; }
.footer { margin-top: 20px; flex-wrap: wrap; gap: 8px; }
.footer a { margin-right: auto; }
.download-box { margin: 10px 0; padding: 12px 14px; border: 1px solid #dbe6fb; border-radius: 10px; background: #f8fbff; display: grid; gap: 8px; }
.download-box progress { width: 100%; height: 8px; }
.download-box small { color: var(--muted); font-size: 12px; overflow-wrap: anywhere; }
.download-box .warning { color: var(--warning); margin: 0; }
.download-box .failure { color: var(--danger); margin: 0; }
.success-text { color: var(--blue); }
.fallback { margin-top: 4px; }
.fallback a { font-size: 12px; }
</style>
