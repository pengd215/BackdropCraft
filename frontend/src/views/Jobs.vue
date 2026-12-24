<script setup lang="ts">
import { tr } from '../i18n'
import { computed, ref } from 'vue'
import { id, query, queue } from '../api'
import { usePager, usePoll } from '../composables'
import { jobDateRange } from '../dateRange'
import { label } from '../format'
import type { Job } from '../types'
import JobList from '../components/JobList.vue'
import Pager from '../components/Pager.vue'
const type = ref('')
const status = ref('')
const createdFrom = ref('')
const createdThrough = ref('')
const statuses = ['queued', 'preparing_model', 'running', 'completed', 'partial_failed', 'failed', 'interrupted', 'cancelled', 'cancelling']
const range = computed(() => jobDateRange(createdFrom.value, createdThrough.value))
const url = computed(() => range.value ? query('/jobs', { type: type.value, status: status.value, ...range.value }) : '')
function clearDates() {
  createdFrom.value = ''
  createdThrough.value = ''
}
const jobs = usePager<Job>(url, job => job.job_id)
const queued = usePager<Job>(ref('/jobs?status=queued'), job => job.job_id)
const orderedQueue = computed(() => [...queued.items.value].sort((a, b) => (a.current_run?.queue_position ?? Number.MAX_SAFE_INTEGER) - (b.current_run?.queue_position ?? Number.MAX_SAFE_INTEGER)))
const queueExpanded = ref(false)
usePoll(async () => { await Promise.all([jobs.refresh(), ...(queueExpanded.value ? [queued.refresh()] : [])]) })
</script>
<template>
  <div class="page-intro"><p>{{ tr('任务由本机队列顺序处理。刷新页面不会重新提交。') }}</p><RouterLink to="/workbench" class="button">{{ tr('新建处理') }}</RouterLink></div>
  <div v-if="queue?.active_job_id" class="active-strip"><strong>{{ tr('本机正在处理任务') }}</strong><RouterLink :to="`/jobs/${id(queue.active_job_id)}`">{{ tr('查看当前进度') }}</RouterLink></div>
  <details class="panel queue-panel" @toggle="queueExpanded = ($event.target as HTMLDetailsElement).open"><summary>{{ tr('等待队列（') }}{{ queue?.queued_count ?? '—' }}{{ tr('） · 按调度顺序') }}</summary><p class="muted">{{ tr('历史列表按创建时间倒序，等待队列按实际处理顺序排列。加载全部分页后可看到完整队列。') }}</p><ol class="queue-list"><li v-for="job in orderedQueue" :key="job.job_id"><span>{{ tr('队列序号') }} {{ job.current_run?.queue_sequence }} {{ tr('/ 等待位置') }} {{ job.current_run?.queue_position ?? tr('待更新') }}</span><RouterLink :to="`/jobs/${id(job.job_id)}`" class="path">{{ job.job_id }}</RouterLink></li></ol><Pager :count="queued.count.value" :total="queued.total.value" :next="queued.next.value" :loading="queued.loading.value" :error="queued.error.value" @more="queued.more" @refresh="queued.refresh" /></details>
  <section class="panel">
    <div class="section-heading"><h2>{{ tr('全部任务') }}</h2><span class="muted">{{ tr('按创建时间倒序') }}</span></div>
    <div class="filters"><div class="field"><label for="job-type">{{ tr('处理类型') }}</label><select id="job-type" v-model="type"><option value="">{{ tr('全部类型') }}</option><option value="single">{{ tr('单图处理') }}</option><option value="folder">{{ tr('文件夹批量') }}</option></select></div><div class="field"><label for="job-status">{{ tr('任务状态') }}</label><select id="job-status" v-model="status"><option value="">{{ tr('全部状态') }}</option><option v-for="value in statuses" :key="value" :value="value">{{ label(value) }}</option></select></div>
      <div class="field date-filter"><label for="created-from">{{ tr('创建日期起') }}</label>
        <input id="created-from" v-model="createdFrom" type="date" :max="createdThrough || undefined" :aria-invalid="!range" />
      </div>
      <div class="field date-filter"><label for="created-before">{{ tr('创建日期止（含当天）') }}</label>
        <input id="created-before" v-model="createdThrough" type="date" :min="createdFrom || undefined" :aria-invalid="!range" />
      </div>
      <button class="quiet" :disabled="!createdFrom && !createdThrough" @click="clearDates">{{ tr('清空日期') }}</button>
    </div>
    <p v-if="!range" class="validation" role="alert">{{ tr('开始日期不能晚于结束日期。') }}</p>
    <template v-else>
    <JobList :jobs="jobs.items.value" /><div v-if="jobs.total.value === 0" class="empty-state"><h3>{{ tr('没有符合条件的任务') }}</h3><p>{{ tr('调整筛选范围，或到工作台添加本地图片。') }}</p></div>
    <Pager :count="jobs.count.value" :total="jobs.total.value" :next="jobs.next.value" :loading="jobs.loading.value" :error="jobs.error.value" @more="jobs.more" @refresh="jobs.refresh" />
    </template>
  </section>
</template>
