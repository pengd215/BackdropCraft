<script setup lang="ts">
import { computed } from 'vue'
import { t } from '../i18n'
import type { Job } from '../types'
const props = defineProps<{ job: Job }>()
const groups = computed(() => props.job.product_groups || [])
const completed = computed(() => groups.value.filter(g => g.total === g.settled).length)
const withErrors = computed(() => groups.value.filter(g => g.failed > 0).length)
const current = computed(() => groups.value.find(g => g.active))
</script>

<template>
  <div class="products">
    <p v-if="job.status === 'queued' && job.current_run?.started_at" role="status">
      {{ t('批量进度已保留，单图处理结束后自动继续。','Batch progress saved. Processing resumes after the single image.') }}
    </p>
    <details open>
      <summary>
        {{ t('产品进度','Product progress') }}　{{ completed }} / {{ groups.length }}
        <span v-if="current" class="path">　{{ current.path }} · {{ current.settled }} / {{ current.total }}</span>
        <span v-if="withErrors" class="validation">　{{ t('有异常的产品','Products with errors') }} {{ withErrors }}</span>
      </summary>
      <div class="groups">
        <div v-for="g in groups" :key="g.path" :class="{active:g.active}">
          <b>{{ g.number == null ? '—' : String(g.number).padStart(3,'0') }}</b>
          <span class="path">{{ g.path === '.' ? t('根目录','Root folder') : g.path }}</span>
          <span>{{ g.settled }} / {{ g.total }}</span>
          <small v-if="g.failed" class="validation">{{ t('失败','Failed') }} {{ g.failed }}</small>
          <small v-else-if="g.active" class="active">{{ t('处理中','Processing') }}</small>
          <small v-else-if="g.skipped">{{ t('跳过','Skipped') }} {{ g.skipped }}</small>
          <small v-else-if="g.settled === g.total" class="done">{{ t('完成','Done') }}</small>
          <small v-else>{{ g.settled ? t('未完成','Incomplete') : t('未开始','Not started') }}</small>
        </div>
      </div>
    </details>
  </div>
</template>
<style scoped>
.products { border-top: 1px solid var(--line); padding-top: 12px; margin-top: 14px; }
.groups { max-height: 214px; overflow-y: auto; margin-top: 10px; }
.groups div { display: grid; grid-template-columns: minmax(40px,auto) 1fr auto auto; align-items:center; padding: 8px; gap: 10px; border-top: 1px solid var(--line); }
.done { color: #08715e; }
.active { background: #edf3ff; color: var(--blue); }
</style>
