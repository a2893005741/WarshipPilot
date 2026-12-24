/**
 * @fileoverview 日志过滤偏好：等级档位、过滤判定与 localStorage 持久化读取。
 */

import type { LogEntry } from '../../api/types'
import { translateCurrentUi } from '../../i18n'

/** 日常查看时保留任务进度和所有告警，排障时可切换到完整日志。 */
export const LOG_LEVELS = ['RUN', 'ALL', 'DEBUG', 'INFO', 'WARNING', 'ERROR', 'CRITICAL'] as const

export function logLevelLabel(level: string) {
  const known = LOG_LEVELS.find(item => item === level)
  return known ? translateCurrentUi(`log.level.${known}`) : level
}

/** 按 id 下限、等级与关键字过滤日志。 */
export function filterLogEntries(entries: LogEntry[], floor: number, level: string, search: string) {
  if ((entries[0]?.id ?? Infinity) > floor && level === 'ALL' && !search) return entries
  return entries.filter(entry =>
    entry.id > floor &&
    (level === 'RUN' ? entry.level !== 'DEBUG' : level === 'ALL' || entry.level === level) &&
    (!search || entry.text.toLowerCase().includes(search))
  )
}

/** 读取实例的持久化等级档位，默认显示运行日志。 */
export function loadLogLevel(instance: string): string {
  try {
    const saved = localStorage.getItem(`azurpilot.log.level.${instance}`)
    if (saved && LOG_LEVELS.some(level => level === saved)) return saved
  } catch { /* 存储不可用时使用默认等级。 */ }
  return 'RUN'
}

/** 日志排序：默认正序（旧→新），与自动滚到底的行为配套。 */
export function loadLogDescending(instance: string): boolean {
  try { return localStorage.getItem(`azurpilot.log.order.${instance}`) === 'desc' } catch { return false }
}

/** 读取日志展示形态偏好，缺省卡片视图。 */
export function loadLogViewMode(): 'cards' | 'classic' {
  try {
    const saved = localStorage.getItem('azurpilot.log.viewMode')
    if (saved === 'cards' || saved === 'classic') return saved
  } catch { /* 存储不可用时默认卡片视图 */ }
  return 'cards'
}
