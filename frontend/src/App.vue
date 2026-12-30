<script setup lang="ts">
import { tr, t } from './i18n'
import SystemSettings from './components/SystemSettings.vue'
import { computed, ref, watch } from 'vue'
import { useRoute } from 'vue-router'
import { capabilities, connection, initializeSession, queue, refreshSystem, runtimeReady, unresolvedWrites, useCommand } from './api'
import { usePoll } from './composables'
import { pendingJobActions } from './jobActions'
import { dateTime } from './format'
import type { Queue } from './types'
import ModelPicker from './components/ModelPicker.vue'
import OnboardingGuide from './components/OnboardingGuide.vue'
import { hasSeenOnboarding, openOnboarding } from './onboarding'
import ErrorNotice from './components/ErrorNotice.vue'
const route = useRoute()
// Do not destroy frozen pending commands if the session expires mid-request.
const entered = ref(false)
watch(() => connection.authorized, value => { if (value) entered.value = true }, { immediate: true })
const system = usePoll(refreshSystem, () => connection.authorized)
const recovery = useCommand()
const recoveryNotice = ref(false)
watch(recovery.error, failure => {
  if (failure && ['REVISION_CONFLICT', 'RECOVERY_STATE_CHANGED'].includes(failure.code)) {
    recoveryNotice.value = true
    void system.refresh()
  }
})
const metadata = computed(() => capabilities.value?.runtime.model_metadata || capabilities.value?.model_metadata)
const guideEligible = computed(() => entered.value && connection.authorized && !!capabilities.value && !capabilities.value.model_setup?.prompt)
watch(guideEligible, ready => { if (ready && !hasSeenOnboarding()) openOnboarding() }, { immediate: true })
async function confirmRecovery() {
  const current = queue.value
  if (!current?.recovery_generation || recovery.locked.value || unresolvedWrites.size > 0) return
  if (!window.confirm(t('按当前优先级继续 ' + current.queued_count + ' 个待处理任务？已中断任务仍需单独确认。', 'Resume ' + current.queued_count + ' queued jobs in priority order? Interrupted jobs require separate confirmation.'))) return
  recoveryNotice.value = false
  await recovery.execute<Queue>('/queue/confirm-recovery', { expected_revision: current.revision, recovery_generation: current.recovery_generation }, result => { queue.value = result })
}
</script>
<template>
  <a class="skip-link" href="#main">{{ tr('跳转到主要内容') }}</a>
  <div class="app-shell">
    <aside class="sidebar">
      <RouterLink to="/workbench" class="brand" :aria-label="tr('BackdropCraft 工作台')"><img src="/assets/brand.svg" width="28" height="28" alt="" /><span>BackdropCraft</span></RouterLink>
      <nav :aria-label="tr('主要导航')"><RouterLink to="/dashboard"><svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linejoin="round" stroke-linecap="round" aria-hidden="true"><path d="M3 3h7v9H3zM14 3h7v5h-7zM3 16h7v5H3zM14 12h7v9h-7z"/></svg>{{ tr('仪表盘') }}</RouterLink><RouterLink to="/workbench"><svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linejoin="round" stroke-linecap="round" aria-hidden="true"><path d="M4 4h16v16H4zM4 15l5-5 5 5 3-3 3 3M15 8h1"/></svg>{{ tr('工作台') }}</RouterLink><RouterLink to="/jobs" :class="{ 'router-link-active': route.path.startsWith('/jobs') }"><svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linejoin="round" stroke-linecap="round" aria-hidden="true"><path d="M9 6h12M9 12h12M9 18h12M3 6h1M3 12h1M3 18h1"/></svg>{{ tr('任务进度') }}</RouterLink></nav>
      <div class="sidebar-footer">
        <button class="guide-link" type="button" @click="openOnboarding">
          <svg width="15" height="15" viewBox="0 0 24 24" aria-hidden="true" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round"><circle cx="12" cy="12" r="9"/><path d="M9.5 9a2.5 2.5 0 1 1 4 2c-.9.7-1.5 1.2-1.5 2.2"/><path d="M12 17h.01"/></svg>
          {{ tr('新手引导') }}
        </button>
        <a class="star-link" href="https://github.com/pengd215/BackdropCraft" target="_blank" rel="noopener noreferrer"
           :title="t('喜欢这个工具？欢迎给作者点个 Star', 'Enjoy BackdropCraft? Give it a star on GitHub')">
          <svg width="15" height="15" viewBox="0 0 24 24" aria-hidden="true" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linejoin="round"><path d="m12 3 2.8 5.7 6.3.9-4.6 4.5 1.1 6.3-5.6-3-5.6 3 1.1-6.3-4.6-4.5 6.3-.9Z"/></svg>
          GitHub Star
        </a>
        <span>{{ tr('本地处理') }}</span><details><summary>{{ tr('GPLv3 许可') }}</summary><p>{{ tr('本项目自有代码与文档采用 GNU GPL 第 3 版，允许商用，不提供担保。分发程序或其修改版时须遵守 GPL 并提供对应源代码。详见随附 LICENSE。第三方组件、模型和素材适用各自许可。') }}</p></details>
      </div>
    </aside>
    <div class="workspace">
      <header class="topbar"><h1>{{ tr(String(route.meta.title || '工作台')) }}</h1><ModelPicker v-if="entered && capabilities?.model_setup" v-show="connection.authorized" /><SystemSettings v-if="entered" v-show="connection.authorized" /><span :class="['connection', { warning: !runtimeReady || connection.offline }]">{{ connection.initializing ? tr('正在连接本机服务') : !connection.authorized ? tr('需要本机启动凭据') : connection.offline ? tr('连接中断 · 状态未更新') : tr('本机服务已连接') }}</span></header>
      <main id="main" tabindex="-1">
        <section v-if="connection.initializing" class="empty-state" aria-live="polite"><h2>{{ tr('正在建立本机会话') }}</h2><p>{{ tr('正在检查启动凭据，不会重复提交任务。') }}</p></section>
        <section v-else-if="!connection.authorized" class="panel session-gate"><h2>{{ tr('请从本机启动器重新进入') }}</h2><p>{{ tr('本机会话尚未建立或已失效。请双击 BackdropCraft 托盘图标或重新打开启动器；这里不使用登录账号。') }}</p><p class="muted">{{ tr('刷新或关闭页面不会取消已保存的任务。会话恢复后可从任务进度查看。') }}</p><ErrorNotice :error="connection.error" /><button @click="initializeSession(null)">{{ tr('重新检查已有会话') }}</button></section>
        <div v-if="entered" v-show="connection.authorized" class="authenticated-content">
          <div v-if="connection.offline" class="notice warning" role="alert">{{ tr('连接中断，保留最近已知数据，不代表任务失败。最后响应：') }}{{ dateTime(connection.lastSync) }}</div>
          <ErrorNotice v-if="!connection.offline" :error="system.error.value" />
          <div v-if="capabilities && !runtimeReady" class="notice warning" role="status">
            <template v-if="capabilities.runtime.model_id && capabilities.runtime.blocking_reasons.includes('WORKER_NOT_READY')">{{ tr('正在启动本地模型，可以先准备图片。') }}</template>
            <template v-else-if="capabilities.runtime.model_id">{{ tr('模型暂时无法运行。请在顶部「模型设置」中重新检测，或切换模型。') }}</template>
            <template v-else>{{ tr('当前仅可查看历史任务。在顶部「模型设置」中启用模型后即可处理图片。') }}</template>
          </div>
          <div v-if="queue?.dispatch_state === 'recovery_required'" class="notice warning"><strong>{{ tr('重启后，等待确认队列') }}</strong><p>{{ queue.queued_count }} {{ tr('个待处理任务将按当前优先级继续。可在任务详情中取消等待中的轮次。已中断任务需单独确认「恢复未完成项」。') }}</p><p v-if="queue.interrupted_job_ids.length">{{ tr('本次检测到中断：') }}<RouterLink v-for="jobId in queue.interrupted_job_ids" :key="jobId" :to="`/jobs/${encodeURIComponent(jobId)}`" class="inline-link">{{ jobId }}</RouterLink></p><button :disabled="recovery.locked.value || unresolvedWrites.size > 0" @click="confirmRecovery">{{ tr('继续等待队列') }}</button></div>
          <ErrorNotice :error="recovery.error.value" :retry="recovery.retryable.value" :busy="recovery.busy.value" @retry="recovery.retry" />
          <p v-if="recoveryNotice" class="notice" role="status">{{ t('等待队列已变化。请刷新后重新核对任务数量并确认。', 'Queue changed. Refresh, review the number of jobs and confirm again.') }}</p>
          <div v-if="unresolvedWrites.size" class="notice warning" role="status"><p>{{ tr('有写请求正在提交或结果待确认，其他写操作已锁定。若连接中断，请在原操作处点击“重试原请求”；参数和幂等键已保留，不要刷新或另建同一任务。') }}</p><p v-for="pending in pendingJobActions" :key="pending.jobId"><RouterLink :to="`/jobs/${encodeURIComponent(pending.jobId)}`">{{ tr('返回原任务') }} {{ pending.jobId }}{{ tr('，核对') }}{{ tr(pending.confirmation.value?.title || '操作') }}{{ tr('结果') }}</RouterLink></p></div>
          <RouterView v-slot="{ Component }"><KeepAlive include="Workbench"><component :is="Component" :key="route.path" /></KeepAlive></RouterView>
          <details v-if="capabilities" class="runtime-note"><summary>{{ capabilities.runtime.model_id ? tr('模型') + ' · ' + capabilities.runtime.model_id + tr('（实验用途）') : tr('运行条件与实验模型说明') }}</summary><p>{{ tr('当前模型仅供本地实验，ONNX 转换来源尚未完整核验，不保证商品抠图质量；模型许可与来源需单独核验。任务成功表示文件处理完成，不表示人工质量验收。') }}</p><dl class="facts"><dt>{{ tr('流水线') }}</dt><dd>{{ capabilities.runtime.pipeline_version }}</dd><dt>{{ tr('模型摘要') }}</dt><dd class="path">{{ capabilities.runtime.model_digest || tr('未选择') }}</dd><template v-for="(value, key) in metadata" :key="key"><dt>{{ key }}</dt><dd class="path">{{ value }}</dd></template></dl></details>
        </div>
      </main>
      <footer class="page-footer">{{ tr('成品保存在你指定的本机目录。浏览器“另存副本”不会改变保存位置。') }}</footer>
    </div>
  </div>
  <OnboardingGuide />
