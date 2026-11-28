/**
 * @fileoverview 任务设置页冗长开关的纯逻辑聚合：出征预设下拉与批量多选芯片组。
 *
 * 底层配置仍按原脚本 506 个独立键名存储与提交，仅在渲染层把同质连续开关收敛为紧凑控件。
 */

import type { Config, Field, Value } from '../api/types'
import type { Edit } from '../config/EditQueue'

/** 出征方案（A/B/C）的预设基础键名列表，顺序与原脚本一致。 */
export const SORTIE_PRESET_BASES = [
  '自定义',
  '2-1胖次',
  '2-2偷油',
  '2-3偷油',
  '3-1偷弹',
  '3-1偷弹避战巡',
  '4-3偷铝',
  '4-3偷铝避轻母',
  '4-3偷铝避战巡',
  '5-2炸鱼',
  '5-3偷钢',
  '6-1炸鱼',
  '6-1避轻母',
  '7-1炸鱼',
  '7-2练鱼',
  '8-1炸鱼',
  '8-1只打轻巡',
  '8-1不打重巡',
  '8-2炸鱼',
  '8-2不打重巡',
  '8-5不打轻巡',
  '9-1炸鱼',
  '9-2炸鱼',
] as const

export const SORTIE_SUFFIX: Record<string, string> = {
  sortie_a: '',
  sortie_b: 'B',
  sortie: 'C',
}

export const DECISIVE_BUFF_ARGS = [
  '肌肉记忆',
  '关键一击',
  '黑科技',
  '长跑训练',
  '抱头蹲防',
] as const

export const DECISIVE_SHIP_ARGS = [
  'U47',
  'U81',
  'U96',
  'U1206',
  '鹦鹉螺',
  '351',
  'U1405',
  '鲃鱼',
] as const

export interface CompactItem {
  arg: string
  definition: Field
}

export interface PresetSelectEntry {
  kind: 'preset-select'
  id: string
  label: string
  customArg: string
  items: CompactItem[]
}

export interface ToggleGroupEntry {
  kind: 'toggle-group'
  id: string
  label: string
  help: string
  emptyText: string
  allText: string
  stripPrefix?: string
  items: CompactItem[]
}

export interface PlainFieldEntry {
  kind: 'field'
  arg: string
  definition: Field
}

export type CompactEntry = PlainFieldEntry | PresetSelectEntry | ToggleGroupEntry

export interface FilteredCompactEntry {
  entry: CompactEntry
  matchedArgs: Set<string>
  autoExpand: boolean
}

export interface CompactOwner {
  group: string
  entryId: string
  kind: 'preset-select' | 'toggle-group'
  elementId: string
}

interface ToggleRule {
  id: string
  label: string
  help: string
  emptyText: string
  allText: string
  stripPrefix?: string
  matches: (arg: string, field: Field) => boolean
}

const DECISIVE_BUFF_SET = new Set<string>(DECISIVE_BUFF_ARGS)
const DECISIVE_SHIP_SET = new Set<string>(DECISIVE_SHIP_ARGS)

function toggleRulesFor(task: string, group: string): ToggleRule[] {
  if (task === 'general' && group === 'Drop') {
    return [{
      id: 'compact:general.Drop.ships',
      label: '指定捞船上锁',
      help: '捞到所选舰船时自动上锁；点击展开后可批量勾选。',
      emptyText: '未选择',
      allText: '全部已选',
      stripPrefix: '捞',
      matches: (arg, field) => field.type === 'checkbox' && arg.startsWith('捞'),
    }]
  }
  if (task === 'general' && group === 'Retirement') {
    return [{
      id: 'compact:general.Retirement.types',
      label: '拆解舰种',
      help: '自动拆解时允许拆解的舰船类型；点击展开后可批量勾选。',
      emptyText: '未选择（均不拆解）',
      allText: '全部已选',
      stripPrefix: '拆',
      matches: (arg, field) => field.type === 'checkbox' && arg.startsWith('拆') && arg !== '拆船保留装备',
    }]
  }
  if (task === 'decisive' && group === 'Decisive') {
    return [
      {
        id: 'compact:decisive.Decisive.buffs',
        label: '优先选择 BUFF',
        help: '决战满编后优先选取的战备 BUFF。',
        emptyText: '未选择',
        allText: '全部已选',
        matches: (arg, field) => field.type === 'checkbox' && DECISIVE_BUFF_SET.has(arg),
      },
      {
        id: 'compact:decisive.Decisive.ships',
        label: '优先选船与上锁',
        help: '战备舰队优先选取且捞到后自动上锁的目标舰船。',
        emptyText: '未选择',
        allText: '全部已选',
        matches: (arg, field) => field.type === 'checkbox' && DECISIVE_SHIP_SET.has(arg),
      },
    ]
  }
  return []
}

