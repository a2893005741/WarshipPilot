import { useEffect, useRef, useState } from 'react'
import * as echarts from 'echarts/core'
import { BarChart, LineChart } from 'echarts/charts'
import { DataZoomComponent, GridComponent, LegendComponent, TooltipComponent } from 'echarts/components'
import { CanvasRenderer } from 'echarts/renderers'
import type {
  WarshipExpedition24hActual,
  WarshipExpedition24hTheory,
  WarshipExpeditionDaily,
  WarshipExpeditionHourly24,
  WarshipStatsOverview,
} from '../api/types'
import { useApp } from '../app/context'

echarts.use([LineChart, BarChart, GridComponent, TooltipComponent, LegendComponent, DataZoomComponent, CanvasRenderer])

export const RESOURCE_SERIES_META = [
  {key: 'fuel', label: '油料', color: '#22c55e'},
  {key: 'ammo', label: '弹药', color: '#eab308'},
  {key: 'steel', label: '钢材', color: '#64748b'},
  {key: 'bauxite', label: '铝材', color: '#f97316'},
] as const

export const ITEM_META = [
  {key: 'fast_repair', label: '快速修理工具', short: '快修', color: '#10b981'},
  {key: 'fast_build', label: '快速建造工具', short: '快建', color: '#ef4444'},
  {key: 'ship_blueprint', label: '舰船蓝图', short: '舰船图', color: '#3b82f6'},
  {key: 'equipment_blueprint', label: '装备蓝图', short: '装备图', color: '#8b5cf6'},
  {key: 'other', label: '其他道具', short: '其他', color: '#64748b'},
] as const

const ITEM_META_MAP = new Map<string, (typeof ITEM_META)[number]>(ITEM_META.map(item => [item.key, item]))

export function getItemEntries(items?: Record<string, number>) {
  if (!items) return []
  const ordered: Array<{key: string; label: string; short: string; color: string; count: number}> = []
  for (const meta of ITEM_META) {
    const count = Number(items[meta.key] ?? 0)
    if (count > 0) ordered.push({...meta, count})
  }
  for (const [key, val] of Object.entries(items)) {
    const count = Number(val ?? 0)
    if (count > 0 && !ITEM_META_MAP.has(key)) {
      ordered.push({key, label: key, short: key, color: '#64748b', count})
    }
  }
  return ordered
}

export function formatItemCountsText(items?: Record<string, number>, useShort = false) {
  return getItemEntries(items)
    .map(entry => `${useShort ? entry.short : entry.label}×${entry.count}`)
    .join('、')
}

type ResourceFieldKey = (typeof RESOURCE_SERIES_META)[number]['key']

function readChartColors() {
  const styles = getComputedStyle(document.documentElement)
  return {
    text: styles.getPropertyValue('--muted').trim() || '#64748b',
    strong: styles.getPropertyValue('--text').trim() || '#0f172a',
    border: styles.getPropertyValue('--border').trim() || '#e2e8f0',
    surface: styles.getPropertyValue('--surface').trim() || '#ffffff',
  }
}

function formatTimeLabel(iso: string) {
  const date = new Date(iso)
  if (Number.isNaN(date.getTime())) return iso
  const pad = (n: number) => String(n).padStart(2, '0')
  return `${pad(date.getMonth() + 1)}-${pad(date.getDate())} ${pad(date.getHours())}:${pad(date.getMinutes())}`
}

