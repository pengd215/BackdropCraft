<script setup lang="ts">
import type { Job } from '../types'
import { id } from '../api'
import { dateTime } from '../format'
import StatusBadge from './StatusBadge.vue'
defineProps<{ jobs: Job[] }>()
</script>
<template>
  <div class="job-list">
    <div class="job-list-heading" aria-hidden="true"><span>任务 / 创建时间</span><span>状态</span><span>完成 / 总量</span><span>详情</span></div>
    <article v-for="job in jobs" :key="job.job_id" class="job-row"><div class="min-zero"><RouterLink class="job-title path" :to="`/jobs/${id(job.job_id)}`">{{ job.type === 'single' ? '单图处理' : '文件夹批量' }} <small>{{ job.job_id }}</small></RouterLink><small class="muted">{{ dateTime(job.created_at) }}</small></div><div><StatusBadge :status="job.status" /><small v-if="job.status === 'queued' && job.current_run">等待位置 {{ job.current_run.queue_position ?? '待更新' }}</small></div><div><strong>{{ job.progress.settled }} / {{ job.progress.total }}</strong><small>成功 {{ job.counts.succeeded }} · 失败 {{ job.counts.failed }}</small></div><RouterLink :to="`/jobs/${id(job.job_id)}`" class="button quiet">查看进度<span class="sr-only"> {{ job.job_id }}</span></RouterLink></article>
  </div>
</template>