</template>

<style>
/* Accommodate longer English labels without shrinking the controls. */
html:lang(en) .sidebar nav a { padding-inline: 9px; }
html:lang(en) .sidebar nav svg { flex-shrink: 0; }
html:lang(en) .workspace .topbar { flex-wrap: wrap; }
html:lang(en) .workbench .path-field { grid-template-columns: 88px minmax(0,1fr); }
html:lang(en) .workbench .slide-choice button { font-size: 13px; }
html:lang(en) .workbench .source-choice button { padding-inline: 10px; }
html:lang(en) .preview-toolbar .segmented button { padding-inline: 6px; font-size: 13px; }
html:lang(en) .rule-field .rule-options .segmented button { padding-inline: 5px; font-size: 12px; }
html:lang(en) .workbench .material-fields .split { flex-wrap: wrap; }
html:lang(en) .workbench .material-mode { display: grid; }
html:lang(en) .facts dt, html:lang(en) .facts dd { overflow-wrap: anywhere; }
@media (max-width: 767px) {
  .workspace .topbar { align-items: center; gap: 6px 8px; }
  .topbar .connection { margin-left: auto; padding: 0; }
  html:lang(en) .workbench .path-field { grid-template-columns: minmax(0, 1fr); }
  html:lang(en) .workbench .source-choice button { font-size: 12px; padding-inline: 4px; }
}
@media (max-width: 480px) {
  .workspace .topbar h1 { flex: 1; }
  .workspace .topbar .connection { font-size: 11px; }
  .workspace .topbar .settings-button, .workspace .topbar .model-button { padding-inline: 8px; gap: 4px; }
  html:lang(en) .sidebar nav a { font-size: 13px; padding-inline: 4px; }
  html:lang(en) .workbench .presets { padding-inline: 5px; }
  html:lang(en) .preview-toolbar .segmented { flex-wrap: wrap; }
  html:lang(en) .workbench .source-choice svg { display: none; }
}
</style>