/** 去掉前缀得到芯片短标签，避免「捞U1206」「拆航母」这类重复字样占宽。 */
export function shortToggleLabel(fullLabel: string, stripPrefix?: string): string {
  if (stripPrefix && fullLabel.startsWith(stripPrefix) && fullLabel.length > stripPrefix.length) {
    return fullLabel.slice(stripPrefix.length)
  }
  return fullLabel
}

/**
 * 将分组内经过 `isFieldVisible` 过滤后的字段转换为紧凑渲染条目。
 * 命中聚合规则的成员按首个出现位置收拢为一个聚合条目，其余普通字段保持原顺序。
 */
export function buildGroupEntries(
  task: string,
  group: string,
  visibleFields: Array<[string, Field]>,
): CompactEntry[] {
  const entries: CompactEntry[] = []

  if (task in SORTIE_SUFFIX && group === 'Map') {
    const suffix = SORTIE_SUFFIX[task]
    const presetSet = new Set(SORTIE_PRESET_BASES.map(base => base + suffix))
    const items = visibleFields
      .filter(([arg]) => presetSet.has(arg))
      .map(([arg, definition]) => ({arg, definition}))
    let inserted = false
    for (const [arg, definition] of visibleFields) {
      if (presetSet.has(arg)) {
        if (!inserted && items.length > 0) {
          entries.push({
            kind: 'preset-select',
            id: `compact:${task}.${group}.preset`,
            label: '出征预设',
            customArg: `自定义${suffix}`,
            items,
          })
          inserted = true
        }
        continue
      }
      entries.push({kind: 'field', arg, definition})
    }
    return entries
  }

  const rules = toggleRulesFor(task, group)
  if (!rules.length) {
    return visibleFields.map(([arg, definition]) => ({kind: 'field', arg, definition}))
  }

  const itemsByRule = new Map<string, CompactItem[]>(rules.map(rule => [rule.id, []]))
  const ownerByArg = new Map<string, ToggleRule>()
  for (const [arg, definition] of visibleFields) {
    const matched = rules.find(rule => rule.matches(arg, definition))
    if (matched) {
      ownerByArg.set(arg, matched)
      itemsByRule.get(matched.id)!.push({arg, definition})
    }
  }

  const inserted = new Set<string>()
  for (const [arg, definition] of visibleFields) {
    const rule = ownerByArg.get(arg)
    if (!rule) {
      entries.push({kind: 'field', arg, definition})
      continue
    }
    if (!inserted.has(rule.id)) {
      inserted.add(rule.id)
      const items = itemsByRule.get(rule.id)!
      if (items.length > 0) {
        entries.push({
          kind: 'toggle-group',
          id: rule.id,
          label: rule.label,
          help: rule.help,
          emptyText: rule.emptyText,
          allText: rule.allText,
          stripPrefix: rule.stripPrefix,
          items,
        })
      }
    }
  }
  return entries
}

