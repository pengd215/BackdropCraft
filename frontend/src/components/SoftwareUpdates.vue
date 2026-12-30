<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import { connection, request, unresolvedWrites, useCommand } from '../api'
import { language, t } from '../i18n'
import { recommended, releaseNotes, releasePage, type Release, type UpdatePreferences, type UpdateState } from '../updates'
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

let revision = 0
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
    panel.value?.close()
    state.value = undefined
  }
}, { immediate: true })

function open() {
  panel.value?.showModal()
  if (!checking.value && !command.locked.value) void load('manual')
}
function close() {
  if (!command.busy.value) panel.value?.close()
}
function save(patch: Partial<UpdatePreferences>) {
  if (locked.value || !state.value) return
  void command.execute<UpdatePreferences>('/updates/preferences', { ...state.value.preferences, ...patch }, saved => {
    if (state.value) state.value.preferences = saved
  })
}
</script>

<template>
  <div class="split update-row">
    <div>
      <strong>{{ t('软件更新', 'Software updates') }}</strong>
      <div v-if="state" class="muted">v{{ state.current }}<span v-if="available"> · {{ t('有新版本', 'Update available') }}</span></div>
    </div>
    <button type="button" aria-haspopup="dialog" @click="open">{{ t('检查更新', 'Check for updates') }}</button>
  </div>
  <dialog ref="panel" aria-labelledby="update-title" @cancel.prevent="close">
    <div class="split">
      <h2 id="update-title">{{ t('软件更新', 'Software updates') }}</h2>
      <button class="quiet dismiss" type="button" :aria-label="t('关闭更新', 'Close updates')" :disabled="command.busy.value" @click="close">×</button>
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
      <select id="version-choice" v-model="selected" :disabled="command.locked.value">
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
          <p class="muted">{{ t('浏览器将下载安装包。请等任务结束，先退出 BackdropCraft（托盘图标右键 → 退出），再双击安装包；程序仍在运行会导致安装被暂停。', 'Your browser will download the installer. Finish any jobs, exit BackdropCraft first (tray icon → Quit), then run the installer; setup pauses while the app is still running.') }}</p>
          <div class="links">
            <a class="button primary" :href="download" target="_blank" rel="noopener noreferrer">{{ t('下载安装包', 'Download installer') }} · {{ (choice.installer.size / 1048576).toFixed(1) }} MB</a>
            <a :href="download + '.sha256'" target="_blank" rel="noopener noreferrer">SHA256</a>
          </div>
        </template>
        <p v-else class="muted">{{ t('未确认 Windows 安装包和校验文件，请查看发布详情。', 'Windows installer and checksum not confirmed. See release details.') }}</p>
      </template>
      <div class="split">
        <a :href="releasePage + '/tag/' + encodeURIComponent(choice.tag)" target="_blank" rel="noopener noreferrer">{{ t('发布详情 ↗', 'Release details ↗') }}</a>
        <button v-if="choice.installer && (choice.tag === suggestion?.tag || skipped)" type="button" class="text-button" :disabled="locked" @click="save({ skipped: skipped ? null : choice.tag })">
          {{ skipped ? t('恢复提醒', 'Restore reminder') : t('跳过此版本', 'Skip this version') }}
        </button>
      </div>
    </div>
    <p class="muted update-hint">{{ t('检查更新需要访问 GitHub；无法打开时请先开启系统代理后重试。', 'Update checks need GitHub. If it cannot be reached, enable your system proxy and try again.') }}</p>
    <div v-if="state" class="auto">
      <label><input type="checkbox" :checked="state.preferences.automatic" :disabled="locked" @click.prevent="save({ automatic: !state.preferences.automatic })" />
        {{ t('启动时自动检查更新（每天最多一次）', 'Check on startup (once a day at most)') }}</label>
      <div class="muted">{{ t('只查询 GitHub 公开版本，不上传图片或任务信息。', 'Checks public GitHub releases. No photos or job data are sent.') }}</div>
    </div>
    <ErrorNotice v-if="command.error.value" :error="command.error.value" :busy="command.busy.value" :retry="command.retryable.value" @retry="command.retry" />
    <div class="split footer">
      <a :href="releasePage" target="_blank" rel="noopener noreferrer">{{ t('全部版本 ↗', 'All releases ↗') }}</a>
      <button type="button" :disabled="checking || command.locked.value" @click="load('manual')">{{ t('重新检查', 'Check again') }}</button>
      <button type="button" class="primary" :disabled="command.busy.value" @click="close">{{ available ? t('稍后再说', 'Later') : t('完成', 'Done') }}</button>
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
</style>
