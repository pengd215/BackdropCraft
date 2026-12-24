import { language, tr, t } from './i18n.ts'
import type { Background, Materials } from './types'
const names: Record<string, string> = {
  queued: '等待队列', scanning: '正在扫描', completed: '已完成', failed: '失败', preparing: '正在预检', ready: '待确认', invalid: '配置有阻断', expired: '计划已过期', consumed: '已提交',
  preparing_model: '准备模型', running: '处理中', partial_failed: '部分失败', interrupted: '已中断', pending: '未开始', processing: '处理中', succeeded: '成功', skipped: '已跳过', cancelled: '已取消', cancelling: '停止后续图片中',
  reading: '读取原图', removing_background: '正在抠图', compositing: '合成素材', saving: '保存成品', initial: '首次执行', retry: '重试', recovery: '恢复执行',
  top_right: '右上角', bottom_right: '右下角', top_left: '左上角', bottom_left: '左下角', original: '原图尺寸',
}
export const label = (value: string | null | undefined) => value ? tr(names[value] || value) : '—'
export const dateTime = (value: string | null | undefined) => value ? new Date(value).toLocaleString(language.value, { hour12: false }) : '—'
export function elapsed(value: number | null | undefined) {
  if (value == null) return '—'
  const seconds = Math.floor(value / 1000)
  if (language.value === 'en') return seconds >= 60 ? Math.floor(seconds / 60) + 'm ' + (seconds % 60) + 's' : seconds + 's'
  return seconds >= 60 ? `${Math.floor(seconds / 60)}分${seconds % 60}秒` : `${seconds}秒`
}
export const bytes = (value: number) => value >= 1048576 ? `${(value / 1048576).toFixed(1)} MB` : `${Math.ceil(value / 1024)} KB`
export const backgroundText = (background: Background | undefined) => !background ? tr('未解析') : background.kind === 'solid' ? t('纯色 ', 'Solid ') + background.color : tr('图片素材') + ' ' + background.asset_id
export function materialText(materials: Materials | null | undefined, role: 'background' | 'logo' | 'watermark') {
  if (!materials) return tr('尚无解析结果')
  return role === 'background' ? backgroundText(materials.background) : materials[role]?.asset_id || tr('不添加')
}
export const outputPath = (root: string | undefined, relative: string | undefined) => root && relative ? `${root.replace(/[\\/]$/, '')}${root.includes('\\') ? '\\' : '/'}${root.includes('\\') ? relative.replaceAll('/', '\\') : relative}` : ''