export function ResourceTrendChart({series}: {series: WarshipStatsOverview['series']}) {
  const {theme} = useApp()
  const [hidden, setHidden] = useState<ResourceFieldKey[]>([])
  const containerRef = useRef<HTMLDivElement | null>(null)

  const toggle = (key: ResourceFieldKey) => {
    setHidden(prev => (prev.includes(key) ? prev.filter(item => item !== key) : [...prev, key]))
  }

  useEffect(() => {
    const el = containerRef.current
    if (!el || series.length === 0) return
    const chart = echarts.getInstanceByDom(el) ?? echarts.init(el)
    const palette = readChartColors()
    const times = series.map(point => formatTimeLabel(point.time))
    const activeMeta = RESOURCE_SERIES_META.filter(item => !hidden.includes(item.key))

    chart.setOption({
      animationDuration: 260,
      tooltip: {
        trigger: 'axis',
        backgroundColor: palette.surface,
        borderColor: palette.border,
        textStyle: {color: palette.strong, fontSize: 12},
      },
      grid: {left: 56, right: 20, top: 18, bottom: series.length > 24 ? 54 : 30},
      xAxis: {
        type: 'category',
        data: times,
        axisLabel: {color: palette.text, fontSize: 11},
        axisLine: {lineStyle: {color: palette.border}},
      },
      yAxis: {
        type: 'value',
        scale: true,
        axisLabel: {
          color: palette.text,
          fontSize: 11,
          formatter: (val: number) => (val >= 1_000_000 ? `${(val / 1_000_000).toFixed(1)}M` : val >= 1000 ? `${Math.round(val / 1000)}K` : String(val)),
        },
        splitLine: {lineStyle: {color: palette.border, opacity: 0.6}},
      },
      dataZoom: series.length > 24 ? [{type: 'inside', preventDefaultMouseMove: false}, {type: 'slider', height: 18, bottom: 8}] : [],
      series: activeMeta.map(item => ({
        name: item.label,
        type: 'line',
        smooth: 0.2,
        showSymbol: series.length <= 40,
        symbolSize: 5,
        lineStyle: {width: 2.2, color: item.color},
        itemStyle: {color: item.color},
        data: series.map(point => point[item.key]),
      })),
    }, true)

    const observer = new ResizeObserver(() => chart.resize())
    observer.observe(el)
    return () => {
      observer.disconnect()
      chart.dispose()
    }
  }, [series, hidden, theme])

  return <section className="panel ws-chart-panel">
    <div className="ws-chart-head">
      <h2>油 / 弹 / 钢 / 铝库存走势</h2>
      <div className="ws-series-toggles">
        {RESOURCE_SERIES_META.map(item => {
          const isHidden = hidden.includes(item.key)
          return <button
            key={item.key}
            type="button"
            className={`ws-series-chip${isHidden ? ' is-hidden' : ''}`}
            aria-pressed={!isHidden}
            onClick={() => toggle(item.key)}
          >
            <span className="ws-dot" style={{background: item.color}}/>
            <span>{item.label}</span>
          </button>
        })}
      </div>
    </div>
    {series.length === 0
      ? <div className="ws-empty">暂无库存采样记录，连接游戏并停留港区后会自动开始采样。</div>
      : <div ref={containerRef} className="ws-chart-canvas" role="img" aria-label="油弹钢铝库存趋势图"/>}
  </section>
}

