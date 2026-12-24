<script setup lang="ts">
import { tr } from '../i18n'
import { ref, watch } from 'vue'
import { mediaUrl } from '../api'
const props = defineProps<{ mediaId?: string | null; name: string; compact?: boolean; empty?: string }>()
const failed = ref(false)
const version = ref(0)
watch(() => props.mediaId, () => { failed.value = false; version.value++ })
function retry() { failed.value = false; version.value++ }
</script>
<template>
  <div :class="['media-frame', { compact }]">
    <img v-if="mediaId && !failed" :key="`${mediaId}-${version}`" :src="mediaUrl(mediaId)" :alt="name" :loading="compact ? 'lazy' : 'eager'" @error="failed = true" />
    <div v-else-if="failed" class="media-message" role="alert"><span>{{ tr('预览文件不可用') }}</span><small v-if="!compact">{{ tr('文件可能已移动、尚未就绪或会话失效。历史记录不受影响。') }}</small><button v-if="!compact" @click="retry">{{ tr('重新读取预览') }}</button></div>
    <div v-else class="media-message"><svg v-if="!compact" width="40" height="40" viewBox="0 0 40 40" fill="none" aria-hidden="true"><rect x="5" y="5" width="30" height="30" rx="3" stroke="currentColor"/><circle cx="14" cy="14" r="3" stroke="currentColor"/><path d="m6 29 9-9 6 6 5-5 9 9" stroke="currentColor"/></svg><span>{{ empty || tr('尚无可用预览') }}</span></div>
  </div>
</template>
