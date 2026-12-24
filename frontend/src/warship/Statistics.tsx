import { useCallback, useEffect, useMemo, useState } from 'react'
import { useParams } from 'react-router-dom'
import { ArrowDownUp, Crosshair, Download, RefreshCw } from 'lucide-react'
import { api } from '../api/client'
import { useApp } from '../app/context'
import type {
  WarshipExpedition24hActual,
  WarshipExpedition24hTheory,
  WarshipResourceTotals,
  WarshipStatsExpedition24h,
  WarshipStatsExpeditions,
  WarshipStatsOverview,
} from '../api/types'
import { ResourceCards } from '../components/ResourceCards'
import { warshipResourceKeys } from '../components/resource-cards/icons'
import { Select } from '../components/FormControls'
import { ErrorBox, Loading, PageTitle } from '../components/ui'
import { Button } from '../components/ui/button'
import {
  DailyExpeditionChart,
  ExpeditionShareChart,
  formatItemCountsText,
  getItemEntries,
  Hourly24ExpeditionChart,
  ITEM_META,
  RESOURCE_SERIES_META,
  ResourceTrendChart,
} from './StatisticsCharts'
import { ExpeditionPlanner } from './ExpeditionPlanner'
import './statistics.css'

type StatsTab = 'trend' | 'expeditions' | 'hourly24' | 'planner'
type ActualSortKey = 'total' | 'count' | 'fuel' | 'ammo' | 'steel' | 'bauxite' | 'avgTotal'
type TheorySortKey =
  | 'dailyTotal'
  | 'dailyFuel'
  | 'dailyAmmo'
  | 'dailySteel'
  | 'dailyBauxite'
  | 'durationMinutes'
  | 'actualCount'
  | 'actualTotal'
  | 'actualItemCount'
  | 'achievementRate'
  | 'observed24hEstimate'
type Scope24h = 'all' | 'actual' | 'selected'

const SQUAD_STORAGE_KEY = 'warship.stats.squad24h'

const DAY_OPTIONS = [
  {value: 7, label: '最近 7 天'},
  {value: 30, label: '最近 30 天'},
  {value: 90, label: '最近 90 天'},
  {value: 3650, label: '全部记录'},
]

const PAGE_SIZE = 25

function formatLocalTime(iso: string) {
  const date = new Date(iso)
  if (Number.isNaN(date.getTime())) return iso
  const pad = (n: number) => String(n).padStart(2, '0')
  return `${date.getFullYear()}-${pad(date.getMonth() + 1)}-${pad(date.getDate())} ${pad(date.getHours())}:${pad(date.getMinutes())}:${pad(date.getSeconds())}`
}

function formatDuration(minutes: number) {
  const h = Math.floor(minutes / 60)
  const m = minutes % 60
  if (h === 0) return `${m} 分钟`
  if (m === 0) return `${h} 小时`
  return `${h} 小时 ${m} 分`
}

function ResourceTotalsPills({totals}: {totals: Pick<WarshipResourceTotals, 'fuel' | 'ammo' | 'steel' | 'bauxite'>}) {
  return <div className="ws-resource-pills">
    {RESOURCE_SERIES_META.map(item => (
      <span key={item.key} className="ws-pill">
        <span className="ws-dot" style={{background: item.color}}/>
        <span>{item.label}</span>
        <strong>+{totals[item.key].toLocaleString()}</strong>
      </span>
    ))}
  </div>
}

const ITEM_META_BY_KEY = new Map<string, (typeof ITEM_META)[number]>(ITEM_META.map(m => [m.key, m]))

function ItemTotalsBadges({
  items,
  short = false,
  emptyText,
}: {
  items?: Record<string, number>
  short?: boolean
  emptyText?: string
}) {
  const entries = getItemEntries(items)
  if (entries.length === 0) {
    return emptyText ? <span className="ws-item-empty">{emptyText}</span> : null
  }
  return <div className="ws-item-pills">
    {entries.map(item => (
      <span
        key={item.key}
        className="ws-item-badge"
        style={{
          borderColor: `${item.color}40`,
          background: `${item.color}16`,
          color: item.color,
        }}
        title={`${item.label} ×${item.count}`}
      >
        <span>{short ? item.short : item.label}</span>
        <strong>×{item.count}</strong>
      </span>
    ))}
  </div>
}

function ItemDropTag({itemId, itemName}: {itemId?: string; itemName?: string}) {
  if (!itemId) return <span className="ws-item-empty">—</span>
  const meta = ITEM_META_BY_KEY.get(itemId)
  const color = meta?.color ?? '#64748b'
  const label = itemName || meta?.label || itemId
  return <span
    className="ws-item-badge"
    style={{borderColor: `${color}40`, background: `${color}16`, color}}
  >
    {label}
  </span>
}

