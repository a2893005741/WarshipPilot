import { Fragment, useEffect, useMemo, useState } from 'react'
import { ArrowDownUp, BookmarkPlus, ChevronDown, ChevronUp, Download, RotateCcw, SlidersHorizontal, Trash2 } from 'lucide-react'
import type {
  WarshipExpedition24hTheory,
  WarshipStatsExpedition24h,
} from '../api/types'
import { Select } from '../components/FormControls'
import { Button } from '../components/ui/button'
import {
  buildRankedExpeditionRows,
  calcSquadScheduleSummary,
  checkSegmentDuration,
  createEmptySquads,
  DEFAULT_WEIGHTS,
  FALLBACK_PLANNER_REFERENCE,
  getPresetBaseGreatRate,
  loadMapOverrides,
  loadPlannerConfig,
  loadPlannerSquads,
  loadSavedPlans,
  PRESET_META,
  saveMapOverrides,
  savePlannerConfig,
  savePlannerSquads,
  saveSavedPlans,
  squadsFromIds,
  type ExpeditionBonusOverride,
  type PlannerGlobalConfig,
  type PlannerPresetId,
  type SavedPlannerPlan,
  type SquadSchedule,
} from './expeditionPlannerModel'
import { ITEM_META, RESOURCE_SERIES_META } from './StatisticsCharts'

type PlannerSubTab = 'ranking' | 'schedule' | 'reference'
type QuickScope = 'all' | 'actual' | 'fast_repair' | 'fast_build' | 'ship_blueprint' | 'equipment_blueprint'
type RankSortKey =
  | 'weightedTotal'
  | 'expectedTotal'
  | 'expectedFuel'
  | 'expectedAmmo'
  | 'expectedSteel'
  | 'expectedBauxite'
  | 'expectedItems'
  | 'expectedAdmiralExp'
  | 'expectedAffection'
  | 'durationMinutes'
  | 'actualTotal'

const ITEM_META_BY_KEY = new Map<string, (typeof ITEM_META)[number]>(ITEM_META.map(m => [m.key, m]))

function formatHoursLabel(minutes: number): string {
  const h = minutes / 60
  return Number.isInteger(h) ? `${h}h` : `${Number(h.toFixed(2))}h`
}

function formatPct(rate: number): string {
  return `${Math.round(rate * 100)}%`
}

function formatNum(value: number, decimals = 2): string {
  return value.toLocaleString(undefined, {
    minimumFractionDigits: decimals,
    maximumFractionDigits: decimals,
  })
}

function FleetSegmentsBadges({source, preset}: {source: WarshipExpedition24hTheory; preset: PlannerPresetId}) {
  if (preset === 'nga_top' && source.topRecommendedFleet) {
    return (
      <div className="ws-fleet-tags" title={`旗舰等级要求 ${source.flagshipLevel ?? 1}`}>
        <span className="ws-fleet-seg">{source.topRecommendedFleet}</span>
      </div>
    )
  }
  const segs = source.fleetSegments
  if (!segs || segs.length === 0) {
    return <span className="ws-fleet-seg">{source.recommendedFleet || '—'}</span>
  }
  return (
    <div className="ws-fleet-tags" title={`旗舰等级要求 ${source.flagshipLevel ?? 1}`}>
      {segs.map((seg, idx) => (
        <Fragment key={`${seg.text}-${idx}`}>
          {idx > 0 && <span className="ws-fleet-sep">/</span>}
          <span className={seg.required ? 'ws-fleet-req' : 'ws-fleet-seg'}>{seg.text}</span>
        </Fragment>
      ))}
    </div>
  )
}