export function DailyExpeditionChart({daily}: {daily: WarshipExpeditionDaily[]}) {
  const {theme} = useApp()
  const containerRef = useRef<HTMLDivElement | null>(null)

  useEffect(() => {
    const el = containerRef.current
    if (!el || daily.length === 0) return
    const chart = echarts.getInstanceByDom(el) ?? echarts.init(el)
    const palette = readChartColors()

    chart.setOption({
      animationDuration: 260,
      tooltip: {
        trigger: 'axis',
        axisPointer: {type: 'shadow'},
        backgroundColor: palette.surface,
        borderColor: palette.border,
        textStyle: {color: palette.strong, fontSize: 12},
        formatter: (params: Array<{dataIndex: number}>) => {
          const idx = params[0]?.dataIndex ?? 0
          const day = daily[idx]
          if (!day) return ''
          const itemText = formatItemCountsText(day.items)
          const lines = [
            `<strong>${day.date}</strong>（${day.count} 次 · 大成功 ${day.greatCount} 次）`,
            `油料：+${day.fuel.toLocaleString()}`,
            `弹药：+${day.ammo.toLocaleString()}`,
            `钢材：+${day.steel.toLocaleString()}`,
            `铝材：+${day.bauxite.toLocaleString()}`,
            `<strong>合计：+${day.total.toLocaleString()}</strong>`,
          ]
          if (itemText) lines.push(`道具：${itemText}`)
          return lines.join('<br/>')
        },
      },
      legend: {
        top: 0,
        textStyle: {color: palette.text, fontSize: 11},
      },
      grid: {left: 52, right: 20, top: 34, bottom: 28},
      xAxis: {
        type: 'category',
        data: daily.map(item => item.date),
        axisLabel: {color: palette.text, fontSize: 11},
        axisLine: {lineStyle: {color: palette.border}},
      },
      yAxis: {
        type: 'value',
        axisLabel: {color: palette.text, fontSize: 11},
        splitLine: {lineStyle: {color: palette.border, opacity: 0.6}},
      },
      series: RESOURCE_SERIES_META.map(item => ({
        name: item.label,
        type: 'bar',
        stack: 'daily',
        itemStyle: {color: item.color},
        data: daily.map(day => day[item.key]),
      })),
    }, true)

    const observer = new ResizeObserver(() => chart.resize())
    observer.observe(el)
    return () => {
      observer.disconnect()
      chart.dispose()
    }
  }, [daily, theme])

  return <section className="panel ws-chart-panel">
    <div className="ws-chart-head">
      <h2>每日远征资源收益</h2>
    </div>
    {daily.length === 0
      ? <div className="ws-empty">暂无远征收取记录，执行原生远征任务后会自动记录每一次收益。</div>
      : <div ref={containerRef} className="ws-chart-canvas" role="img" aria-label="每日远征收益柱状图"/>}
  </section>
}

export function Hourly24ExpeditionChart({hourly}: {hourly: WarshipExpeditionHourly24[]}) {
  const {theme} = useApp()
  const containerRef = useRef<HTMLDivElement | null>(null)
  const hasAny = hourly.some(item => item.total > 0)

  useEffect(() => {
    const el = containerRef.current
    if (!el || !hasAny) return
    const chart = echarts.getInstanceByDom(el) ?? echarts.init(el)
    const palette = readChartColors()

    chart.setOption({
      animationDuration: 260,
      tooltip: {
        trigger: 'axis',
        axisPointer: {type: 'shadow'},
        backgroundColor: palette.surface,
        borderColor: palette.border,
        textStyle: {color: palette.strong, fontSize: 12},
        formatter: (params: Array<{dataIndex: number}>) => {
          const idx = params[0]?.dataIndex ?? 0
          const bucket = hourly[idx]
          if (!bucket) return ''
          const itemText = formatItemCountsText(bucket.items)
          const lines = [
            `<strong>${bucket.hour}</strong>（${bucket.count} 次 · 大成功 ${bucket.greatCount} 次）`,
            `油料：+${bucket.fuel.toLocaleString()}`,
            `弹药：+${bucket.ammo.toLocaleString()}`,
            `钢材：+${bucket.steel.toLocaleString()}`,
            `铝材：+${bucket.bauxite.toLocaleString()}`,
            `<strong>合计：+${bucket.total.toLocaleString()}</strong>`,
          ]
          if (itemText) lines.push(`道具：${itemText}`)
          return lines.join('<br/>')
        },
      },
      legend: {
        top: 0,
        textStyle: {color: palette.text, fontSize: 11},
      },
      grid: {left: 50, right: 16, top: 32, bottom: 28},
      xAxis: {
        type: 'category',
        data: hourly.map(item => item.label),
        axisLabel: {color: palette.text, fontSize: 10, interval: 2},
        axisLine: {lineStyle: {color: palette.border}},
      },
      yAxis: {
        type: 'value',
        axisLabel: {color: palette.text, fontSize: 11},
        splitLine: {lineStyle: {color: palette.border, opacity: 0.6}},
      },
      series: RESOURCE_SERIES_META.map(item => ({
        name: item.label,
        type: 'bar',
        stack: 'hourly',
        itemStyle: {color: item.color},
        data: hourly.map(bucket => bucket[item.key]),
      })),
    }, true)

    const observer = new ResizeObserver(() => chart.resize())
    observer.observe(el)
    return () => {
      observer.disconnect()
      chart.dispose()
    }
  }, [hourly, hasAny, theme])

  return <section className="panel ws-chart-panel">
    <div className="ws-chart-head">
      <h2>最近 24 小时逐小时远征进账</h2>
    </div>
    {!hasAny
      ? <div className="ws-empty">最近 24 小时暂无实测收取记录，收取后将按小时展示进账曲线。</div>
      : <div ref={containerRef} className="ws-chart-canvas ws-chart-canvas-sm" role="img" aria-label="最近24小时逐小时远征进账图"/>}
  </section>
}