export function Statistics() {
  const {instance = '舰R'} = useParams()
  const {notify} = useApp()
  const [tab, setTab] = useState<StatsTab>('trend')
  const [days, setDays] = useState<number>(30)
  const [expeditionFilter, setExpeditionFilter] = useState<string>('')
  const [dateFilter, setDateFilter] = useState<string>('')
  const [offset, setOffset] = useState<number>(0)
  const [mode24h, setMode24h] = useState<'normal' | 'great'>('normal')
  const [extraBonusText, setExtraBonusText] = useState<string>('1.0')
  const [chapterFilter, setChapterFilter] = useState<string>('')
  const [search24h, setSearch24h] = useState<string>('')
  const [scope24h, setScope24h] = useState<Scope24h>('all')
  const [selectedSquad, setSelectedSquad] = useState<string[]>(() => {
    try {
      const saved: unknown = JSON.parse(localStorage.getItem(SQUAD_STORAGE_KEY) ?? 'null')
      if (Array.isArray(saved) && saved.every(item => typeof item === 'string')) return saved.slice(0, 4)
    } catch { /* ignore invalid localStorage */ }
    return []
  })
  const [squadTouched, setSquadTouched] = useState<boolean>(() => {
    try { return localStorage.getItem(SQUAD_STORAGE_KEY) !== null } catch { return false }
  })
  const [actualSort, setActualSort] = useState<{key: ActualSortKey; desc: boolean}>({key: 'total', desc: true})
  const [theorySort, setTheorySort] = useState<{key: TheorySortKey; desc: boolean}>({key: 'dailyTotal', desc: true})

  const [overview, setOverview] = useState<WarshipStatsOverview | null>(null)
  const [expeditions, setExpeditions] = useState<WarshipStatsExpeditions | null>(null)
  const [hourly24, setHourly24] = useState<WarshipStatsExpedition24h | null>(null)
  const [loading, setLoading] = useState<boolean>(true)
  const [samplingExact, setSamplingExact] = useState<boolean>(false)
  const [error, setError] = useState<string>('')

  const extraBonus = useMemo(() => {
    const num = Number(extraBonusText)
    if (!Number.isFinite(num) || num < 0.5 || num > 5) return 1.0
    return num
  }, [extraBonusText])

  const loadData = useCallback(async () => {
    setLoading(true)
    setError('')
    try {
      const [ov, ex, h24] = await Promise.all([
        api.request('warship.stats.overview', {instance, days}),
        api.request('warship.stats.expeditions', {
          instance,
          days,
          expedition_id: expeditionFilter || null,
          date: dateFilter || null,
          offset,
          limit: PAGE_SIZE,
        }),
        api.request('warship.stats.expedition24h', {
          instance,
          mode: mode24h,
          extra_bonus: extraBonus,
        }),
      ])
      setOverview(ov)
      setExpeditions(ex)
      setHourly24(h24)
    } catch (err) {
      setError((err as Error).message)
    } finally {
      setLoading(false)
    }
  }, [instance, days, expeditionFilter, dateFilter, offset, mode24h, extraBonus])

  useEffect(() => {
    void loadData()
  }, [loadData])

  useEffect(() => {
    if (!hourly24 || squadTouched) return
    const active = hourly24.activeExpeditions?.expeditionIds ?? []
    const fallback = hourly24.actual24h.slice(0, 4).map(item => item.expeditionId)
    const initial = (active.length > 0 ? active : fallback).slice(0, 4)
    if (initial.length > 0) setSelectedSquad(initial)
  }, [hourly24, squadTouched])

  const updateSquad = (next: string[]) => {
    const trimmed = [...new Set(next)].slice(0, 4)
    setSelectedSquad(trimmed)
    setSquadTouched(true)
    try { localStorage.setItem(SQUAD_STORAGE_KEY, JSON.stringify(trimmed)) } catch { /* ignore */ }
  }

  const toggleSquadMember = (id: string) => {
    if (selectedSquad.includes(id)) {
      updateSquad(selectedSquad.filter(item => item !== id))
    } else if (selectedSquad.length < 4) {
      updateSquad([...selectedSquad, id])
    } else {
      notify('最多可选择 4 支远征编队进行 24h 组合汇总', true)
    }
  }

  const sortedActual24h = useMemo(() => {
    const list = [...(hourly24?.actual24h ?? [])]
    list.sort((a: WarshipExpedition24hActual, b: WarshipExpedition24hActual) => {
      const diff = a[actualSort.key] - b[actualSort.key]
      return actualSort.desc ? -diff : diff
    })
    return list
  }, [hourly24, actualSort])

  const selectedTheoryItems = useMemo(() => {
    const byId = new Map((hourly24?.theory24h ?? []).map(item => [item.expeditionId, item]))
    return selectedSquad.map(id => byId.get(id)).filter((item): item is WarshipExpedition24hTheory => Boolean(item))
  }, [hourly24, selectedSquad])

  const squadSummary = useMemo(() => {
    const theory = {fuel: 0, ammo: 0, steel: 0, bauxite: 0, total: 0}
    const actual = {fuel: 0, ammo: 0, steel: 0, bauxite: 0, total: 0}
    const actualItems: Record<string, number> = {}
    const dropItemIds: string[] = []
    for (const item of selectedTheoryItems) {
      theory.fuel += item.dailyFuel
      theory.ammo += item.dailyAmmo
      theory.steel += item.dailySteel
      theory.bauxite += item.dailyBauxite
      theory.total += item.dailyTotal
      actual.fuel += item.actualFuel
      actual.ammo += item.actualAmmo
      actual.steel += item.actualSteel
      actual.bauxite += item.actualBauxite
      actual.total += item.actualTotal
      if (item.itemId && !dropItemIds.includes(item.itemId)) dropItemIds.push(item.itemId)
      for (const [k, v] of Object.entries(item.actualItems ?? {})) {
        actualItems[k] = (actualItems[k] ?? 0) + Number(v ?? 0)
      }
    }
    const rate = theory.total > 0 && actual.total > 0 ? Math.round(actual.total / theory.total * 1000) / 10 : 0
    return {theory, actual, actualItems, dropItemIds, rate, perHourTheory: Math.round(theory.total / 24)}
  }, [selectedTheoryItems])

  const filteredTheory24h = useMemo(() => {
    const query = search24h.trim().toLowerCase()
    const list = (hourly24?.theory24h ?? []).filter((item: WarshipExpedition24hTheory) => {
      if (scope24h === 'actual' && item.actualCount <= 0) return false
      if (scope24h === 'selected' && !selectedSquad.includes(item.expeditionId)) return false
      if (chapterFilter && String(item.chapter) !== chapterFilter) return false
      if (query) {
        const meta = item.itemId ? ITEM_META_BY_KEY.get(item.itemId) : undefined
        const hay = `${item.expeditionId} ${item.name} ${item.itemName ?? ''} ${meta?.short ?? ''}`.toLowerCase()
        if (!hay.includes(query)) return false
      }
      return true
    })
    return [...list].sort((a, b) => {
      const av = a[theorySort.key] ?? -1
      const bv = b[theorySort.key] ?? -1
      const diff = Number(av) - Number(bv)
      return theorySort.desc ? -diff : diff
    })
  }, [hourly24, scope24h, selectedSquad, chapterFilter, search24h, theorySort])

  const export24hCsv = () => {
    if (filteredTheory24h.length === 0) return
    const header = [
      '远征编号', '远征名称', '已校准', '单次耗时(分钟)', '24h满勤次数', '掉落道具',
      '24h理论油', '24h理论弹', '24h理论钢', '24h理论铝', '24h理论合计',
      '近24h实测次数', '近24h大成功次数', '近24h实测油', '近24h实测弹', '近24h实测钢', '近24h实测铝', '近24h实测合计',
      '近24h实得道具', '达成率(%)', '历史均产估算/24h',
    ]
    const rows = filteredTheory24h.map(item => [
      item.expeditionId,
      item.name,
      item.calibrated ? '是' : '内置',
      item.durationMinutes,
      item.runsPer24h,
      item.itemName || '',
      item.dailyFuel,
      item.dailyAmmo,
      item.dailySteel,
      item.dailyBauxite,
      item.dailyTotal,
      item.actualCount,
      item.actualGreatCount,
      item.actualFuel,
      item.actualAmmo,
      item.actualSteel,
      item.actualBauxite,
      item.actualTotal,
      formatItemCountsText(item.actualItems),
      item.achievementRate,
      item.observed24hEstimate ?? '',
    ])
    const csv = '\uFEFF' + [header, ...rows].map(line => line.map(cell => `"${String(cell).replace(/"/g, '""')}"`).join(',')).join('\n')
    const blob = new Blob([csv], {type: 'text/csv;charset=utf-8'})
    const url = URL.createObjectURL(blob)
    const link = document.createElement('a')
    link.href = url
    link.download = `warship-expedition-24h-${instance}.csv`
    link.click()
    URL.revokeObjectURL(url)
  }

  const exportCsv = () => {
    if (!expeditions || expeditions.records.length === 0) return
    const header = ['时间', '日期', '远征编号', '远征名称', '是否大成功', '油料', '弹药', '钢材', '铝材', '合计', '获得道具', '道具数量']
    const rows = expeditions.records.map(r => [
      formatLocalTime(r.time),
      r.date,
      r.expeditionId,
      r.name,
      r.greatSuccess ? '大成功' : '成功',
      r.fuel,
      r.ammo,
      r.steel,
      r.bauxite,
      r.total,
      r.itemName || '',
      r.itemCount || 0,
    ])
    const csv = '\uFEFF' + [header, ...rows].map(line => line.map(cell => `"${String(cell).replace(/"/g, '""')}"`).join(',')).join('\n')
    const blob = new Blob([csv], {type: 'text/csv;charset=utf-8'})
    const url = URL.createObjectURL(blob)
    const link = document.createElement('a')
    link.href = url
    link.download = `warship-expeditions-${instance}.csv`
    link.click()
    URL.revokeObjectURL(url)
  }

  const refreshExact = async () => {
    setSamplingExact(true)
    setError('')
    try {
      const res = await api.request('warship.stats.refreshExact', {instance})
      const r = res.reading
      notify(`精确库存已更新：油 ${r.fuel.toLocaleString()} / 弹 ${r.ammo.toLocaleString()} / 钢 ${r.steel.toLocaleString()} / 铝 ${r.bauxite.toLocaleString()}`)
      await loadData()
    } catch (err) {
      const msg = (err as Error).message
      setError(msg)
      notify(msg, true)
    } finally {
      setSamplingExact(false)
    }
  }

  const toggleActualSort = (key: ActualSortKey) => {
    setActualSort(prev => (prev.key === key ? {key, desc: !prev.desc} : {key, desc: true}))
  }
  const toggleTheorySort = (key: TheorySortKey) => {
    setTheorySort(prev => (prev.key === key ? {key, desc: !prev.desc} : {key, desc: true}))
  }

  if (loading && !overview) return <Loading/>
  if (error && !overview) return <ErrorBox message={error}/>

  return <div className="ws-stats-page">
    <PageTitle title="资源统计"/>
    <div className="ws-stats-header">
      <div className="ws-stats-tabs" role="tablist" aria-label="统计视图">
        <button type="button" role="tab" aria-selected={tab === 'trend'} className={`ws-stats-tab${tab === 'trend' ? ' is-active' : ''}`} onClick={() => setTab('trend')}>
          库存走势与概览
        </button>
        <button type="button" role="tab" aria-selected={tab === 'expeditions'} className={`ws-stats-tab${tab === 'expeditions' ? ' is-active' : ''}`} onClick={() => setTab('expeditions')}>
          每日汇总与单次流水
        </button>
        <button type="button" role="tab" aria-selected={tab === 'hourly24'} className={`ws-stats-tab${tab === 'hourly24' ? ' is-active' : ''}`} onClick={() => setTab('hourly24')}>
          各远征 24h 总收益
        </button>
        <button type="button" role="tab" aria-selected={tab === 'planner'} className={`ws-stats-tab${tab === 'planner' ? ' is-active' : ''}`} onClick={() => setTab('planner')}>
          远征规划与排行
        </button>
      </div>
      <div className="ws-stats-actions">
        {(tab === 'trend' || tab === 'expeditions') && (
          <Select aria-label="统计周期" value={String(days)} onChange={e => {setDays(Number(e.target.value)); setOffset(0)}}>
            {DAY_OPTIONS.map(opt => <option key={opt.value} value={opt.value}>{opt.label}</option>)}
          </Select>
        )}
        <Button type="button" variant="outline" size="sm" onClick={() => void refreshExact()} disabled={samplingExact || loading}>
          <Crosshair size={14}/>
          <span>{samplingExact ? '读取中…' : '读取精确库存'}</span>
        </Button>
        <Button type="button" variant="outline" size="sm" onClick={() => void loadData()} disabled={loading}>
          <RefreshCw size={14}/>
          <span>{loading ? '刷新中…' : '刷新'}</span>
        </Button>
      </div>
    </div>

    <div className="ws-stats-note">
      <span>
        {overview?.latest?.precision === 'exact'
          ? '当前库存为精确整数读数（来源：港区资源产量详情）；远征收益取自每次结算页精确整数。'
          : overview?.latest?.precision === 'approx'
            ? '当前库存采自港区顶栏近似值（如 ~3.3M）；点击「读取精确库存」或等远征回港自动采样即可获取精确整数。'
            : '远征收益取自每次结算页精确整数；停留在港区或点击「读取精确库存」可采集油、弹、钢、铝存量。'}
      </span>
      <span>{overview?.latest?.precision === 'exact' ? '精确库存已就绪' : '支持点击顶栏资源进入资源产量弹窗'}</span>
    </div>

    {error && <ErrorBox message={error}/>}

    {tab === 'trend' && overview && expeditions && <>
      <ResourceCards resources={overview.resources} selected={warshipResourceKeys}/>
      <div className="ws-summary-strip">
        <div className="ws-summary-card">
          <div className="ws-summary-title">
            <span>今日远征收益</span>
            <span>{overview.today.count} 次 · 大成功 {overview.today.greatCount} 次 ({overview.today.greatRate}%)</span>
          </div>
          <div className="ws-summary-total">+{overview.today.total.toLocaleString()}</div>
          <ResourceTotalsPills totals={overview.today}/>
          <ItemTotalsBadges items={overview.today.items} emptyText="今日暂未掉落道具"/>
        </div>
        <div className="ws-summary-card">
          <div className="ws-summary-title">
            <span>近 24 小时远征收益</span>
            <span>{overview.last24h.count} 次 · 大成功 {overview.last24h.greatCount} 次 ({overview.last24h.greatRate}%)</span>
          </div>
          <div className="ws-summary-total">+{overview.last24h.total.toLocaleString()}</div>
          <ResourceTotalsPills totals={overview.last24h}/>
          <ItemTotalsBadges items={overview.last24h.items} emptyText="近 24h 暂未掉落道具"/>
        </div>
        <div className="ws-summary-card">
          <div className="ws-summary-title">
            <span>区间库存净变化</span>
            <span>{DAY_OPTIONS.find(d => d.value === days)?.label}</span>
          </div>
          <div className="ws-resource-pills" style={{marginTop: 6}}>
            {RESOURCE_SERIES_META.map(item => {
              const val = overview.delta[item.key]
              const prefix = val > 0 ? '+' : ''
              return <span key={item.key} className="ws-pill">
                <span className="ws-dot" style={{background: item.color}}/>
                <span>{item.label}</span>
                <strong>{prefix}{val.toLocaleString()}</strong>
              </span>
            })}
          </div>
        </div>
      </div>

      <ResourceTrendChart series={overview.series}/>
      <DailyExpeditionChart daily={expeditions.daily}/>
    </>}

    {tab === 'expeditions' && expeditions && <>
      <div className="ws-summary-strip">
        <div className="ws-summary-card">
          <div className="ws-summary-title">
            <span>当前筛选累计收益</span>
            <span>{expeditions.summary.count} 次 · 大成功 {expeditions.summary.greatCount} 次 ({expeditions.summary.greatRate}%)</span>
          </div>
          <div className="ws-summary-total">+{expeditions.summary.total.toLocaleString()}</div>
          <ResourceTotalsPills totals={expeditions.summary}/>
          <ItemTotalsBadges items={expeditions.summary.items} emptyText="当前筛选暂未获得道具"/>
        </div>
      </div>

      <section className="panel ws-table-panel">
        <div className="ws-table-toolbar">
          <h2>每日远征收益汇总（点击某日筛选流水）</h2>
          {dateFilter && <Button type="button" variant="ghost" size="sm" onClick={() => {setDateFilter(''); setOffset(0)}}>清除日期筛选（{dateFilter}）</Button>}
        </div>
        {expeditions.daily.length === 0
          ? <div className="ws-empty">暂无每日汇总数据。</div>
          : <div className="ws-table-wrap">
            <table className="ws-table">
              <thead>
                <tr>
                  <th>日期</th>
                  <th className="num">收取次数</th>
                  <th className="num">大成功</th>
                  <th className="num">油料</th>
                  <th className="num">弹药</th>
                  <th className="num">钢材</th>
                  <th className="num">铝材</th>
                  <th className="num">总计</th>
                  <th>获得道具</th>
                </tr>
              </thead>
              <tbody>
                {[...expeditions.daily].reverse().map(day => (
                  <tr key={day.date} className={dateFilter === day.date ? 'is-selected' : ''} style={{cursor: 'pointer'}} onClick={() => {
                    setDateFilter(prev => (prev === day.date ? '' : day.date))
                    setOffset(0)
                  }}>
                    <td>{day.date}</td>
                    <td className="num">{day.count}</td>
                    <td className="num">{day.greatCount}</td>
                    <td className="num">+{day.fuel.toLocaleString()}</td>
                    <td className="num">+{day.ammo.toLocaleString()}</td>
                    <td className="num">+{day.steel.toLocaleString()}</td>
                    <td className="num">+{day.bauxite.toLocaleString()}</td>
                    <td className="num"><strong>+{day.total.toLocaleString()}</strong></td>
                    <td><ItemTotalsBadges items={day.items} short emptyText="—"/></td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>}
      </section>

      <section className="panel ws-table-panel">
        <div className="ws-table-toolbar">
          <h2>单次远征明细流水</h2>
          <div className="ws-table-filters">
            <Select aria-label="按远征筛选" value={expeditionFilter} onChange={e => {setExpeditionFilter(e.target.value); setOffset(0)}}>
              <option value="">全部远征</option>
              {expeditions.expeditionOptions.map(opt => (
                <option key={opt.id} value={opt.id}>{opt.id} {opt.name} ({opt.count})</option>
              ))}
            </Select>
            <Button type="button" variant="outline" size="sm" onClick={exportCsv} disabled={expeditions.records.length === 0}>
              <Download size={14}/>
              <span>导出当前页 CSV</span>
            </Button>
          </div>
        </div>
        {expeditions.records.length === 0
          ? <div className="ws-empty">暂无单次远征记录。</div>
          : <>
            <div className="ws-table-wrap">
              <table className="ws-table">
                <thead>
                  <tr>
                    <th>时间</th>
                    <th>远征</th>
                    <th>结果</th>
                    <th className="num">油料</th>
                    <th className="num">弹药</th>
                    <th className="num">钢材</th>
                    <th className="num">铝材</th>
                    <th className="num">合计</th>
                    <th>获得道具</th>
                  </tr>
                </thead>
                <tbody>
                  {expeditions.records.map(rec => (
                    <tr key={rec.id}>
                      <td>{formatLocalTime(rec.time)}</td>
                      <td>{rec.expeditionId} {rec.name}</td>
                      <td>{rec.greatSuccess ? <span className="ws-badge-great">大成功</span> : <span className="ws-badge-normal">成功</span>}</td>
                      <td className="num">+{rec.fuel.toLocaleString()}</td>
                      <td className="num">+{rec.ammo.toLocaleString()}</td>
                      <td className="num">+{rec.steel.toLocaleString()}</td>
                      <td className="num">+{rec.bauxite.toLocaleString()}</td>
                      <td className="num"><strong>+{rec.total.toLocaleString()}</strong></td>
                      <td>
                        {rec.itemId && (rec.itemCount ?? 0) > 0
                          ? <ItemTotalsBadges items={{[rec.itemId]: rec.itemCount ?? 0}}/>
                          : <span className="ws-item-empty">—</span>}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
            <div className="ws-pagination">
              <span>共 {expeditions.totalRecords} 条记录</span>
              <div className="ws-table-filters">
                <Button type="button" variant="outline" size="sm" disabled={offset <= 0} onClick={() => setOffset(v => Math.max(0, v - PAGE_SIZE))}>上一页</Button>
                <span>第 {Math.floor(offset / PAGE_SIZE) + 1} / {Math.max(1, Math.ceil(expeditions.totalRecords / PAGE_SIZE))} 页</span>
                <Button type="button" variant="outline" size="sm" disabled={offset + PAGE_SIZE >= expeditions.totalRecords} onClick={() => setOffset(v => v + PAGE_SIZE)}>下一页</Button>
              </div>
            </div>
          </>}
      </section>
    </>}

    {tab === 'hourly24' && hourly24 && <>
      <section className="panel ws-squad-panel">
        <div className="ws-table-toolbar">
          <h2>4 队远征组合 24 小时总收益计算器（已选 {selectedSquad.length} / 4）</h2>
          <div className="ws-table-filters">
            <Button
              type="button"
              size="sm"
              variant="outline"
              disabled={(hourly24.activeExpeditions?.expeditionIds?.length ?? 0) === 0}
              onClick={() => updateSquad(hourly24.activeExpeditions.expeditionIds)}
            >
              代入当前在跑舰队
            </Button>
            <Button
              type="button"
              size="sm"
              variant="outline"
              disabled={hourly24.actual24h.length === 0}
              onClick={() => updateSquad(hourly24.actual24h.slice(0, 4).map(item => item.expeditionId))}
            >
              代入近 24h 实测
            </Button>
            <Button type="button" size="sm" variant="ghost" disabled={selectedSquad.length === 0} onClick={() => updateSquad([])}>
              清空
            </Button>
          </div>
        </div>

        <div className="ws-squad-chips">
          {selectedTheoryItems.length === 0
            ? <span style={{fontSize: 12, color: 'var(--muted)'}}>请在下方全远征列表中勾选最多 4 个远征，即可实时汇总 4 队 24 小时总产出。</span>
            : selectedTheoryItems.map(item => (
              <span key={item.expeditionId} className="ws-squad-chip">
                <span>{item.expeditionId} {item.name}</span>
                <button type="button" aria-label={`移除 ${item.expeditionId}`} onClick={() => toggleSquadMember(item.expeditionId)}>×</button>
              </span>
            ))}
        </div>

        <div className="ws-summary-strip">
          <div className="ws-summary-card">
            <div className="ws-summary-title">
              <span>所选组合 24h 理论总计（{hourly24.multiplier}×）</span>
              <span>均产 {squadSummary.perHourTheory.toLocaleString()} / 小时</span>
            </div>
            <div className="ws-summary-total">+{squadSummary.theory.total.toLocaleString()}</div>
            <ResourceTotalsPills totals={squadSummary.theory}/>
            {squadSummary.dropItemIds.length > 0 && (
              <div className="ws-item-pills">
                <span className="ws-item-empty">可掉落：</span>
                {squadSummary.dropItemIds.map(id => <ItemDropTag key={id} itemId={id}/>)}
              </div>
            )}
          </div>
          <div className="ws-summary-card">
            <div className="ws-summary-title">
              <span>所选组合近 24h 实测总计</span>
              <span>达成率 {squadSummary.rate}%</span>
            </div>
            <div className="ws-summary-total">+{squadSummary.actual.total.toLocaleString()}</div>
            <ResourceTotalsPills totals={squadSummary.actual}/>
            <ItemTotalsBadges items={squadSummary.actualItems} emptyText="所选组合近 24h 暂未获得道具"/>
          </div>
          <div className="ws-summary-card">
            <div className="ws-summary-title">
              <span>全远征近 24h 实际总计</span>
              <span>{hourly24.actual24hSummary.count} 次 · 大成功 {hourly24.actual24hSummary.greatCount} 次 ({hourly24.actual24hSummary.greatRate}%)</span>
            </div>
            <div className="ws-summary-total">+{hourly24.actual24hSummary.total.toLocaleString()}</div>
            <ResourceTotalsPills totals={hourly24.actual24hSummary}/>
            <ItemTotalsBadges items={hourly24.actual24hSummary.items} emptyText="全远征近 24h 暂未获得道具"/>
          </div>
        </div>
      </section>

      <div className="ws-charts-2col">
        <Hourly24ExpeditionChart hourly={hourly24.hourly24 ?? []}/>
        <ExpeditionShareChart actual24h={hourly24.actual24h} selectedTheory={selectedTheoryItems}/>
      </div>

      <section className="panel ws-table-panel">
        <div className="ws-table-toolbar">
          <h2>全远征 24 小时理论与实测全表（总倍率 {hourly24.multiplier}× · 已校准 {hourly24.calibratedCount}/{hourly24.totalCatalogCount}）</h2>
          <div className="ws-table-filters">
            <div className="ws-filter-pills" role="group" aria-label="远征范围筛选">
              <button type="button" className={scope24h === 'all' ? 'is-active' : ''} onClick={() => setScope24h('all')}>全部 ({hourly24.theory24h.length})</button>
              <button type="button" className={scope24h === 'actual' ? 'is-active' : ''} onClick={() => setScope24h('actual')}>仅实测 ({hourly24.actual24h.length})</button>
              <button type="button" className={scope24h === 'selected' ? 'is-active' : ''} onClick={() => setScope24h('selected')}>已选 ({selectedSquad.length})</button>
            </div>
            <Button type="button" size="sm" variant={mode24h === 'normal' ? 'default' : 'outline'} onClick={() => setMode24h('normal')}>普通 (1.0×)</Button>
            <Button type="button" size="sm" variant={mode24h === 'great' ? 'default' : 'outline'} onClick={() => setMode24h('great')}>大成功 (1.5×)</Button>
            <label style={{display: 'inline-flex', alignItems: 'center', gap: 5, fontSize: 12}}>
              <span>额外加成</span>
              <input className="ws-input-mini" type="number" min="0.5" max="5" step="0.05" value={extraBonusText} onChange={e => setExtraBonusText(e.target.value)}/>
            </label>
            <Select aria-label="章节筛选" value={chapterFilter} onChange={e => setChapterFilter(e.target.value)}>
              <option value="">全部章节</option>
              {Array.from({length: 10}, (_, i) => i + 1).map(ch => <option key={ch} value={String(ch)}>第 {ch} 章</option>)}
            </Select>
            <input className="ws-search-input" type="search" placeholder="搜索编号、名称或道具…" value={search24h} onChange={e => setSearch24h(e.target.value)}/>
            <Button type="button" variant="outline" size="sm" onClick={export24hCsv} disabled={filteredTheory24h.length === 0}>
              <Download size={14}/>
              <span>导出 24h 全表 CSV</span>
            </Button>
          </div>
        </div>
        <div className="ws-table-wrap">
          <table className="ws-table">
            <thead>
              <tr>
                <th>组合</th>
                <th>远征</th>
                <th className="num"><button type="button" className="ws-sort-btn" onClick={() => toggleTheorySort('durationMinutes')}>单次耗时 <ArrowDownUp size={12}/></button></th>
                <th className="num">满勤次</th>
                <th>掉落道具</th>
                <th className="num"><button type="button" className="ws-sort-btn" onClick={() => toggleTheorySort('dailyFuel')}>理论油 <ArrowDownUp size={12}/></button></th>
                <th className="num"><button type="button" className="ws-sort-btn" onClick={() => toggleTheorySort('dailyAmmo')}>理论弹 <ArrowDownUp size={12}/></button></th>
                <th className="num"><button type="button" className="ws-sort-btn" onClick={() => toggleTheorySort('dailySteel')}>理论钢 <ArrowDownUp size={12}/></button></th>
                <th className="num"><button type="button" className="ws-sort-btn" onClick={() => toggleTheorySort('dailyBauxite')}>理论铝 <ArrowDownUp size={12}/></button></th>
                <th className="num"><button type="button" className="ws-sort-btn" onClick={() => toggleTheorySort('dailyTotal')}>24h理论总 <ArrowDownUp size={12}/></button></th>
                <th className="num"><button type="button" className="ws-sort-btn" onClick={() => toggleTheorySort('actualCount')}>近24h实测次 <ArrowDownUp size={12}/></button></th>
                <th className="num"><button type="button" className="ws-sort-btn" onClick={() => toggleTheorySort('actualTotal')}>近24h实测总 <ArrowDownUp size={12}/></button></th>
                <th><button type="button" className="ws-sort-btn" onClick={() => toggleTheorySort('actualItemCount')}>近24h实得道具 <ArrowDownUp size={12}/></button></th>
                <th className="num"><button type="button" className="ws-sort-btn" onClick={() => toggleTheorySort('achievementRate')}>达成率 <ArrowDownUp size={12}/></button></th>
                <th className="num"><button type="button" className="ws-sort-btn" onClick={() => toggleTheorySort('observed24hEstimate')}>均产估算/24h <ArrowDownUp size={12}/></button></th>
              </tr>
            </thead>
            <tbody>
              {filteredTheory24h.map(item => {
                const picked = selectedSquad.includes(item.expeditionId)
                const disabled = !picked && selectedSquad.length >= 4
                return (
                  <tr key={item.expeditionId} className={picked ? 'is-selected' : disabled ? 'ws-row-dim' : ''}>
                    <td>
                      <input
                        type="checkbox"
                        aria-label={`选择 ${item.expeditionId} ${item.name}`}
                        checked={picked}
                        disabled={disabled}
                        onChange={() => toggleSquadMember(item.expeditionId)}
                      />
                    </td>
                    <td>
                      {item.expeditionId} {item.name}
                      {item.calibrated && <span className="ws-badge-calibrated">已校准</span>}
                    </td>
                    <td className="num">{formatDuration(item.durationMinutes)}</td>
                    <td className="num">{item.runsPer24h}</td>
                    <td>
                      <span title={item.greatItemCount ? `大成功最多掉落 ${item.greatItemCount} 个` : ''}>
                        <ItemDropTag itemId={item.itemId} itemName={item.itemName}/>
                        {item.greatItemCount && item.greatItemCount > 1 ? <span className="ws-item-empty"> (大成×{item.greatItemCount})</span> : null}
                      </span>
                    </td>
                    <td className="num">{item.dailyFuel.toLocaleString()}</td>
                    <td className="num">{item.dailyAmmo.toLocaleString()}</td>
                    <td className="num">{item.dailySteel.toLocaleString()}</td>
                    <td className="num">{item.dailyBauxite.toLocaleString()}</td>
                    <td className="num"><strong>{item.dailyTotal.toLocaleString()}</strong></td>
                    <td className="num">{item.actualCount ? `${item.actualCount} (${item.actualGreatRate}%)` : '—'}</td>
                    <td className="num" title={item.actualCount ? `油+${item.actualFuel} 弹+${item.actualAmmo} 钢+${item.actualSteel} 铝+${item.actualBauxite}` : ''}>
                      {item.actualTotal ? <strong>+{item.actualTotal.toLocaleString()}</strong> : '—'}
                    </td>
                    <td><ItemTotalsBadges items={item.actualItems} short emptyText="—"/></td>
                    <td className="num">{item.achievementRate ? `${item.achievementRate}%` : '—'}</td>
                    <td className="num">{item.observed24hEstimate != null ? item.observed24hEstimate.toLocaleString() : '—'}</td>
                  </tr>
                )
              })}
            </tbody>
          </table>
        </div>
      </section>

      {sortedActual24h.length > 0 && (
        <section className="panel ws-table-panel">
          <div className="ws-table-toolbar">
            <h2>近 24 小时实测明细分项（油 / 弹 / 钢 / 铝）</h2>
            <span style={{fontSize: 12, color: 'var(--muted)'}}>
              合计 +{hourly24.actual24hSummary.total.toLocaleString()}（{hourly24.actual24hSummary.count} 次）
            </span>
          </div>
          <div className="ws-table-wrap">
            <table className="ws-table">
              <thead>
                <tr>
                  <th>远征</th>
                  <th className="num"><button type="button" className="ws-sort-btn" onClick={() => toggleActualSort('count')}>24h 次数 <ArrowDownUp size={12}/></button></th>
                  <th className="num">大成功(率)</th>
                  <th className="num"><button type="button" className="ws-sort-btn" onClick={() => toggleActualSort('fuel')}>油料 <ArrowDownUp size={12}/></button></th>
                  <th className="num"><button type="button" className="ws-sort-btn" onClick={() => toggleActualSort('ammo')}>弹药 <ArrowDownUp size={12}/></button></th>
                  <th className="num"><button type="button" className="ws-sort-btn" onClick={() => toggleActualSort('steel')}>钢材 <ArrowDownUp size={12}/></button></th>
                  <th className="num"><button type="button" className="ws-sort-btn" onClick={() => toggleActualSort('bauxite')}>铝材 <ArrowDownUp size={12}/></button></th>
                  <th className="num"><button type="button" className="ws-sort-btn" onClick={() => toggleActualSort('total')}>24h 总收益 <ArrowDownUp size={12}/></button></th>
                  <th className="num"><button type="button" className="ws-sort-btn" onClick={() => toggleActualSort('avgTotal')}>单次均值 <ArrowDownUp size={12}/></button></th>
                  <th>24h 实得道具</th>
                </tr>
              </thead>
              <tbody>
                {sortedActual24h.map(item => (
                  <tr key={item.expeditionId}>
                    <td>{item.expeditionId} {item.name}</td>
                    <td className="num">{item.count}</td>
                    <td className="num">{item.greatCount} ({item.greatRate}%)</td>
                    <td className="num">+{item.fuel.toLocaleString()}</td>
                    <td className="num">+{item.ammo.toLocaleString()}</td>
                    <td className="num">+{item.steel.toLocaleString()}</td>
                    <td className="num">+{item.bauxite.toLocaleString()}</td>
                    <td className="num"><strong>+{item.total.toLocaleString()}</strong></td>
                    <td className="num">{item.avgTotal.toLocaleString()}</td>
                    <td><ItemTotalsBadges items={item.items} short emptyText="—"/></td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </section>
      )}
    </>}

    {tab === 'planner' && hourly24 && (
      <ExpeditionPlanner hourly24={hourly24} instance={instance} notify={notify}/>
    )}
  </div>
}