export function ExpeditionPlanner({
  hourly24,
  instance,
  notify,
}: {
  hourly24: WarshipStatsExpedition24h
  instance: string
  notify: (msg: string, error?: boolean) => void
}) {
  const reference = hourly24.plannerReference ?? FALLBACK_PLANNER_REFERENCE
  const [subTab, setSubTab] = useState<PlannerSubTab>('ranking')
  const [config, setConfig] = useState<PlannerGlobalConfig>(() => loadPlannerConfig())
  const [mapOverrides, setMapOverrides] = useState<Record<string, ExpeditionBonusOverride>>(() => loadMapOverrides())
  const [squads, setSquads] = useState<SquadSchedule>(() => {
    const saved = loadPlannerSquads()
    if (saved) return saved
    const active = hourly24.activeExpeditions?.expeditionIds ?? []
    if (active.length > 0) return squadsFromIds(active, 24)
    if (hourly24.actual24h.length > 0) {
      return squadsFromIds(hourly24.actual24h.slice(0, 4).map(a => a.expeditionId), 24)
    }
    return squadsFromIds(['2-1', '8-3', '9-3', '10-1'], 24)
  })
  const [savedPlans, setSavedPlans] = useState<SavedPlannerPlan[]>(() => loadSavedPlans())
  const [planNameInput, setPlanNameInput] = useState('')
  const [showCampaignCores, setShowCampaignCores] = useState(false)

  // Ranking filters & sort
  const [chapterFilter, setChapterFilter] = useState('')
  const [search, setSearch] = useState('')
  const [quickScope, setQuickScope] = useState<QuickScope>('all')
  const [expandedRow, setExpandedRow] = useState<string | null>(null)
  const [sort, setSort] = useState<{key: RankSortKey; desc: boolean}>({key: 'weightedTotal', desc: true})

  useEffect(() => { savePlannerConfig(config) }, [config])
  useEffect(() => { saveMapOverrides(mapOverrides) }, [mapOverrides])
  useEffect(() => { savePlannerSquads(squads) }, [squads])
  useEffect(() => { saveSavedPlans(savedPlans) }, [savedPlans])

  const rankedRows = useMemo(
    () => buildRankedExpeditionRows(hourly24.theory24h, config, mapOverrides),
    [hourly24.theory24h, config, mapOverrides],
  )

  const rowById = useMemo(
    () => new Map(rankedRows.map(row => [row.source.expeditionId, row])),
    [rankedRows],
  )

  const orderedCatalogIds = useMemo(
    () => [...hourly24.theory24h].sort((a, b) => a.chapter - b.chapter || a.slot - b.slot),
    [hourly24.theory24h],
  )

  const filteredRows = useMemo(() => {
    const q = search.trim().toLowerCase()
    const list = rankedRows.filter(row => {
      const s = row.source
      if (chapterFilter && String(s.chapter) !== chapterFilter) return false
      if (quickScope === 'actual' && s.actualCount <= 0) return false
      if (
        (quickScope === 'fast_repair' ||
          quickScope === 'fast_build' ||
          quickScope === 'ship_blueprint' ||
          quickScope === 'equipment_blueprint') &&
        s.itemId !== quickScope
      ) {
        return false
      }
      if (q) {
        const meta = s.itemId ? ITEM_META_BY_KEY.get(s.itemId) : undefined
        const hay = `${s.expeditionId} ${s.name} ${s.itemName ?? ''} ${meta?.short ?? ''} ${s.recommendedFleet ?? ''}`.toLowerCase()
        if (!hay.includes(q)) return false
      }
      return true
    })
    return [...list].sort((a, b) => {
      const av = sort.key === 'durationMinutes' ? a.source.durationMinutes : sort.key === 'actualTotal' ? a.source.actualTotal : a[sort.key]
      const bv = sort.key === 'durationMinutes' ? b.source.durationMinutes : sort.key === 'actualTotal' ? b.source.actualTotal : b[sort.key]
      const diff = Number(av) - Number(bv)
      return sort.desc ? -diff : diff
    })
  }, [rankedRows, chapterFilter, quickScope, search, sort])

  const squadSummary = useMemo(
    () => calcSquadScheduleSummary(squads, rowById, config.totalHours),
    [squads, rowById, config.totalHours],
  )

  const comparisonPlans = useMemo(() => {
    const buildSummary = (
      id: string,
      name: string,
      subtitle: string,
      preset: PlannerPresetId,
      planSquads: SquadSchedule,
      planOverrides: Record<string, ExpeditionBonusOverride>,
      isBuiltin: boolean,
    ) => {
      const cfg: PlannerGlobalConfig = {
        ...config,
        preset,
        baseGreatRate: getPresetBaseGreatRate(preset),
      }
      const rows = buildRankedExpeditionRows(hourly24.theory24h, cfg, planOverrides)
      const map = new Map(rows.map(r => [r.source.expeditionId, r]))
      return {
        id,
        name,
        subtitle,
        preset,
        squads: planSquads,
        overrides: planOverrides,
        isBuiltin,
        summary: calcSquadScheduleSummary(planSquads, map, cfg.totalHours),
      }
    }

    const currentEntry = buildSummary(
      '__current__',
      '当前规划中',
      PRESET_META.find(p => p.id === config.preset)?.label ?? '',
      config.preset,
      squads,
      mapOverrides,
      true,
    )

    const refEntries = reference.presetPlans.map(plan => {
      const padded: SquadSchedule = [
        plan.squads[0] ?? [{expeditionId: '', hours: config.totalHours}],
        plan.squads[1] ?? [{expeditionId: '', hours: config.totalHours}],
        plan.squads[2] ?? [{expeditionId: '', hours: config.totalHours}],
        plan.squads[3] ?? [{expeditionId: '', hours: config.totalHours}],
      ]
      return buildSummary(plan.id, plan.name, plan.description, plan.preset, padded, plan.mapOverrides ?? {}, true)
    })

    const userEntries = savedPlans.map(plan =>
      buildSummary(
        plan.id,
        plan.name,
        PRESET_META.find(p => p.id === plan.preset)?.label ?? '',
        plan.preset,
        plan.squads,
        plan.mapOverrides ?? {},
        false,
      ),
    )
    return [currentEntry, ...refEntries, ...userEntries]
  }, [config, hourly24.theory24h, mapOverrides, reference.presetPlans, savedPlans, squads])

  const comparisonMaxima = useMemo(() => {
    const maxOf = (getter: (item: (typeof comparisonPlans)[number]) => number) =>
      Math.max(0, ...comparisonPlans.map(getter))
    return {
      fuel: maxOf(p => p.summary.fuel),
      ammo: maxOf(p => p.summary.ammo),
      steel: maxOf(p => p.summary.steel),
      bauxite: maxOf(p => p.summary.bauxite),
      total: maxOf(p => p.summary.total),
      weightedTotal: maxOf(p => p.summary.weightedTotal),
      ship_blueprint: maxOf(p => p.summary.items.ship_blueprint),
      equipment_blueprint: maxOf(p => p.summary.items.equipment_blueprint),
      fast_build: maxOf(p => p.summary.items.fast_build),
      fast_repair: maxOf(p => p.summary.items.fast_repair),
      admiralExp: maxOf(p => p.summary.admiralExp),
      affection: maxOf(p => p.summary.affection),
    }
  }, [comparisonPlans])

  const applyPreset = (preset: PlannerPresetId) => {
    setConfig(prev => ({
      ...prev,
      preset,
      baseGreatRate: getPresetBaseGreatRate(preset),
    }))
  }

  const updateMapOverride = (expeditionId: string, patch: Partial<ExpeditionBonusOverride>) => {
    setMapOverrides(prev => {
      const next = {...(prev[expeditionId] ?? {}), ...patch}
      return {...prev, [expeditionId]: next}
    })
  }

  const clearMapOverride = (expeditionId: string) => {
    setMapOverrides(prev => {
      const next = {...prev}
      delete next[expeditionId]
      return next
    })
  }

  const updateSegment = (squadIdx: number, segIdx: number, patch: Partial<{expeditionId: string; hours: number}>) => {
    setSquads(prev => {
      const prevSeg = prev[squadIdx]?.[segIdx]
      if (!prevSeg) return prev
      const next: SquadSchedule = [
        [...prev[0]],
        [...prev[1]],
        [...prev[2]],
        [...prev[3]],
      ]
      const nextTeam = next[squadIdx]
      if (!nextTeam) return prev
      nextTeam[segIdx] = {...prevSeg, ...patch}
      return next
    })
  }

  const addSegment = (squadIdx: number) => {
    setSquads(prev => {
      const prevTeam = prev[squadIdx]
      if (!prevTeam || prevTeam.length >= 3) return prev
      const next: SquadSchedule = [
        [...prev[0]],
        [...prev[1]],
        [...prev[2]],
        [...prev[3]],
      ]
      const nextTeam = next[squadIdx]
      if (!nextTeam) return prev
      const usedHours = nextTeam.reduce((sum, seg) => sum + (seg.expeditionId ? seg.hours : 0), 0)
      const remain = Math.max(1, config.totalHours - usedHours)
      nextTeam.push({expeditionId: '', hours: remain})
      return next
    })
  }

  const removeSegment = (squadIdx: number, segIdx: number) => {
    setSquads(prev => {
      const prevTeam = prev[squadIdx]
      if (!prevTeam || prevTeam.length <= 1) return prev
      const next: SquadSchedule = [
        [...prev[0]],
        [...prev[1]],
        [...prev[2]],
        [...prev[3]],
      ]
      const nextTeam = next[squadIdx]
      if (!nextTeam) return prev
      nextTeam.splice(segIdx, 1)
      return next
    })
  }

  const loadReferencePlan = (plan: (typeof reference.presetPlans)[number]) => {
    const padded: SquadSchedule = [
      plan.squads[0]?.map(s => ({...s})) ?? [{expeditionId: '', hours: config.totalHours}],
      plan.squads[1]?.map(s => ({...s})) ?? [{expeditionId: '', hours: config.totalHours}],
      plan.squads[2]?.map(s => ({...s})) ?? [{expeditionId: '', hours: config.totalHours}],
      plan.squads[3]?.map(s => ({...s})) ?? [{expeditionId: '', hours: config.totalHours}],
    ]
    setConfig(prev => ({
      ...prev,
      preset: plan.preset,
      baseGreatRate: getPresetBaseGreatRate(plan.preset),
      totalHours: 24,
    }))
    setMapOverrides(plan.mapOverrides ?? {})
    setSquads(padded)
    notify(`已载入方案：${plan.name}`)
  }

  const handleSaveCurrentPlan = () => {
    const autoName = squads
      .map(team => team.filter(s => s.expeditionId).map(s => s.expeditionId).join('+'))
      .filter(Boolean)
      .join(' | ')
    const name = planNameInput.trim() || autoName || `自定义方案 ${savedPlans.length + 1}`
    const newPlan: SavedPlannerPlan = {
      id: `plan_${Date.now()}`,
      name,
      preset: config.preset,
      totalHours: config.totalHours,
      squads: [
        squads[0].map(s => ({...s})),
        squads[1].map(s => ({...s})),
        squads[2].map(s => ({...s})),
        squads[3].map(s => ({...s})),
      ],
      mapOverrides: {...mapOverrides},
      createdAt: new Date().toISOString(),
    }
    setSavedPlans(prev => [newPlan, ...prev].slice(0, 12))
    setPlanNameInput('')
    notify(`已保存对比方案：${name}`)
  }

  const exportRankingCsv = () => {
    if (filteredRows.length === 0) return
    const header = [
      '远征编号', '远征名称', '单次耗时(h)', '总时长次数', '资源倍率', '大成功率(%)',
      '单次普通合计', '单次大成合计', '期望油', '期望弹', '期望钢', '期望铝', '期望总资源', '总资源排名',
      '加权总资源', '加权排名', '掉落道具', '大成掉落数', '期望道具数', '非大成掉落说明',
      '期望提督经验', '期望舰队好感', '推荐编队', '近24h实测次数', '近24h实测总资源',
    ]
    const rows = filteredRows.map(r => [
      r.source.expeditionId,
      r.source.name,
      Number((r.source.durationMinutes / 60).toFixed(2)),
      Number(r.runs.toFixed(2)),
      Number(r.resourceRate.toFixed(3)),
      Math.round(r.greatRate * 100),
      r.normalTotal,
      r.greatTotal,
      Number(r.expectedFuel.toFixed(2)),
      Number(r.expectedAmmo.toFixed(2)),
      Number(r.expectedSteel.toFixed(2)),
      Number(r.expectedBauxite.toFixed(2)),
      Number(r.expectedTotal.toFixed(2)),
      r.rankTotal,
      Number(r.weightedTotal.toFixed(2)),
      r.rankWeighted,
      r.source.itemName || '无',
      r.source.greatItemCount ?? 0,
      Number(r.expectedItems.toFixed(2)),
      r.source.normalItemDropNote || '',
      Number(r.expectedAdmiralExp.toFixed(2)),
      Number(r.expectedAffection.toFixed(2)),
      r.source.recommendedFleet || '',
      r.source.actualCount,
      r.source.actualTotal,
    ])
    const csv = '\uFEFF' + [header, ...rows].map(line => line.map(cell => `"${String(cell).replace(/"/g, '""')}"`).join(',')).join('\n')
    const blob = new Blob([csv], {type: 'text/csv;charset=utf-8'})
    const url = URL.createObjectURL(blob)
    const link = document.createElement('a')
    link.href = url
    link.download = `warship-expedition-planner-${instance}.csv`
    link.click()
    URL.revokeObjectURL(url)
  }

  const toggleSort = (key: RankSortKey) => {
    setSort(prev => (prev.key === key ? {key, desc: !prev.desc} : {key, desc: true}))
  }

  const customMapCount = Object.keys(mapOverrides).length

  return (
    <div className="ws-planner-wrap">
      <section className="panel ws-planner-bar">
        <div className="ws-table-toolbar">
          <div style={{display: 'flex', alignItems: 'center', gap: 8, flexWrap: 'wrap'}}>
            <h2>远征计算器与加权排行</h2>
            <span className="ws-badge-normal">{reference.version}</span>
            {customMapCount > 0 && (
              <span className="ws-badge-calibrated">单图已微调 {customMapCount} 项</span>
            )}
          </div>
          <div className="ws-filter-pills" role="tablist" aria-label="规划子视图">
            <button type="button" role="tab" aria-selected={subTab === 'ranking'} className={subTab === 'ranking' ? 'is-active' : ''} onClick={() => setSubTab('ranking')}>
              加权排名全表
            </button>
            <button type="button" role="tab" aria-selected={subTab === 'schedule'} className={subTab === 'schedule' ? 'is-active' : ''} onClick={() => setSubTab('schedule')}>
              4 队日夜规划与对比
            </button>
            <button type="button" role="tab" aria-selected={subTab === 'reference'} className={subTab === 'reference' ? 'is-active' : ''} onClick={() => setSubTab('reference')}>
              加成速查与路线思路
            </button>
          </div>
        </div>

        <div className="ws-planner-controls">
          <div className="ws-preset-row">
            <span className="ws-ctrl-label">计算预设：</span>
            {PRESET_META.map(preset => (
              <Button
                key={preset.id}
                type="button"
                size="sm"
                variant={config.preset === preset.id ? 'default' : 'outline'}
                title={preset.hint}
                onClick={() => applyPreset(preset.id)}
              >
                {preset.label}
              </Button>
            ))}
            {customMapCount > 0 && (
              <Button type="button" size="sm" variant="ghost" onClick={() => setMapOverrides({})}>
                <RotateCcw size={13}/>
                <span>还原单图微调</span>
              </Button>
            )}
          </div>

          <div className="ws-params-grid">
            <label className="ws-param-item">
              <span>总时长 (h)</span>
              <input
                className="ws-input-mini"
                type="number"
                min="1"
                max="720"
                step="1"
                value={config.totalHours}
                onChange={e => {
                  const val = Number(e.target.value)
                  if (Number.isFinite(val) && val > 0 && val <= 720) {
                    setConfig(prev => ({...prev, totalHours: val}))
                  }
                }}
              />
            </label>
            <label className="ws-param-item">
              <span>基础大成 (%)</span>
              <input
                className="ws-input-mini"
                type="number"
                min="0"
                max="100"
                step="1"
                value={Math.round(config.baseGreatRate * 100)}
                onChange={e => {
                  const val = Number(e.target.value)
                  if (Number.isFinite(val) && val >= 0 && val <= 100) {
                    setConfig(prev => ({...prev, baseGreatRate: val / 100}))
                  }
                }}
              />
            </label>
            <label className="ws-param-item">
              <span>收菜延误 (分)</span>
              <input
                className="ws-input-mini"
                type="number"
                min="0"
                max="180"
                step="1"
                value={config.delayMinutes}
                onChange={e => {
                  const val = Number(e.target.value)
                  if (Number.isFinite(val) && val >= 0 && val <= 180) {
                    setConfig(prev => ({...prev, delayMinutes: val}))
                  }
                }}
              />
            </label>
            <div className="ws-weights-group">
              <span className="ws-ctrl-label">资源权重：</span>
              {RESOURCE_SERIES_META.map(meta => (
                <label key={meta.key} className="ws-param-item">
                  <span className="ws-dot" style={{background: meta.color}}/>
                  <span>{meta.label}</span>
                  <input
                    className="ws-input-mini ws-input-weight"
                    aria-label={`${meta.label}权重`}
                    type="number"
                    min="0"
                    max="10"
                    step="0.1"
                    value={config.weights[meta.key]}
                    onChange={e => {
                      const val = Number(e.target.value)
                      if (Number.isFinite(val) && val >= 0 && val <= 10) {
                        setConfig(prev => ({
                          ...prev,
                          weights: {...prev.weights, [meta.key]: val},
                        }))
                      }
                    }}
                  />
                </label>
              ))}
              <Button
                type="button"
                size="sm"
                variant="ghost"
                onClick={() => setConfig(prev => ({...prev, weights: {...DEFAULT_WEIGHTS}}))}
              >
                NGA权重
              </Button>
              <Button
                type="button"
                size="sm"
                variant="ghost"
                onClick={() => setConfig(prev => ({...prev, weights: {fuel: 1, ammo: 1, steel: 1, bauxite: 1}}))}
              >
                等权 1:1:1:1
              </Button>
            </div>
          </div>
        </div>
      </section>

      {subTab === 'ranking' && (
        <section className="panel ws-table-panel">
          <div className="ws-table-toolbar">
            <h2>全 37 图远征加权排名（{config.totalHours}h 期望 · 红色标注前 6 与必带条件）</h2>
            <div className="ws-table-filters">
              <div className="ws-filter-pills" role="group" aria-label="快速道具筛选">
                {[
                  {id: 'all', label: '全部'},
                  {id: 'actual', label: '仅实测'},
                  {id: 'fast_repair', label: '产快修'},
                  {id: 'fast_build', label: '产快建'},
                  {id: 'ship_blueprint', label: '产船图'},
                  {id: 'equipment_blueprint', label: '产装图'},
                ].map(item => (
                  <button
                    key={item.id}
                    type="button"
                    className={quickScope === item.id ? 'is-active' : ''}
                    onClick={() => setQuickScope(item.id as QuickScope)}
                  >
                    {item.label}
                  </button>
                ))}
              </div>
              <Select aria-label="按章节筛选" value={chapterFilter} onChange={e => setChapterFilter(e.target.value)}>
                <option value="">全部章节</option>
                {Array.from({length: 10}, (_, i) => i + 1).map(ch => <option key={ch} value={String(ch)}>第 {ch} 章</option>)}
              </Select>
              <input
                className="ws-search-input"
                type="search"
                placeholder="搜索编号、名称、道具或舰种…"
                value={search}
                onChange={e => setSearch(e.target.value)}
              />
              <Button type="button" variant="outline" size="sm" onClick={exportRankingCsv} disabled={filteredRows.length === 0}>
                <Download size={14}/>
                <span>导出排名 CSV</span>
              </Button>
            </div>
          </div>

          <div className="ws-table-wrap">
            <table className="ws-table ws-planner-table">
              <thead>
                <tr>
                  <th>远征</th>
                  <th className="num"><button type="button" className="ws-sort-btn" onClick={() => toggleSort('durationMinutes')}>时长/次 <ArrowDownUp size={12}/></button></th>
                  <th className="num">倍率 / 大成</th>
                  <th className="num"><button type="button" className="ws-sort-btn" onClick={() => toggleSort('expectedFuel')}>期望油 <ArrowDownUp size={12}/></button></th>
                  <th className="num"><button type="button" className="ws-sort-btn" onClick={() => toggleSort('expectedAmmo')}>期望弹 <ArrowDownUp size={12}/></button></th>
                  <th className="num"><button type="button" className="ws-sort-btn" onClick={() => toggleSort('expectedSteel')}>期望钢 <ArrowDownUp size={12}/></button></th>
                  <th className="num"><button type="button" className="ws-sort-btn" onClick={() => toggleSort('expectedBauxite')}>期望铝 <ArrowDownUp size={12}/></button></th>
                  <th className="num"><button type="button" className="ws-sort-btn" onClick={() => toggleSort('expectedTotal')}>期望总资源 <ArrowDownUp size={12}/></button></th>
                  <th className="num"><button type="button" className="ws-sort-btn" onClick={() => toggleSort('weightedTotal')}>加权总资源(名次) <ArrowDownUp size={12}/></button></th>
                  <th className="num"><button type="button" className="ws-sort-btn" onClick={() => toggleSort('expectedItems')}>期望道具 <ArrowDownUp size={12}/></button></th>
                  <th className="num"><button type="button" className="ws-sort-btn" onClick={() => toggleSort('expectedAdmiralExp')}>提督经验 <ArrowDownUp size={12}/></button></th>
                  <th className="num"><button type="button" className="ws-sort-btn" onClick={() => toggleSort('expectedAffection')}>舰队好感 <ArrowDownUp size={12}/></button></th>
                  <th>带路与推荐编队</th>
                  <th className="num"><button type="button" className="ws-sort-btn" onClick={() => toggleSort('actualTotal')}>近24h实测 <ArrowDownUp size={12}/></button></th>
                </tr>
              </thead>
              <tbody>
                {filteredRows.map(row => {
                  const s = row.source
                  const isExpanded = expandedRow === s.expeditionId
                  const itemMeta = s.itemId ? ITEM_META_BY_KEY.get(s.itemId) : undefined
                  return (
                    <Fragment key={s.expeditionId}>
                      <tr className={isExpanded ? 'is-selected' : ''}>
                        <td>
                          <div style={{display: 'flex', alignItems: 'center', gap: 6}}>
                            <button
                              type="button"
                              className="ws-row-expand-btn"
                              aria-label={`微调 ${s.expeditionId} 加成`}
                              aria-expanded={isExpanded}
                              onClick={() => setExpandedRow(prev => (prev === s.expeditionId ? null : s.expeditionId))}
                            >
                              <SlidersHorizontal size={12}/>
                            </button>
                            <span>{s.expeditionId} {s.name}</span>
                            {row.bonuses.isCustom && <span className="ws-badge-custom">已改</span>}
                          </div>
                        </td>
                        <td className="num">{formatHoursLabel(s.durationMinutes)} / {Number(row.runs.toFixed(1))}次</td>
                        <td className="num">{row.resourceRate.toFixed(2)}× / {formatPct(row.greatRate)}</td>
                        <td className="num">{row.expectedFuel > 0 ? formatNum(row.expectedFuel, 0) : '0'}</td>
                        <td className="num">{row.expectedAmmo > 0 ? formatNum(row.expectedAmmo, 0) : '0'}</td>
                        <td className="num">{row.expectedSteel > 0 ? formatNum(row.expectedSteel, 0) : '0'}</td>
                        <td className="num">{row.expectedBauxite > 0 ? formatNum(row.expectedBauxite, 0) : '0'}</td>
                        <td className="num">
                          <span className={row.rankTotal <= 6 ? 'ws-rank-top6' : ''}>
                            <strong>{formatNum(row.expectedTotal, 0)}</strong>
                          </span>
                        </td>
                        <td className="num">
                          <span className={row.rankWeighted <= 6 ? 'ws-rank-top6' : ''}>
                            <strong>{formatNum(row.weightedTotal, 0)}</strong>
                            <span className="ws-rank-num"> #{row.rankWeighted}</span>
                          </span>
                        </td>
                        <td className="num" title={s.normalItemDropNote ? `大成×${s.greatItemCount ?? 0} · 非大成：${s.normalItemDropNote}` : `大成×${s.greatItemCount ?? 0}`}>
                          {s.itemId ? (
                            <span className="ws-item-inline">
                              <span
                                className="ws-item-badge"
                                style={{
                                  borderColor: `${itemMeta?.color ?? '#64748b'}40`,
                                  background: `${itemMeta?.color ?? '#64748b'}16`,
                                  color: itemMeta?.color ?? '#64748b',
                                }}
                              >
                                {itemMeta?.short ?? s.itemName}
                              </span>
                              <strong>{row.expectedItems.toFixed(2)}</strong>
                            </span>
                          ) : <span className="ws-item-empty">—</span>}
                        </td>
                        <td className="num">{formatNum(row.expectedAdmiralExp, 0)}</td>
                        <td className="num">{row.expectedAffection.toFixed(2)}</td>
                        <td><FleetSegmentsBadges source={s} preset={config.preset}/></td>
                        <td className="num">
                          {s.actualCount > 0 ? (
                            <span title={`近24h ${s.actualCount} 次`}>
                              +{s.actualTotal.toLocaleString()} ({s.actualCount}次)
                            </span>
                          ) : '—'}
                        </td>
                      </tr>
                      {isExpanded && (
                        <tr className="ws-expand-detail-row">
                          <td colSpan={14}>
                            <div className="ws-map-override-panel">
                              <div className="ws-map-override-inputs">
                                <label className="ws-param-item">
                                  <span>工程局 (%)</span>
                                  <input
                                    className="ws-input-mini"
                                    type="number"
                                    min="0"
                                    max="100"
                                    step="5"
                                    value={Math.round(row.bonuses.engineering * 100)}
                                    onChange={e => updateMapOverride(s.expeditionId, {engineering: Math.max(0, Number(e.target.value) || 0) / 100})}
                                  />
                                </label>
                                <label className="ws-param-item">
                                  <span>天龙 (%)</span>
                                  <input
                                    className="ws-input-mini"
                                    type="number"
                                    min="0"
                                    max="50"
                                    step="1"
                                    value={Math.round(row.bonuses.tenryuu * 100)}
                                    onChange={e => updateMapOverride(s.expeditionId, {tenryuu: Math.max(0, Number(e.target.value) || 0) / 100})}
                                  />
                                </label>
                                <label className="ws-param-item">
                                  <span>龙田/CNT (%)</span>
                                  <input
                                    className="ws-input-mini"
                                    type="number"
                                    min="0"
                                    max="50"
                                    step="1"
                                    value={Math.round(row.bonuses.tatsutaCnt * 100)}
                                    onChange={e => updateMapOverride(s.expeditionId, {tatsutaCnt: Math.max(0, Number(e.target.value) || 0) / 100})}
                                  />
                                </label>
                                <label className="ws-param-item">
                                  <span>贝亚恩 (%)</span>
                                  <input
                                    className="ws-input-mini"
                                    type="number"
                                    min="0"
                                    max="50"
                                    step="1"
                                    value={Math.round(row.bonuses.bearn * 100)}
                                    onChange={e => updateMapOverride(s.expeditionId, {bearn: Math.max(0, Number(e.target.value) || 0) / 100})}
                                  />
                                </label>
                                <label className="ws-param-item">
                                  <span>远征装备 (%)</span>
                                  <input
                                    className="ws-input-mini"
                                    type="number"
                                    min="0"
                                    max="60"
                                    step="5"
                                    value={Math.round(row.bonuses.equip * 100)}
                                    onChange={e => updateMapOverride(s.expeditionId, {equip: Math.max(0, Number(e.target.value) || 0) / 100})}
                                  />
                                </label>
                                <label className="ws-param-item">
                                  <span>延误 (分)</span>
                                  <input
                                    className="ws-input-mini"
                                    type="number"
                                    min="0"
                                    max="180"
                                    step="1"
                                    value={row.bonuses.delayMinutes}
                                    onChange={e => updateMapOverride(s.expeditionId, {delayMinutes: Math.max(0, Number(e.target.value) || 0)})}
                                  />
                                </label>
                                {row.bonuses.isCustom && (
                                  <Button type="button" size="sm" variant="ghost" onClick={() => clearMapOverride(s.expeditionId)}>
                                    恢复预设
                                  </Button>
                                )}
                              </div>
                              <div className="ws-map-override-meta">
                                <span>旗舰等级要求：<strong>Lv.{s.flagshipLevel ?? 1}</strong></span>
                                <span>单次普通：油 {row.normalFuel} / 弹 {row.normalAmmo} / 钢 {row.normalSteel} / 铝 {row.normalBauxite}（合计 {row.normalTotal}）</span>
                                <span>单次大成：油 {row.greatFuel} / 弹 {row.greatAmmo} / 钢 {row.greatSteel} / 铝 {row.greatBauxite}（合计 {row.greatTotal}）</span>
                                {s.itemId && (
                                  <span>道具大成掉落：{s.greatItemCount ?? 0} 个 · 非大成：{s.normalItemDropNote || '无数据'}</span>
                                )}
                              </div>
                            </div>
                          </td>
                        </tr>
                      )}
                    </Fragment>
                  )
                })}
              </tbody>
            </table>
          </div>
        </section>
      )}

      {subTab === 'schedule' && (
        <>
          <section className="panel ws-squad-panel">
            <div className="ws-table-toolbar">
              <h2>4 队日夜分段规划（总时长 {config.totalHours}h · 每队最多 3 段）</h2>
              <div className="ws-table-filters">
                <Button
                  type="button"
                  size="sm"
                  variant="outline"
                  disabled={(hourly24.activeExpeditions?.expeditionIds?.length ?? 0) === 0}
                  onClick={() => setSquads(squadsFromIds(hourly24.activeExpeditions.expeditionIds, config.totalHours))}
                >
                  代入当前在跑舰队
                </Button>
                <Button
                  type="button"
                  size="sm"
                  variant="outline"
                  disabled={hourly24.actual24h.length === 0}
                  onClick={() => setSquads(squadsFromIds(hourly24.actual24h.slice(0, 4).map(a => a.expeditionId), config.totalHours))}
                >
                  代入近 24h 实测
                </Button>
                <Button type="button" size="sm" variant="ghost" onClick={() => setSquads(createEmptySquads(config.totalHours))}>
                  清空
                </Button>
              </div>
            </div>

            <div className="ws-preset-row">
              <span className="ws-ctrl-label">NGA 经典方案：</span>
              {reference.presetPlans.map(plan => (
                <Button
                  key={plan.id}
                  type="button"
                  size="sm"
                  variant="outline"
                  title={plan.description}
                  onClick={() => loadReferencePlan(plan)}
                >
                  {plan.name}
                </Button>
              ))}
            </div>

            <div className="ws-schedule-grid">
              {squads.map((segments, squadIdx) => {
                const usedHours = squadSummary.perSquadHours[squadIdx] ?? 0
                const hoursMatched = usedHours === 0 || Math.abs(usedHours - config.totalHours) < 1e-4
                return (
                  <div key={squadIdx} className="ws-schedule-card">
                    <div className="ws-schedule-card-head">
                      <strong>第 {squadIdx + 5} 远征队（队伍 {squadIdx + 1}）</strong>
                      <span className={hoursMatched ? 'ws-check-ok' : 'ws-check-warn'}>
                        {usedHours === 0 ? '未分配' : hoursMatched ? `${usedHours}h / 已满` : `${usedHours}h ≠ ${config.totalHours}h`}
                      </span>
                    </div>
                    <div className="ws-schedule-segments">
                      {segments.map((seg, segIdx) => {
                        const row = seg.expeditionId ? rowById.get(seg.expeditionId) : undefined
                        const status = checkSegmentDuration(row?.source.durationMinutes, seg.hours, config.totalHours)
                        return (
                          <div key={segIdx} className="ws-segment-row">
                            <Select
                              aria-label={`队伍 ${squadIdx + 1} 时段 ${segIdx + 1} 远征`}
                              value={seg.expeditionId}
                              onChange={e => updateSegment(squadIdx, segIdx, {expeditionId: e.target.value})}
                            >
                              <option value="">0（不跑）</option>
                              {orderedCatalogIds.map(opt => (
                                <option key={opt.expeditionId} value={opt.expeditionId}>
                                  {opt.expeditionId} {opt.name} ({formatHoursLabel(opt.durationMinutes)})
                                </option>
                              ))}
                            </Select>
                            <input
                              className="ws-input-mini"
                              aria-label={`队伍 ${squadIdx + 1} 时段 ${segIdx + 1} 时长`}
                              type="number"
                              min="0"
                              max={config.totalHours}
                              step="0.25"
                              value={seg.hours}
                              onChange={e => updateSegment(squadIdx, segIdx, {hours: Math.max(0, Number(e.target.value) || 0)})}
                            />
                            <span className="ws-seg-unit">h</span>
                            <span className={status === 'invalid_multiple' ? 'ws-check-warn' : 'ws-check-ok'}>
                              {status === 'empty'
                                ? '—'
                                : status === 'invalid_multiple'
                                  ? '非整数倍'
                                  : status === 'ok_24h'
                                    ? '24h/正确'
                                    : '整倍'}
                            </span>
                            {segments.length > 1 && (
                              <button
                                type="button"
                                className="ws-seg-remove"
                                aria-label={`移除队伍 ${squadIdx + 1} 时段 ${segIdx + 1}`}
                                onClick={() => removeSegment(squadIdx, segIdx)}
                              >
                                ×
                              </button>
                            )}
                          </div>
                        )
                      })}
                    </div>
                    {segments.length < 3 && (
                      <Button type="button" size="sm" variant="ghost" onClick={() => addSegment(squadIdx)}>
                        + 添加日夜切换时段
                      </Button>
                    )}
                  </div>
                )
              })}
            </div>

            <div className="ws-summary-strip">
              <div className="ws-summary-card">
                <div className="ws-summary-title">
                  <span>当前 4 队组合预计收益（{config.totalHours}h）</span>
                  <span>加权合计 {formatNum(squadSummary.weightedTotal, 0)}</span>
                </div>
                <div className="ws-summary-total">+{formatNum(squadSummary.total, 2)}</div>
                <div className="ws-resource-pills">
                  <span className="ws-pill"><span className="ws-dot" style={{background: '#22c55e'}}/>油 <strong>{formatNum(squadSummary.fuel, 2)}</strong></span>
                  <span className="ws-pill"><span className="ws-dot" style={{background: '#eab308'}}/>弹 <strong>{formatNum(squadSummary.ammo, 2)}</strong></span>
                  <span className="ws-pill"><span className="ws-dot" style={{background: '#64748b'}}/>钢 <strong>{formatNum(squadSummary.steel, 2)}</strong></span>
                  <span className="ws-pill"><span className="ws-dot" style={{background: '#f97316'}}/>铝 <strong>{formatNum(squadSummary.bauxite, 2)}</strong></span>
                </div>
              </div>
              <div className="ws-summary-card">
                <div className="ws-summary-title">
                  <span>期望道具、提督经验与舰队好感</span>
                  <span>经验 {formatNum(squadSummary.admiralExp, 0)} · 好感 {squadSummary.affection.toFixed(2)}</span>
                </div>
                <div className="ws-item-pills">
                  <span className="ws-item-badge" style={{color: '#3b82f6', borderColor: '#3b82f640', background: '#3b82f616'}}>
                    船图 <strong>{squadSummary.items.ship_blueprint.toFixed(2)}</strong>
                  </span>
                  <span className="ws-item-badge" style={{color: '#8b5cf6', borderColor: '#8b5cf640', background: '#8b5cf616'}}>
                    装图 <strong>{squadSummary.items.equipment_blueprint.toFixed(2)}</strong>
                  </span>
                  <span className="ws-item-badge" style={{color: '#ef4444', borderColor: '#ef444440', background: '#ef444416'}}>
                    快建 <strong>{squadSummary.items.fast_build.toFixed(2)}</strong>
                  </span>
                  <span className="ws-item-badge" style={{color: '#10b981', borderColor: '#10b98140', background: '#10b98116'}}>
                    快修 <strong>{squadSummary.items.fast_repair.toFixed(2)}</strong>
                  </span>
                </div>
              </div>
              <div className="ws-summary-card">
                <div className="ws-summary-title">
                  <span>所选远征近 24h 实测收益</span>
                  <span>{squadSummary.actualMatched.count} 次收取</span>
                </div>
                <div className="ws-summary-total">+{squadSummary.actualMatched.total.toLocaleString()}</div>
                <div className="ws-resource-pills">
                  <span>油 +{squadSummary.actualMatched.fuel.toLocaleString()}</span>
                  <span>弹 +{squadSummary.actualMatched.ammo.toLocaleString()}</span>
                  <span>钢 +{squadSummary.actualMatched.steel.toLocaleString()}</span>
                  <span>铝 +{squadSummary.actualMatched.bauxite.toLocaleString()}</span>
                </div>
              </div>
            </div>

            <div className="ws-save-plan-bar">
              <input
                className="ws-search-input"
                type="text"
                placeholder="给当前 4 队方案命名（留空自动生成）"
                value={planNameInput}
                onChange={e => setPlanNameInput(e.target.value)}
              />
              <Button type="button" size="sm" onClick={handleSaveCurrentPlan}>
                <BookmarkPlus size={14}/>
                <span>保存为对比方案</span>
              </Button>
            </div>
          </section>

          <section className="panel ws-table-panel">
            <div className="ws-table-toolbar">
              <h2>多方案收益并列对比（红色/加粗为同项最高）</h2>
              <span style={{fontSize: 12, color: 'var(--muted)'}}>包含当前规划、3 套 NGA 经典方案及已保存方案</span>
            </div>
            <div className="ws-table-wrap">
              <table className="ws-table">
                <thead>
                  <tr>
                    <th>方案名称</th>
                    <th className="num">油料</th>
                    <th className="num">弹药</th>
                    <th className="num">钢材</th>
                    <th className="num">铝材</th>
                    <th className="num">资源合计</th>
                    <th className="num">加权合计</th>
                    <th className="num">船图</th>
                    <th className="num">装图</th>
                    <th className="num">快建</th>
                    <th className="num">快修</th>
                    <th className="num">提督经验</th>
                    <th className="num">好感</th>
                    <th>操作</th>
                  </tr>
                </thead>
                <tbody>
                  {comparisonPlans.map(plan => {
                    const s = plan.summary
                    const isBest = (val: number, maxVal: number) => maxVal > 0 && Math.abs(val - maxVal) < 0.05
                    return (
                      <tr key={plan.id} className={plan.id === '__current__' ? 'is-selected' : ''}>
                        <td>
                          <div><strong>{plan.name}</strong></div>
                          <div style={{fontSize: 11, color: 'var(--muted)'}}>{plan.subtitle}</div>
                        </td>
                        <td className={`num ${isBest(s.fuel, comparisonMaxima.fuel) ? 'ws-rank-top6' : ''}`}>{formatNum(s.fuel, 1)}</td>
                        <td className={`num ${isBest(s.ammo, comparisonMaxima.ammo) ? 'ws-rank-top6' : ''}`}>{formatNum(s.ammo, 1)}</td>
                        <td className={`num ${isBest(s.steel, comparisonMaxima.steel) ? 'ws-rank-top6' : ''}`}>{formatNum(s.steel, 1)}</td>
                        <td className={`num ${isBest(s.bauxite, comparisonMaxima.bauxite) ? 'ws-rank-top6' : ''}`}>{formatNum(s.bauxite, 1)}</td>
                        <td className={`num ${isBest(s.total, comparisonMaxima.total) ? 'ws-rank-top6' : ''}`}><strong>{formatNum(s.total, 1)}</strong></td>
                        <td className={`num ${isBest(s.weightedTotal, comparisonMaxima.weightedTotal) ? 'ws-rank-top6' : ''}`}><strong>{formatNum(s.weightedTotal, 1)}</strong></td>
                        <td className={`num ${isBest(s.items.ship_blueprint, comparisonMaxima.ship_blueprint) ? 'ws-rank-top6' : ''}`}>{s.items.ship_blueprint.toFixed(2)}</td>
                        <td className={`num ${isBest(s.items.equipment_blueprint, comparisonMaxima.equipment_blueprint) ? 'ws-rank-top6' : ''}`}>{s.items.equipment_blueprint.toFixed(2)}</td>
                        <td className={`num ${isBest(s.items.fast_build, comparisonMaxima.fast_build) ? 'ws-rank-top6' : ''}`}>{s.items.fast_build.toFixed(2)}</td>
                        <td className={`num ${isBest(s.items.fast_repair, comparisonMaxima.fast_repair) ? 'ws-rank-top6' : ''}`}>{s.items.fast_repair.toFixed(2)}</td>
                        <td className={`num ${isBest(s.admiralExp, comparisonMaxima.admiralExp) ? 'ws-rank-top6' : ''}`}>{formatNum(s.admiralExp, 0)}</td>
                        <td className={`num ${isBest(s.affection, comparisonMaxima.affection) ? 'ws-rank-top6' : ''}`}>{s.affection.toFixed(2)}</td>
                        <td>
                          {plan.id !== '__current__' && (
                            <div style={{display: 'flex', gap: 4}}>
                              <Button
                                type="button"
                                size="sm"
                                variant="outline"
                                onClick={() => {
                                  setConfig(prev => ({
                                    ...prev,
                                    preset: plan.preset,
                                    baseGreatRate: getPresetBaseGreatRate(plan.preset),
                                  }))
                                  setMapOverrides(plan.overrides)
                                  setSquads(plan.squads.map(team => team.map(seg => ({...seg}))) as SquadSchedule)
                                  notify(`已载入方案：${plan.name}`)
                                }}
                              >
                                载入
                              </Button>
                              {!plan.isBuiltin && (
                                <Button
                                  type="button"
                                  size="sm"
                                  variant="ghost"
                                  aria-label={`删除方案 ${plan.name}`}
                                  onClick={() => setSavedPlans(prev => prev.filter(item => item.id !== plan.id))}
                                >
                                  <Trash2 size={13}/>
                                </Button>
                              )}
                            </div>
                          )}
                        </td>
                      </tr>
                    )
                  })}
                </tbody>
              </table>
            </div>
          </section>
        </>
      )}

      {subTab === 'reference' && (
        <div className="ws-ref-grid">
          <section className="panel ws-table-panel">
            <div className="ws-table-toolbar">
              <h2>舰队远征技能 & 远征装备加成</h2>
              <span style={{fontSize: 12, color: 'var(--muted)'}}>{reference.sourceNote}</span>
            </div>
            <div className="ws-table-wrap">
              <table className="ws-table">
                <thead>
                  <tr><th>舰娘</th><th>工程局分类</th><th>远征技能效果</th><th>改造要求</th></tr>
                </thead>
                <tbody>
                  {reference.shipSkills.map(item => (
                    <tr key={item.name}>
                      <td><strong>{item.name}</strong></td>
                      <td>{item.engineering}</td>
                      <td>{item.effect}</td>
                      <td>{item.unlock}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
            <div className="ws-table-wrap">
              <table className="ws-table">
                <thead>
                  <tr><th>远征装备</th><th>资源加成</th><th>获取方式</th></tr>
                </thead>
                <tbody>
                  {reference.equipBonuses.map(item => (
                    <tr key={item.name}>
                      <td><strong>{item.name}</strong></td>
                      <td>{item.bonus}</td>
                      <td>{item.source}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
            <div style={{fontSize: 12, color: 'var(--muted)'}}>{reference.equipSummaryNote}</div>
          </section>

          <section className="panel ws-table-panel">
            <div className="ws-table-toolbar">
              <h2>工程局远征收益加成表</h2>
            </div>
            <div className="ws-table-wrap">
              <table className="ws-table">
                <thead>
                  <tr><th>舰种</th><th>更新前</th><th>更新后上限</th><th>说明</th></tr>
                </thead>
                <tbody>
                  {reference.engineeringBonuses.map(item => (
                    <tr key={item.shipType}>
                      <td><strong>{item.shipType}</strong></td>
                      <td>{item.before}</td>
                      <td><strong>{item.after}</strong></td>
                      <td style={{whiteSpace: 'normal'}}>{item.note || '—'}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </section>

          <section className="panel ws-table-panel ws-ref-full">
            <div className="ws-table-toolbar">
              <h2>编队优先级、公式说明与路线思路</h2>
            </div>
            <div className="ws-ref-notes">
              <p><strong>远征编队优先级（注①）：</strong>{reference.fleetPriorityNote}</p>
              <div>
                <strong>精确计算机制：</strong>
                <ul>
                  {reference.formulaNotes.map((line, i) => <li key={i}>{line}</li>)}
                </ul>
              </div>
              <div>
                <strong>作者推荐路线思路：</strong>
                <ul>
                  {reference.strategyNotes.map((line, i) => <li key={i}>{line}</li>)}
                </ul>
              </div>
            </div>
            <div>
              <Button type="button" size="sm" variant="outline" onClick={() => setShowCampaignCores(v => !v)}>
                {showCampaignCores ? <ChevronUp size={14}/> : <ChevronDown size={14}/>}
                <span>{showCampaignCores ? '收起战役核心概率加成表' : '展开战役核心概率加成表（工程局附表）'}</span>
              </Button>
              {showCampaignCores && (
                <div className="ws-table-wrap" style={{marginTop: 10}}>
                  <table className="ws-table">
                    <thead>
                      <tr><th>战役</th><th>简单基础</th><th>困难基础</th><th>简单合计</th><th>困难合计</th><th>工程局加成明细</th></tr>
                    </thead>
                    <tbody>
                      {reference.campaignCores.map(row => (
                        <tr key={row.campaign}>
                          <td><strong>{row.campaign}</strong></td>
                          <td>{row.simpleBase}</td>
                          <td>{row.hardBase}</td>
                          <td>{row.simpleTotal}</td>
                          <td>{row.hardTotal}</td>
                          <td style={{whiteSpace: 'normal'}}>{row.detail}</td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              )}
            </div>
          </section>
        </div>
      )}
    </div>
  )
}
