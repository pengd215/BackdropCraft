<script setup lang="ts">
import { tr } from '../i18n'
import { computed, shallowRef } from 'vue'
import { id, query, queue, request } from '../api'
import { usePager, usePoll } from '../composables'
import { dateTime } from '../format'
import type { Daily, Job } from '../types'
import ErrorNotice from '../components/ErrorNotice.vue'
import JobList from '../components/JobList.vue'
import Pager from '../components/Pager.vue'
import ProgressSummary from '../components/ProgressSummary.vue'
const daily = shallowRef<Daily | null>(null)
const active = shallowRef<Job | null>(null)
const todayJobs = usePager<Job>(computed(() => daily.value ? query('/jobs', { created_from: daily.value.range_start_utc, created_before: daily.value.range_end_utc }) : ''), job => job.job_id)
const poll = usePoll(async () => {
  const stats = await request<Daily>('/stats/daily')
  daily.value = stats
  const activeId = queue.value?.active_job_id
  if (activeId) {
    const job = await request<Job>(`/jobs/${id(activeId)}`)
    if (queue.value?.active_job_id === activeId) active.value = job
  } else if (queue.value) active.value = null
  await todayJobs.refresh()
})
</script>
<template>
  <div class="page-intro"><p>{{ daily ? `${daily.date} · ${daily.timezone}` : tr('正在读取本机今日统计') }}</p><RouterLink to="/workbench" class="button primary">{{ tr('＋ 新建处理任务') }}</RouterLink></div>
  <ErrorNotice :error="poll.error.value" />
  <section class="panel statistics" :aria-label="tr('今日已结束图片统计')"><div><span>{{ tr('今日处理') }}</span><strong>{{ daily?.processed ?? '—' }}</strong><small>{{ tr('张图片') }}</small></div><div><span>{{ tr('成功') }}</span><strong>{{ daily?.succeeded ?? '—' }}</strong><small>{{ tr('张图片') }}</small></div><div><span>{{ tr('失败') }}</span><strong>{{ daily?.failed ?? '—' }}</strong><small>{{ tr('张图片') }}</small></div><div><span>{{ tr('等待处理') }}</span><strong>{{ queue?.queued_count ?? '—' }}</strong><small>{{ tr('个任务') }}</small></div></section>
  <p class="stat-note">{{ tr('今日处理量按图片的最后一次成功或失败计数，不含跳过和中断。') }}<span v-if="daily">{{ tr('更新于') }} {{ dateTime(daily.generated_at) }}</span></p>
  <section v-if="active || queue?.queued_count" class="panel current-task"><div class="section-heading"><h2>{{ tr('当前任务') }}</h2><RouterLink v-if="active" :to="`/jobs/${id(active.job_id)}`">{{ tr('查看进度') }}</RouterLink></div><template v-if="active"><p class="path">{{ active.type === 'single' ? tr('单图处理') : tr('文件夹批量') }} / {{ active.job_id }}</p><ProgressSummary :job="active" /></template><div v-else class="empty-inline"><p>{{ queue ? tr('当前没有处理任务') : tr('正在读取队列状态…') }}</p><p v-if="queue?.queued_count" class="muted">{{ queue.queued_count }} {{ tr('个任务仍在等待队列') }}{{ queue.dispatch_state === 'recovery_required' ? tr('，请先确认继续队列。') : '。' }}</p></div></section>
  <section class="panel"><div class="section-heading"><h2>{{ tr('今日创建的任务') }}</h2><RouterLink to="/jobs">{{ tr('全部任务') }}</RouterLink></div><p class="muted">{{ tr('点击任务即可查看图片对比和成品保存位置。') }}</p><JobList :jobs="todayJobs.items.value" /><div v-if="todayJobs.total.value === 0" class="empty-state"><h3>{{ tr('今天还没有创建任务') }}</h3><p>{{ tr('到工作台添加本地图片，完成后回来检查真实统计。') }}</p></div><Pager :count="todayJobs.count.value" :total="todayJobs.total.value" :next="todayJobs.next.value" :loading="todayJobs.loading.value" :error="todayJobs.error.value" @more="todayJobs.more" @refresh="todayJobs.refresh" /></section>
</template>
