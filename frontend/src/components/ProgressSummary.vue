<script setup lang="ts">
import { t, tr } from '../i18n'
import type { Job } from '../types'
import { elapsed, label } from '../format'
import StatusBadge from './StatusBadge.vue'
defineProps<{ job: Job; compact?: boolean }>()
</script>
<template>
  <div class="progress-summary">
    <div class="split"><StatusBadge :status="job.status" /><span>{{ tr('全任务已完成') }} <strong>{{ job.progress.settled }} / {{ job.progress.total }}</strong></span></div>
    <p v-if="job.type === 'folder' && job.status === 'queued' && job.current_run?.started_at" class="muted" role="status">{{ t('批量任务已让位，轮到时会从下一张继续。', 'Batch paused for priority work. It will resume with the next image.') }}</p>
    <progress :value="job.progress.settled" :max="job.progress.total" :aria-label="t('已完成 ' + job.progress.settled + ' 张，共 ' + job.progress.total + ' 张', job.progress.settled + ' of ' + job.progress.total + ' finished')" />
    <div class="counts"><span>{{ tr('成功') }} {{ job.counts.succeeded }}</span><span>{{ tr('失败') }} {{ job.counts.failed }}</span><span>{{ tr('跳过') }} {{ job.counts.skipped }}</span><template v-if="!compact"><span>{{ tr('未开始') }} {{ job.counts.pending }}</span><span>{{ tr('处理中') }} {{ job.counts.processing }}</span><span>{{ tr('中断') }} {{ job.counts.interrupted }}</span><span>{{ tr('已取消') }} {{ job.counts.cancelled }}</span></template></div>
    <template v-if="!compact"><small class="muted">{{ tr('已完成包含成功、失败和跳过；中断与未开始不计入完成。') }}</small>
      <p v-if="job.current_run" class="muted">{{ job.current_run.kind === 'retry' ? tr('本次重试') : job.current_run.kind === 'recovery' ? tr('本次恢复') : tr('本次初始处理') }} {{ job.current_run.settled_count }} / {{ job.current_run.target_count }} · {{ label(job.current_run.status) }} {{ tr('· 活跃耗时') }} {{ elapsed(job.current_run.active_elapsed_ms) }}<template v-if="job.current_run.queue_position !== null"> {{ tr('· 等待位置') }} {{ job.current_run.queue_position }}</template></p>
      <small v-if="job.current_run && job.current_run.kind !== 'initial'" class="muted">{{ tr('重试或恢复仅统计本轮选择；选中项重新待处理会使全任务进度回退，单轮完成不等于全任务完成。') }}</small>
      <p v-if="job.current_item" class="path">{{ tr('当前：') }}{{ job.current_item.relative_path }}<br />{{ label(job.current_item.stage) }} · {{ elapsed(job.current_item.stage_elapsed_ms) }}</p>
    </template>
  </div>
</template>
