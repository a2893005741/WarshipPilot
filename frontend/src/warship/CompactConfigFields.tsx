/**
 * @fileoverview 紧凑配置字段控件：出征预设下拉选择与可折叠多选芯片区。
 */

import { Check, ChevronDown } from 'lucide-react'
import type { Config, Value } from '../api/types'
import { htmlToPlainText } from '../app/htmlText'
import { EditStatus } from '../components/EditStatus'
import { Select } from '../components/Select'
import type { Edit } from '../config/EditQueue'
import {
  effectiveFieldValue,
  latestMemberEdit,
  resolveActivePreset,
  shortToggleLabel,
  type PresetSelectEntry,
  type ToggleGroupEntry,
} from './compactFields'
import './CompactConfigFields.css'

/** 出征预设下拉行：选中预设后立即应用，并在标签下方同步展示对应预设的配队说明。 */
export function PresetSelectRow({
  task,
  group,
  entry,
  edits,
  configValues,
  scopedText,
  onSelect,
}: {
  task: string
  group: string
  entry: PresetSelectEntry
  edits: Record<string, Edit>
  configValues?: Config['values']
  scopedText: (key: string) => string
  onSelect: (arg: string) => void
}) {
  const activeArg = resolveActivePreset(task, group, entry, edits, configValues)
  const activeItem = entry.items.find(item => item.arg === activeArg) ?? entry.items[0]
  const activeEdit = latestMemberEdit(task, group, entry.items.map(item => item.arg), edits)
  const helpText = activeItem ? scopedText(`${group}.${activeItem.arg}.help`) : ''
  const disabled = activeItem ? ['disabled', 'readonly'].includes(activeItem.definition.display ?? '') : false

  return (
    <div className="field-row">
      <div className="field-label">
        <label htmlFor={entry.id}>{entry.label}</label>
        {activeItem && helpText && helpText !== 'help' && helpText !== activeItem.arg && (
          <p>{htmlToPlainText(helpText)}</p>
        )}
      </div>
      <div className="field-control">
        <Select
          id={entry.id}
          aria-label={entry.label}
          value={JSON.stringify(activeArg)}
          disabled={disabled}
          aria-invalid={activeEdit?.status === 'error' || undefined}
          aria-describedby={activeEdit?.status === 'error' ? `${entry.id}-status` : undefined}
          onChange={event => {
            const nextArg = JSON.parse(event.target.value) as string
            if (nextArg) onSelect(nextArg)
          }}
        >
          {entry.items.map(item => (
            <option key={item.arg} value={JSON.stringify(item.arg)}>
              {scopedText(`${group}.${item.arg}.name`)}
            </option>
          ))}
        </Select>
        <EditStatus id={entry.id} edit={activeEdit} />
      </div>
    </div>
  )
}

const PREVIEW_LIMIT = 6

