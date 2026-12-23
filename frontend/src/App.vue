<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import { useRoute } from 'vue-router'
import { capabilities, connection, initializeSession, queue, refreshSystem, runtimeReady, unresolvedWrites, useCommand } from './api'
import { usePoll } from './composables'
import { pendingJobActions } from './jobActions'
import { dateTime } from './format'
import type { Queue } from './types'
import ErrorNotice from './components/ErrorNotice.vue'
const route = useRoute()
// Do not destroy frozen pending commands if the session expires mid-request.
const entered = ref(false)
watch(() => connection.authorized, value => { if (value) entered.value = true }, { immediate: true })
const system = usePoll(refreshSystem, () => connection.authorized)
const recovery = useCommand()
const recoveryNotice = ref('')
watch(recovery.error, failure => {
  if (failure && ['REVISION_CONFLICT', 'RECOVERY_STATE_CHANGED'].includes(failure.code)) {
    recoveryNotice.value = '等待队列已变化，未继续执行。请等待状态刷新后重新核对任务数量，再明确确认；不会自动重发。'
    void system.refresh()
  }
})
const metadata = computed(() => capabilities.value?.runtime.model_metadata || capabilities.value?.model_metadata)
async function confirmRecovery() {
  const current = queue.value
  if (!current?.recovery_generation || recovery.locked.value || unresolvedWrites.size > 0) return
  if (!window.confirm(`继续 ${current.queued_count} 个尚未开始的排队任务，按原顺序执行？这只放行等待队列，不恢复已中断任务；恢复未完成项需进入对应任务单独确认。`)) return
  recoveryNotice.value = ''
  await recovery.execute<Queue>('/queue/confirm-recovery', { expected_revision: current.revision, recovery_generation: current.recovery_generation }, result => { queue.value = result })
}
</script>
<template>
  <a class="skip-link" href="#main">跳转到主要内容</a>
  <div class="app-shell">
    <aside class="sidebar">
      <RouterLink to="/workbench" class="brand" aria-label="幕匠工作台"><svg width="28" height="28" viewBox="0 0 28 28" fill="none" aria-hidden="true"><rect x="3" y="3" width="22" height="22" rx="5" stroke="currentColor" stroke-width="1.5"/><path d="M8 20V8h12M8 17l5-5 7 8" stroke="currentColor" stroke-width="1.5"/><path d="M18 6v6m-3-3h6" stroke="currentColor" stroke-width="1.5"/></svg><span>幕匠<small>BackdropCraft</small></span></RouterLink>
      <nav aria-label="主要导航"><RouterLink to="/dashboard">仪表盘</RouterLink><RouterLink to="/workbench">工作台</RouterLink><RouterLink to="/jobs" :class="{ 'router-link-active': route.path.startsWith('/jobs') }">任务进度</RouterLink></nav>
      <div class="sidebar-footer"><span>本地处理</span><details><summary>Apache-2.0 许可</summary><p>本项目自有代码与文档采用 Apache-2.0 许可（可商用）。使用与分发前请阅读随附 LICENSE；模型权重、第三方代码与素材适用各自许可。</p></details></div>
    </aside>
    <div class="workspace">
      <header class="topbar"><h1>{{ route.meta.title || '工作台' }}</h1><span :class="['connection', { warning: !runtimeReady || connection.offline }]">{{ connection.initializing ? '正在连接本机服务' : !connection.authorized ? '需要本机启动凭据' : connection.offline ? '连接中断 · 状态未更新' : '本机服务已连接' }}</span></header>
      <main id="main" tabindex="-1">
        <section v-if="connection.initializing" class="empty-state" aria-live="polite"><h2>正在建立本机会话</h2><p>正在检查启动凭据，不会重复提交任务。</p></section>
        <section v-else-if="!connection.authorized" class="panel session-gate"><h2>请从本机启动器重新进入</h2><p>本机会话尚未建立或已失效。请回到 BackdropCraft 启动器打开新的页面链接；这里不使用登录账号。</p><p class="muted">刷新或关闭页面不会取消已保存的任务。会话恢复后可从任务进度查看。</p><ErrorNotice :error="connection.error" /><button @click="initializeSession(null)">重新检查已有会话</button></section>
        <div v-if="entered" v-show="connection.authorized" class="authenticated-content">
          <div v-if="connection.offline" class="notice warning" role="alert">连接中断，保留最近已知数据，不代表任务失败。最后响应：{{ dateTime(connection.lastSync) }}</div>
          <ErrorNotice v-if="!connection.offline" :error="system.error.value" />
          <div v-if="capabilities && !runtimeReady" class="notice warning"><strong>暂不能开始处理；仍可查看历史任务。</strong><p>{{ !capabilities.runtime.model_ready ? '实验模型未就绪。请通过本机启动器显式选择并确认实验模型，页面不会自动选择或下载。' : '推理 worker 未就绪，请检查本机启动器。' }}</p><small>{{ capabilities.runtime.blocking_reasons.join(' / ') }}</small></div>
          <details v-if="capabilities" class="runtime-note"><summary>{{ capabilities.runtime.model_id ? `模型：${capabilities.runtime.model_id}（实验用途）` : '运行条件与实验模型说明' }}</summary><p>当前模型仅供本地实验，ONNX 转换来源尚未完整核验，不保证商品抠图质量；模型许可与来源需单独核验。任务成功表示文件处理完成，不表示人工质量验收。</p><dl class="facts"><dt>流水线</dt><dd>{{ capabilities.runtime.pipeline_version }}</dd><dt>模型摘要</dt><dd class="path">{{ capabilities.runtime.model_digest || '未选择' }}</dd><template v-for="(value, key) in metadata" :key="key"><dt>{{ key }}</dt><dd class="path">{{ value }}</dd></template></dl></details>
          <div v-if="queue?.dispatch_state === 'recovery_required'" class="notice warning"><strong>重启后，等待确认队列</strong><p>{{ queue.queued_count }} 个未开始任务将按原顺序继续。可先到任务详情取消不想继续的本轮处理（需服务允许）；已中断任务不会自动恢复，需在对应详情单独确认“恢复未完成项”。</p><p v-if="queue.interrupted_job_ids.length">本次检测到中断：<RouterLink v-for="jobId in queue.interrupted_job_ids" :key="jobId" :to="`/jobs/${encodeURIComponent(jobId)}`" class="inline-link">{{ jobId }}</RouterLink></p><button :disabled="recovery.locked.value || unresolvedWrites.size > 0" @click="confirmRecovery">继续等待队列</button></div>
          <ErrorNotice :error="recovery.error.value" :retry="recovery.retryable.value" :busy="recovery.busy.value" @retry="recovery.retry" />
          <p v-if="recoveryNotice" class="notice" role="status">{{ recoveryNotice }}</p>
          <div v-if="unresolvedWrites.size" class="notice warning" role="status"><p>有写请求正在提交或结果待确认，其他写操作已锁定。若连接中断，请在原操作处点击“重试原请求”；参数和幂等键已保留，不要刷新或另建同一任务。</p><p v-for="pending in pendingJobActions" :key="pending.jobId"><RouterLink :to="`/jobs/${encodeURIComponent(pending.jobId)}`">返回原任务 {{ pending.jobId }}，核对{{ pending.confirmation.value?.title || '操作' }}结果</RouterLink></p></div>
          <RouterView v-slot="{ Component }"><KeepAlive include="Workbench"><component :is="Component" :key="route.path" /></KeepAlive></RouterView>
        </div>
      </main>
      <footer class="page-footer">成品保存在你指定的本机目录。浏览器“另存副本”不会改变保存位置。</footer>
    </div>
  </div>
</template>