/** 按页内搜索关键词过滤条目；若命中多选区成员，则自动标记展开与高亮成员。 */
export function filterEntriesBySearch(
  entries: CompactEntry[],
  group: string,
  search: string,
  scopedText: (key: string) => string,
): FilteredCompactEntry[] {
  const needle = search.trim().toLowerCase()
  if (!needle) {
    return entries.map(entry => ({entry, matchedArgs: new Set<string>(), autoExpand: false}))
  }

  const result: FilteredCompactEntry[] = []
  for (const entry of entries) {
    if (entry.kind === 'field') {
      const target = `${scopedText(`${group}.${entry.arg}.name`)} ${group}.${entry.arg}`.toLowerCase()
      if (target.includes(needle)) {
        result.push({entry, matchedArgs: new Set<string>(), autoExpand: false})
      }
      continue
    }

    if (entry.kind === 'preset-select') {
      const matched = entry.label.toLowerCase().includes(needle) || entry.items.some(item => {
        const name = scopedText(`${group}.${item.arg}.name`)
        const help = scopedText(`${group}.${item.arg}.help`)
        return `${name} ${group}.${item.arg} ${help}`.toLowerCase().includes(needle)
      })
      if (matched) {
        result.push({entry, matchedArgs: new Set<string>(), autoExpand: false})
      }
      continue
    }

    const matchedArgs = new Set<string>()
    for (const item of entry.items) {
      const fullName = scopedText(`${group}.${item.arg}.name`)
      const shortName = shortToggleLabel(fullName, entry.stripPrefix)
      if (`${fullName} ${shortName} ${group}.${item.arg}`.toLowerCase().includes(needle)) {
        matchedArgs.add(item.arg)
      }
    }
    const headerMatched = `${entry.label} ${entry.help}`.toLowerCase().includes(needle)
    if (headerMatched || matchedArgs.size > 0) {
      result.push({entry, matchedArgs, autoExpand: matchedArgs.size > 0})
    }
  }
  return result
}

/** 读取某个字段当前在界面上应展示的有效值（优先取未结算草稿）。 */
export function effectiveFieldValue(
  task: string,
  group: string,
  arg: string,
  definition: Field,
  edits: Record<string, Edit>,
  configValues?: Config['values'],
): Value {
  const edit = edits[`${task}.${group}.${arg}`]
  if (edit) return edit.value
  return configValues?.[task]?.[group]?.[arg] ?? definition.value
}

/**
 * 解析当前生效的出征预设开关名：
 * 连续快速切换预设时，以序列号最高且值为 `true` 的草稿为准，避免旧的已保存草稿遮挡新选择；
 * 全部为 `false` 时回落到 `自定义` 开关。
 */
export function resolveActivePreset(
  task: string,
  group: string,
  entry: PresetSelectEntry,
  edits: Record<string, Edit>,
  configValues?: Config['values'],
): string {
  let latestTrueArg: string | undefined
  let latestSeq = -1
  for (const item of entry.items) {
    const edit = edits[`${task}.${group}.${item.arg}`]
    if (edit && edit.value === true && edit.sequence > latestSeq) {
      latestSeq = edit.sequence
      latestTrueArg = item.arg
    }
  }
  if (latestTrueArg) return latestTrueArg

  for (const item of entry.items) {
    const value = effectiveFieldValue(task, group, item.arg, item.definition, edits, configValues)
    if (value === true) return item.arg
  }
  return entry.items.some(item => item.arg === entry.customArg)
    ? entry.customArg
    : (entry.items[0]?.arg ?? entry.customArg)
}

/** 从成员路径的编辑记录里提取最新一条活跃编辑，用于聚合行的错误态反馈。 */
export function latestMemberEdit(
  task: string,
  group: string,
  args: string[],
  edits: Record<string, Edit>,
): Edit | undefined {
  let latest: Edit | undefined
  for (const arg of args) {
    const edit = edits[`${task}.${group}.${arg}`]
    if (!edit) continue
    if (!latest || edit.sequence > latest.sequence) {
      latest = edit
    }
  }
  return latest
}

/** 侧栏搜索定位：查出原三段路径是否被某个聚合控件托管，返回所属分组与定位 DOM id。 */
export function findCompactOwner(
  groups: Array<{ group: string; entries: CompactEntry[] }>,
  task: string,
  targetPath: string,
): CompactOwner | undefined {
  for (const {group, entries} of groups) {
    const prefix = `${task}.${group}.`
    if (!targetPath.startsWith(prefix)) continue
    const targetArg = targetPath.slice(prefix.length)
    for (const entry of entries) {
      if (entry.kind === 'preset-select' && entry.items.some(item => item.arg === targetArg)) {
        return {group, entryId: entry.id, kind: 'preset-select', elementId: entry.id}
      }
      if (entry.kind === 'toggle-group' && entry.items.some(item => item.arg === targetArg)) {
        return {group, entryId: entry.id, kind: 'toggle-group', elementId: targetPath}
      }
    }
  }
  return undefined
}
