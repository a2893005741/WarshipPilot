// @vitest-environment jsdom
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { afterEach, describe, expect, it, vi } from 'vitest'
import type { Field } from '../api/types'
import type { Edit } from '../config/EditQueue'
import { CollapsibleToggleGroupRow, PresetSelectRow } from './CompactConfigFields'
import {
  buildGroupEntries,
  filterEntriesBySearch,
  findCompactOwner,
  resolveActivePreset,
  type PresetSelectEntry,
  type ToggleGroupEntry,
} from './compactFields'

vi.mock('../app/context', () => ({useApp: () => ({ui: (key: string) => key})}))

afterEach(cleanup)

function checkboxField(): Field {
  return {type: 'checkbox', value: false, option: [TrueFalse(true), TrueFalse(false)]}
}

function TrueFalse(v: boolean) {
  return v
}

function selectField(): Field {
  return {type: 'select', value: 0, option: [0, 1]}
}

describe('compactFields 纯逻辑', () => {
  it('正确聚合出征预设并保持其它 Map 字段独立', () => {
    const fields: Array<[string, Field]> = [
      ['自定义B', checkboxField()],
      ['2-1胖次B', checkboxField()],
      ['6-1炸鱼B', checkboxField()],
      ['章B', selectField()],
      ['胖次方案B', checkboxField()],
    ]
    const entries = buildGroupEntries('sortie_b', 'Map', fields)
    expect(entries.map(e => e.kind)).toEqual(['preset-select', 'field', 'field'])
    const preset = entries[0] as PresetSelectEntry
    expect(preset.customArg).toBe('自定义B')
    expect(preset.items.map(i => i.arg)).toEqual(['自定义B', '2-1胖次B', '6-1炸鱼B'])
  })

  it('正确聚合通用捞船/拆船和决战 BUFF/选船并保留非目标字段', () => {
    const dropEntries = buildGroupEntries('general', 'Drop', [
      ['捞船截图', selectField()],
      ['图鉴新船', selectField()],
      ['捞U1206', checkboxField()],
      ['捞空想', checkboxField()],
    ])
    expect(dropEntries.map(e => e.kind)).toEqual(['field', 'field', 'toggle-group'])
    expect((dropEntries[2] as ToggleGroupEntry).items.map(i => i.arg)).toEqual(['捞U1206', '捞空想'])

    const retireEntries = buildGroupEntries('general', 'Retirement', [
      ['拆船方式', selectField()],
      ['拆船保留装备', checkboxField()],
      ['拆航母', checkboxField()],
      ['拆驱逐', checkboxField()],
    ])
    expect(retireEntries.map(e => e.kind)).toEqual(['field', 'field', 'toggle-group'])
    expect((retireEntries[2] as ToggleGroupEntry).items.map(i => i.arg)).toEqual(['拆航母', '拆驱逐'])

    const decisiveEntries = buildGroupEntries('decisive', 'Decisive', [
      ['决战换票开关', checkboxField()],
      ['肌肉记忆', checkboxField()],
      ['关键一击', checkboxField()],
      ['开局SL潜艇', checkboxField()],
      ['U47', checkboxField()],
      ['U81', checkboxField()],
    ])
    expect(decisiveEntries.map(e => e.kind)).toEqual(['field', 'toggle-group', 'field', 'toggle-group'])
    expect((decisiveEntries[1] as ToggleGroupEntry).items.map(i => i.arg)).toEqual(['肌肉记忆', '关键一击'])
    expect((decisiveEntries[3] as ToggleGroupEntry).items.map(i => i.arg)).toEqual(['U47', 'U81'])
  })

  it('连续切换预设时按最高 sequence 的激活草稿决定当前选中项', () => {
    const entry: PresetSelectEntry = {
      kind: 'preset-select',
      id: 'compact:sortie_a.Map.preset',
      label: '出征预设',
      customArg: '自定义',
      items: [
        {arg: '自定义', definition: checkboxField()},
        {arg: '2-1胖次', definition: checkboxField()},
        {arg: '6-1炸鱼', definition: checkboxField()},
      ],
    }
    const edits: Record<string, Edit> = {
      'sortie_a.Map.2-1胖次': {value: true, payload: true, sequence: 1, status: 'saved'},
      'sortie_a.Map.6-1炸鱼': {value: true, payload: true, sequence: 2, status: 'saving'},
    }
    expect(resolveActivePreset('sortie_a', 'Map', entry, edits, {sortie_a: {Map: {自定义: true}}})).toBe('6-1炸鱼')
    expect(resolveActivePreset('sortie_a', 'Map', entry, {}, {sortie_a: {Map: {自定义: false}}})).toBe('自定义')
  })

  it('搜索命中多选成员时自动展开，侧栏定位能映射回聚合芯片', () => {
    const dropEntries = buildGroupEntries('general', 'Drop', [
      ['捞船截图', selectField()],
      ['捞U1206', checkboxField()],
      ['捞空想', checkboxField()],
    ])
    const scopedText = (k: string) => {
      if (k === 'Drop.捞船截图.name') return '捞船截图'
      if (k === 'Drop.捞U1206.name') return '捞U1206'
      if (k === 'Drop.捞空想.name') return '捞空想'
      return k
    }
    const filtered = filterEntriesBySearch(dropEntries, 'Drop', 'u1206', scopedText)
    expect(filtered).toHaveLength(1)
    expect(filtered[0]?.autoExpand).toBe(true)
    expect([...(filtered[0]?.matchedArgs ?? [])]).toEqual(['捞U1206'])

    const owner = findCompactOwner([{group: 'Drop', entries: dropEntries}], 'general', 'general.Drop.捞U1206')
    expect(owner).toEqual({
      group: 'Drop',
      entryId: 'compact:general.Drop.ships',
      kind: 'toggle-group',
      elementId: 'general.Drop.捞U1206',
    })
  })
})

