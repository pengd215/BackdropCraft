<script setup lang="ts">
import { onBeforeUnmount, ref, shallowRef } from 'vue'
import { onBeforeRouteLeave, onBeforeRouteUpdate, useRouter } from 'vue-router'
import { asError, id, request, unresolvedWrites, useCommand } from '../api'
import { allPages } from '../composables'
import type { ApiErrorBody, Issue, Job, JobItem, Plan, Scan } from '../types'
import { errorText, t } from '../i18n'
import ErrorNotice from './ErrorNotice.vue'

const props = defineProps<{ job: Job; item: JobItem }>()
const router = useRouter()
const command = useCommand()
const dialog = ref<HTMLDialogElement>()
const failure = shallowRef<ApiErrorBody | null>(null)
const running = ref(false)
const title = () => t('修复后重新扫描此图','Rescan this image after repair')
let disposed = false
onBeforeUnmount(() => { disposed = true })
const canLeave = () => !command.locked.value && !running.value
onBeforeRouteLeave(canLeave)
onBeforeRouteUpdate(canLeave)

async function waitFor<T extends Scan | Plan>(url: string, pending: string[]) {
  while (!disposed) {
    const value = await request<T>(url)
    if (!pending.includes(value.status)) return value
    await new Promise(resolve => window.setTimeout(resolve, 400))
  }
}
async function repair() {
  if (running.value || command.locked.value || unresolvedWrites.size) return
  running.value = true
  failure.value = null
  try {
    const template = await request<{ scan: object; plan: object; output_relative_path: string }>(
      '/jobs/' + id(props.job.job_id) + '/items/' + id(props.item.item_id) + '/repair')
    if (disposed) return
    await command.execute<Scan>('/scans', template.scan, async first => {
      const scan = await waitFor<Scan>('/scans/' + id(first.scan_id), ['queued', 'scanning'])
      if (!scan || disposed) return
      if (scan.error) { failure.value = scan.error; return }
      const files = await allPages<{relative_path: string; output_relative_path: string}>('/scans/' + id(scan.scan_id) + '/items')
      if (!files.some(f => f.relative_path === props.item.relative_path && f.output_relative_path === template.output_relative_path)) {
        failure.value = { code: 'PRODUCT_MAPPING_CHANGED', message: title() }
        return
      }
      if (disposed) return
      await command.execute<Plan>('/plans', { ...template.plan, source: { kind: 'folder', scan_id: scan.scan_id } }, async accepted => {
        const plan = await waitFor<Plan>('/plans/' + id(accepted.plan_id), ['queued', 'preparing'])
        if (!plan || disposed) return
        if (plan.error) { failure.value = plan.error; return }
        const issues = await allPages<Issue>('/plans/' + id(plan.plan_id) + '/issues')
        const problem = issues.find(i => i.severity === 'blocking' || i.severity === 'warning' && i.code !== 'OPAQUE_OVERLAY')
        if (problem) { failure.value = {code: problem.code, message: problem.message}; return }
        if (plan.status !== 'ready' || plan.summary?.total_items !== 1 || plan.summary.will_skip || disposed) {
          failure.value = { code: 'OUTPUT_CONFLICT', message: title() }
          return
        }
        const warnings = issues.filter(i => i.severity === 'warning')
        if (warnings.length && !window.confirm(warnings.map(errorText).join('\n'))) return
        await command.execute<Job>('/jobs', { plan_id: plan.plan_id, expected_plan_revision: plan.revision, acknowledge_warning_ids: warnings.map(i => i.issue_id) }, async job => {
          dialog.value?.close()
          running.value = false
          await router.push('/jobs/' + id(job.job_id))
        })
      })
    })
  } catch (error) { failure.value = asError(error) }
  finally { running.value = false }
}
async function retry() {
  running.value = true
  try { await command.retry() } finally { running.value = false }
}
</script>
<template>
  <button class="repair" @click="dialog?.showModal()">{{ title() }}</button>
  <dialog ref="dialog" aria-labelledby="repair-title" @keydown.esc.stop @cancel="(running || command.locked.value) && $event.preventDefault()">
    <h2 id="repair-title">{{ title() }}</h2>
    <p class="path">{{ item.relative_path }}</p>
    <p>{{ t('请先在原位置修复图片。程序将复查目录，仅用当前模型和原素材处理这一张，保留旧任务记录。若已有成图，请回工作台确认覆盖。','Repair the file in place. The folder will be checked, then only this photo will run with the current model and previous materials. History stays intact. Review existing outputs in the workbench.') }}</p>
    <ErrorNotice :error="failure || command.error.value" :retry="command.retryable.value" @retry="retry" />
    <div class="actions">
      <button :disabled="running || command.locked.value" @click="dialog?.close()">{{ t('关闭','Close') }}</button>
      <button class="primary" :disabled="running || command.locked.value || !!unresolvedWrites.size" @click="repair">{{ running ? t('检查中…','Checking…') : t('重扫并处理','Rescan and process') }}</button>
    </div>
  </dialog>
</template>
<style scoped>
.repair { margin: 8px 0; color: var(--blue); }
dialog { margin:auto; border:none; border-radius:16px; padding:22px; max-width:min(92vw,460px); color:var(--ink); }
dialog::backdrop { background:#15264a70; }
p { margin:12px 0; }
</style>