export function ExpeditionShareChart({
  actual24h,
  selectedTheory,
}: {
  actual24h: WarshipExpedition24hActual[]
  selectedTheory: WarshipExpedition24hTheory[]
}) {
  const {theme} = useApp()
  const containerRef = useRef<HTMLDivElement | null>(null)
  const useActual = actual24h.length > 0
  const items = useActual
    ? actual24h.slice(0, 8).map(item => ({
        label: `${item.expeditionId} ${item.name}`,
        fuel: item.fuel,
        ammo: item.ammo,
        steel: item.steel,
        bauxite: item.bauxite,
        total: item.total,
        count: item.count,
      }))
    : selectedTheory.map(item => ({
        label: `${item.expeditionId} ${item.name}`,
        fuel: item.dailyFuel,
        ammo: item.dailyAmmo,
        steel: item.dailySteel,
        bauxite: item.dailyBauxite,
        total: item.dailyTotal,
        count: item.runsPer24h,
      }))

  useEffect(() => {
    const el = containerRef.current
    if (!el || items.length === 0) return
    const chart = echarts.getInstanceByDom(el) ?? echarts.init(el)
    const palette = readChartColors()
    const reversed = [...items].reverse()

    chart.setOption({
      animationDuration: 260,
      tooltip: {
        trigger: 'axis',
        axisPointer: {type: 'shadow'},
        backgroundColor: palette.surface,
        borderColor: palette.border,
        textStyle: {color: palette.strong, fontSize: 12},
      },
      legend: {
        top: 0,
        textStyle: {color: palette.text, fontSize: 11},
      },
      grid: {left: 118, right: 20, top: 32, bottom: 24},
      xAxis: {
        type: 'value',
        axisLabel: {color: palette.text, fontSize: 10},
        splitLine: {lineStyle: {color: palette.border, opacity: 0.6}},
      },
      yAxis: {
        type: 'category',
        data: reversed.map(item => item.label),
        axisLabel: {color: palette.text, fontSize: 11, width: 106, overflow: 'truncate'},
        axisLine: {lineStyle: {color: palette.border}},
      },
      series: RESOURCE_SERIES_META.map(meta => ({
        name: meta.label,
        type: 'bar',
        stack: 'share',
        itemStyle: {color: meta.color},
        data: reversed.map(item => item[meta.key]),
      })),
    }, true)

    const observer = new ResizeObserver(() => chart.resize())
    observer.observe(el)
    return () => {
      observer.disconnect()
      chart.dispose()
    }
  }, [items, theme])

  return <section className="panel ws-chart-panel">
    <div className="ws-chart-head">
      <h2>{useActual ? '近 24h 各远征实测收益构成' : '已选组合 24h 理论收益构成'}</h2>
    </div>
    {items.length === 0
      ? <div className="ws-empty">暂无近 24h 实测记录，勾选下方远征加入组合后可预览理论收益对比。</div>
      : <div ref={containerRef} className="ws-chart-canvas ws-chart-canvas-sm" role="img" aria-label="各远征24小时收益构成图"/>}
  </section>
}