describe('PresetSelectRow 与 CollapsibleToggleGroupRow', () => {
  it('选择预设下拉选项后立即应用并动态切换下方说明', async () => {
    const onSelect = vi.fn()
    Object.defineProperty(Element.prototype, 'scrollIntoView', {configurable: true, value: vi.fn()})
    try {
      const entry: PresetSelectEntry = {
        kind: 'preset-select',
        id: 'compact:sortie_a.Map.preset',
        label: '出征预设',
        customArg: '自定义',
        items: [
          {arg: '自定义', definition: checkboxField()},
          {arg: '2-1胖次', definition: checkboxField()},
          {arg: '6-1炸鱼', definition: checkboxField()},
        ],
      }
      const names: Record<string, string> = {
        'Map.自定义.name': '自定义',
        'Map.自定义.help': '恢复自定义设置',
        'Map.2-1胖次.name': '2-1胖次',
        'Map.2-1胖次.help': '4条船去。',
        'Map.6-1炸鱼.name': '6-1炸鱼',
        'Map.6-1炸鱼.help': '练级圣地。',
      }
      render(
        <PresetSelectRow
          task="sortie_a"
          group="Map"
          entry={entry}
          edits={{}}
          configValues={{sortie_a: {Map: {自定义: true, '2-1胖次': false, '6-1炸鱼': false}}}}
          scopedText={k => names[k] ?? k}
          onSelect={onSelect}
        />,
      )
      expect(screen.getByText('恢复自定义设置')).toBeTruthy()
      const trigger = screen.getByRole('combobox', {name: '出征预设'})
      fireEvent.keyDown(trigger, {key: 'ArrowDown'})
      fireEvent.click(await screen.findByRole('option', {name: '2-1胖次'}))
      await waitFor(() => expect(onSelect).toHaveBeenCalledExactlyOnceWith('2-1胖次'))
    } finally {
      delete (Element.prototype as {scrollIntoView?: Element['scrollIntoView']}).scrollIntoView
    }
  })

  it('多选区默认折叠显示摘要，展开后支持单选及增量全选/清空', () => {
    const onToggleExpand = vi.fn()
    const onToggleItem = vi.fn()
    const onBatchChange = vi.fn()
    const entry: ToggleGroupEntry = {
      kind: 'toggle-group',
      id: 'compact:general.Drop.ships',
      label: '指定捞船上锁',
      help: '捞到所选舰船时自动上锁；点击展开后可批量勾选。',
      emptyText: '未选择',
      allText: '全部已选',
      stripPrefix: '捞',
      items: [
        {arg: '捞U1206', definition: checkboxField()},
        {arg: '捞空想', definition: checkboxField()},
        {arg: '捞欧根', definition: checkboxField()},
      ],
    }
    const baseProps = {
      task: 'general',
      group: 'Drop',
      entry,
      edits: {},
      configValues: {general: {Drop: {捞U1206: true, 捞空想: false, 捞欧根: false}}},
      matchedArgs: new Set<string>(),
      batchBusy: false,
      connectionReady: true,
      scopedText: (k: string) => k.replace(/^Drop\./, '').replace(/\.name$/, ''),
      onToggleExpand,
      onToggleItem,
      onBatchChange,
    }

    const view = render(<CollapsibleToggleGroupRow {...baseProps} expanded={false} />)
    expect(screen.getByText('1 / 3')).toBeTruthy()
    expect(screen.getByText('U1206')).toBeTruthy()
    expect(screen.queryByRole('checkbox', {name: '捞U1206'})).toBeNull()
    fireEvent.click(screen.getByRole('button', {name: '展开选择'}))
    expect(onToggleExpand).toHaveBeenCalledTimes(1)

    view.rerender(<CollapsibleToggleGroupRow {...baseProps} expanded={true} />)
    const u1206 = screen.getByRole('checkbox', {name: '捞U1206'})
    expect(u1206.getAttribute('aria-checked')).toBe('true')
    expect(u1206.textContent).toContain('U1206')
    fireEvent.click(u1206)
    expect(onToggleItem).toHaveBeenCalledExactlyOnceWith('捞U1206', false)

    fireEvent.click(screen.getByRole('button', {name: '全选'}))
    expect(onBatchChange).toHaveBeenCalledWith([
      {path: 'general.Drop.捞空想', value: true},
      {path: 'general.Drop.捞欧根', value: true},
    ])

    fireEvent.click(screen.getByRole('button', {name: '清空'}))
    expect(onBatchChange).toHaveBeenLastCalledWith([
      {path: 'general.Drop.捞U1206', value: false},
    ])
  })
})
