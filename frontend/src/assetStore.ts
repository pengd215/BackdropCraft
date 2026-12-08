import { reactive } from 'vue'
import type { Asset } from './types'
export const assets = reactive<Record<string, Asset>>({})