/** 可折叠多选芯片区：默认收起仅占一行并展示已选摘要，展开后可在紧凑网格中单选或全选/清空。 */
export function CollapsibleToggleGroupRow({
  task,
  group,
  entry,
  edits,
  configValues,
  expanded,
  matchedArgs,
  batchBusy,
  connectionReady,
  scopedText,
  onToggleExpand,
  onToggleItem,
  onBatchChange,
}: {
  task: string
  group: string
  entry: ToggleGroupEntry
  edits: Record<string, Edit>
  configValues?: Config['values']
  expanded: boolean
  matchedArgs: Set<string>
  batchBusy: boolean
  connectionReady: boolean
  scopedText: (key: string) => string
  onToggleExpand: () => void
  onToggleItem: (arg: string, nextValue: boolean) => void
  onBatchChange: (changes: Array<{ path: string; value: Value }>) => void
}) {
  const states = entry.items.map(item => {
    const fullLabel = scopedText(`${group}.${item.arg}.name`)
    const checked = Boolean(effectiveFieldValue(task, group, item.arg, item.definition, edits, configValues))
    const readonly = ['disabled', 'readonly'].includes(item.definition.display ?? '')
    return {
      arg: item.arg,
      fullLabel,
      shortLabel: shortToggleLabel(fullLabel, entry.stripPrefix),
      checked,
      readonly,
    }
  })

  const selected = states.filter(item => item.checked)
  const totalCount = states.length
  const selectedCount = selected.length
  const allSelected = totalCount > 0 && selectedCount === totalCount
  const activeEdit = latestMemberEdit(task, group, entry.items.map(item => item.arg), edits)
  const preview = selected.slice(0, PREVIEW_LIMIT)
  const overflow = selectedCount - preview.length
  const editableStates = states.filter(item => !item.readonly)
  const canSelectAll = !batchBusy && connectionReady && editableStates.some(item => !item.checked)
  const canClearAll = !batchBusy && connectionReady && editableStates.some(item => item.checked)

  return (
    <div className={`field-row field-row-multiline compact-toggle-row${expanded ? ' is-expanded' : ''}`} id={entry.id}>
      <div className="compact-toggle-header">
        <div className="field-label">
          <div className="compact-toggle-title">
            <span className="field-name">{entry.label}</span>
            <span className={`compact-count-badge${selectedCount > 0 ? ' has-selection' : ''}`}>
              {selectedCount} / {totalCount}
            </span>
          </div>
          {entry.help && <p>{entry.help}</p>}
          {!expanded && (
            <div className="compact-summary-pills" aria-live="polite">
              {selectedCount === 0 && <span className="compact-summary-empty">{entry.emptyText}</span>}
              {allSelected && (
                <span className="compact-pill compact-pill-all">
                  {entry.allText}（{totalCount} / {totalCount}）
                </span>
              )}
              {selectedCount > 0 && !allSelected && (
                <>
                  {preview.map(item => (
                    <span key={item.arg} className="compact-pill" title={item.fullLabel}>
                      {item.shortLabel}
                    </span>
                  ))}
                  {overflow > 0 && <span className="compact-pill compact-pill-more">+{overflow}</span>}
                </>
              )}
            </div>
          )}
        </div>
        <div className="compact-toggle-actions">
          <EditStatus id={entry.id} edit={activeEdit} />
          <button
            type="button"
            className="button subtle compact-expand-btn"
            aria-expanded={expanded}
            aria-controls={`${entry.id}-panel`}
            onClick={onToggleExpand}
          >
            <span>{expanded ? '收起' : '展开选择'}</span>
            <ChevronDown size={15} className="compact-expand-chevron" aria-hidden="true" />
          </button>
        </div>
      </div>

      {expanded && (
        <div className="compact-toggle-panel" id={`${entry.id}-panel`}>
          <div className="compact-toggle-toolbar">
            <span className="compact-toolbar-summary">
              已选 {selectedCount} / {totalCount}
            </span>
            <div className="compact-toolbar-buttons">
              <button
                type="button"
                className="button subtle compact-batch-btn"
                disabled={!canSelectAll}
                onClick={() => onBatchChange(
                  editableStates
                    .filter(item => !item.checked)
                    .map(item => ({path: `${task}.${group}.${item.arg}`, value: true})),
                )}
              >
                全选
              </button>
              <button
                type="button"
                className="button subtle compact-batch-btn"
                disabled={!canClearAll}
                onClick={() => onBatchChange(
                  editableStates
                    .filter(item => item.checked)
                    .map(item => ({path: `${task}.${group}.${item.arg}`, value: false})),
                )}
              >
                清空
              </button>
            </div>
          </div>
          <div className="compact-chip-grid" role="group" aria-label={entry.label}>
            {states.map(item => {
              const path = `${task}.${group}.${item.arg}`
              const isMatch = matchedArgs.size > 0 && matchedArgs.has(item.arg)
              const isDimmed = matchedArgs.size > 0 && !matchedArgs.has(item.arg)
              return (
                <button
                  key={item.arg}
                  id={path}
                  type="button"
                  role="checkbox"
                  aria-checked={item.checked}
                  aria-label={item.fullLabel}
                  title={item.fullLabel}
                  disabled={item.readonly || batchBusy}
                  className={
                    `compact-chip${item.checked ? ' is-checked' : ''}`
                    + `${isMatch ? ' is-match' : ''}`
                    + `${isDimmed ? ' is-dimmed' : ''}`
                  }
                  onClick={() => onToggleItem(item.arg, !item.checked)}
                >
                  <span className="compact-chip-box" aria-hidden="true">
                    {item.checked && <Check size={12} strokeWidth={2.75} />}
                  </span>
                  <span className="compact-chip-label">{item.shortLabel}</span>
                </button>
              )
            })}
          </div>
        </div>
      )}
    </div>
  )
}
