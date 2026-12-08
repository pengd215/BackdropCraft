<script setup lang="ts">
import type { ApiErrorBody } from '../types'
import ErrorNotice from './ErrorNotice.vue'
defineProps<{ count: number; total: number | null; next: string | null; loading: boolean; error?: ApiErrorBody | null }>()
defineEmits<{ more: []; refresh: [] }>()
</script>
<template>
  <ErrorNotice :error="error" />
  <div class="pager">
    <span class="muted">{{ total === null ? '正在读取清单…' : `已显示 ${count} / ${total} 条` }}</span>
    <div class="actions"><button v-if="next" :disabled="loading" @click="$emit('more')">{{ loading ? '读取中…' : '加载下一页' }}</button><button :disabled="loading" class="quiet" @click="$emit('refresh')">刷新清单</button></div>
  </div>
</template>
