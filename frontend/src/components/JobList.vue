<script setup lang="ts">
import { tr } from '../i18n'
import type { Job } from '../types'
import { id } from '../api'
import { dateTime } from '../format'
import MediaPreview from './MediaPreview.vue'
import StatusBadge from './StatusBadge.vue'
defineProps<{ jobs: Job[] }>()
</script>
<template>
  <div class="job-list">
    <div class="job-list-heading" aria-hidden="true"><span>{{ tr('任务 / 创建时间') }}</span><span>{{ tr('状态') }}</span><span>{{ tr('完成 / 总量') }}</span><span>{{ tr('详情') }}</span></div>
    <article v-for="job in jobs" :key="job.job_id" class="job-row"><div class="job-identity min-zero">
      <MediaPreview v-if="job.thumbnail_media_id" :media-id="job.thumbnail_media_id" :name="job.display_name || tr('任务成品')" compact />
      <div class="min-zero"><RouterLink class="job-title path" :to="`/jobs/${id(job.job_id)}`" :title="job.job_id">{{ job.display_name || job.job_id }}</RouterLink>
      <small class="muted">{{ job.type === 'single' ? tr('单图处理') : tr('文件夹批量') }} · {{ dateTime(job.created_at) }}</small></div></div><div><StatusBadge :status="job.status" /><small v-if="job.status === 'queued' && job.current_run">{{ tr('等待位置') }} {{ job.current_run.queue_position ?? tr('待更新') }}</small></div><div><strong>{{ job.progress.settled }} / {{ job.progress.total }}</strong><small>{{ tr('成功') }} {{ job.counts.succeeded }} {{ tr('· 失败') }} {{ job.counts.failed }}</small></div><RouterLink :to="`/jobs/${id(job.job_id)}`" class="button quiet">{{ job.counts.succeeded ? tr('查看成品') : tr('查看进度') }}<span class="sr-only"> {{ job.job_id }}</span></RouterLink></article>
  </div>
</template>
