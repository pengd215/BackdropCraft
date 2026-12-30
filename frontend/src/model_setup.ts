import { t, tr } from './i18n.ts'
import type { ModelName, ModelSetup } from './types.ts'

export const options = [
  { id: 'u2net', title: '高清模式', size: '168 MB', detail: '注重边缘细节，适合商品主图。' },
  { id: 'birefnet-lite', title: '增强模式', size: '214 MB', detail: '1024 输入，镂空与细边更强；CPU 处理较慢。' },
  { id: 'u2netp', title: '快速模式', size: '4.4 MB', detail: '优先考虑速度，适合批量预览。' },
] as const

export type Catalog = { installed: Partial<Record<ModelName, string>>; destination: string; can_browse?: boolean }
export function preferredModel(catalog: Catalog, active?: ModelName) {
  return active && catalog.installed[active] ? active : options.find(item => catalog.installed[item.id])?.id ?? 'u2net'
}
export function progressLabel(state: ModelSetup) {
  switch (state.phase) {
    case 'browsing': return tr('请在系统窗口中选择模型文件夹…')
    case 'downloading': {
      const received = state.received || 0
      const total = state.total || 0
      if (!received) return t('正在连接模型下载服务…', 'Connecting to the model download service…')
      const label = tr('正在下载 ') + (received / 1048576).toFixed(1) + ' / ' + (total / 1048576).toFixed(1) + ' MB'
      const speed = state.bytes_per_second
      if (!speed || received >= total) return label
      const seconds = Math.ceil((total - received) / speed)
      const remaining = seconds < 60 ? seconds + t(' 秒', ' s') : Math.ceil(seconds / 60) + t(' 分钟', ' min')
      const rate = speed < 104858 ? Math.round(speed / 1024) + ' KB/s' : (speed / 1048576).toFixed(1) + ' MB/s'
      return label + ' · ' + rate + t(' · 下载还需约 ', ' · About ') + remaining
    }
    case 'cancelling': return tr('正在取消下载…')
    case 'verifying': return tr('正在核对模型文件…')
    case 'starting': return t('正在启动本地模型，此步骤无需联网…', 'Starting the local model. No connection needed…')
    default: return ''
  }
}
