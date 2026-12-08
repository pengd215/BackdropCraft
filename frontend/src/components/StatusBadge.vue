<script setup lang="ts">
import { label } from '../format'
defineProps<{ status: string }>()
</script>
<template><span :class="['status', status]">{{ label(status) }}</span></template>
