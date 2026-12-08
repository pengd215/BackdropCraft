<script setup lang="ts">
import { computed, ref } from 'vue'
import { id, query, queue } from '../api'
import { usePager, usePoll } from '../composables'
import { label } from '../format'
import type { Job } from '../types'
import JobList from '../components/JobList.vue'
import Pager from '../components/Pager.vue'
const type = ref('')
const status = ref('')
const createdFrom = ref('')
const createdBefore = ref('')
const statuses = ['queued', 'preparing_model', 'running', 'completed', 'partial_failed', 'failed', 'interrupted', 'cancelled', 'cancelling']
const utc = (value: string) => value && !Number.isNaN(new Date(value).getTime()) ? new Date(value).toISOString() : undefined
const url = computed(() => query('/jobs', { type: type.value, status: status.value, created_from: utc(createdFrom.value), created_before: utc(createdBefore.value) }))
const jobs = usePager<Job>(url, job => job.job_id)
const queued = usePager<Job>(ref('/jobs?status=queued'), job => job.job_id)
const orderedQueue = computed(() => [...queued.items.value].sort((a, b) => (a.current_run?.queue_sequence ?? 0) - (b.current_run?.queue_sequence ?? 0)))
const queueExpanded = ref(false)
usePoll(async () => { await Promise.all([jobs.refresh(), ...(queueExpanded.value ? [queued.refresh()] : [])]) })
</script>
<template>
  <div class="page-intro"><p>任务由本机队列顺序处理。刷新页面不会重新提交。</p><RouterLink to="/workbench" class="button">新建处理</RouterLink></div>
  <div v-if="queue?.active_job_id" class="active-strip"><strong>本机正在处理任务</strong><RouterLink :to="`/jobs/${id(queue.active_job_id)}`">查看当前进度</RouterLink></div>
  <details class="panel queue-panel" @toggle="queueExpanded = ($event.target as HTMLDetailsElement).open"><summary>等待队列（{{ queue?.queued_count ?? '—' }}） · 按提交顺序</summary><p class="muted">历史列表按创建时间倒序；此处按服务端队列序号排列。加载全部分页后才能看到完整队列。</p><ol class="queue-list"><li v-for="job in orderedQueue" :key="job.job_id"><span>队列序号 {{ job.current_run?.queue_sequence }} / 等待位置 {{ job.current_run?.queue_position ?? '待更新' }}</span><RouterLink :to="`/jobs/${id(job.job_id)}`" class="path">{{ job.job_id }}</RouterLink></li></ol><Pager :count="queued.count.value" :total="queued.total.value" :next="queued.next.value" :loading="queued.loading.value" :error="queued.error.value" @more="queued.more" @refresh="queued.refresh" /></details>
  <section class="panel">
    <div class="section-heading"><h2>全部任务</h2><span class="muted">按创建时间倒序</span></div>
    <div class="filters"><div class="field"><label for="job-type">处理类型</label><select id="job-type" v-model="type"><option value="">全部类型</option><option value="single">单图处理</option><option value="folder">文件夹批量</option></select></div><div class="field"><label for="job-status">任务状态</label><select id="job-status" v-model="status"><option value="">全部状态</option><option v-for="value in statuses" :key="value" :value="value">{{ label(value) }}</option></select></div><div class="field"><label for="created-from">创建时间起（含）</label><input id="created-from" v-model="createdFrom" type="datetime-local" /></div><div class="field"><label for="created-before">创建时间止（不含）</label><input id="created-before" v-model="createdBefore" type="datetime-local" /></div></div>
    <JobList :jobs="jobs.items.value" /><div v-if="jobs.total.value === 0" class="empty-state"><h3>没有符合条件的任务</h3><p>调整筛选范围，或到工作台添加本地图片。</p></div>
    <Pager :count="jobs.count.value" :total="jobs.total.value" :next="jobs.next.value" :loading="jobs.loading.value" :error="jobs.error.value" @more="jobs.more" @refresh="jobs.refresh" />
  </section>
</template>
