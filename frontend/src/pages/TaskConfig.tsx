/**
 * @fileoverview 任务参数设置页面。
 */

import { useCallback, useEffect, useRef, useState, useSyncExternalStore } from 'react'
import type { CSSProperties } from 'react'
import { Link, useParams } from 'react-router-dom'
import { ListTree, PanelLeft, PanelRight, Play, RotateCcw, Search, Settings2, Terminal, X } from 'lucide-react'
import { api } from '../api/client'
import type { Config, Value } from '../api/types'
import { useApp, useConnection } from '../app/context'
import { htmlToPlainText } from '../app/htmlText'
import { getLayout, subscribeLayout } from '../app/layout'
import { readRailVisible, subscribeRailVisible } from '../app/railPrefs'
import { readSchedulerPosition, subscribeSchedulerPosition } from '../app/schedulerPositionPrefs'
import { smoothScrollToElement } from '../app/scroll'
import { clearSearchTarget, peekSearchTarget, subscribeSearchTarget } from '../app/searchTarget'
import { Empty, ErrorBox, Loading, Modal } from '../components/ui'
import { Input } from '../components/ui/input'
import { LogPanel } from '../components/LogPanel'
import { MeowfficerScorePanel } from '../components/MeowfficerScorePanel'
import { OpsiSimulatorPanel } from '../components/OpsiSimulatorPanel'
import { FieldInput } from '../components/FieldInput'
import { StorageField } from '../components/StorageField'
import { ModernRail } from '../components/ModernRail'
import { ModernRailResizeHandle } from '../components/ModernRailResizeHandle'
import { useInstanceOverview } from '../components/useInstanceOverview'
import { editor, prepareValue } from '../config/editors'
import { EditStatus } from '../components/EditStatus'
import { AccountPanel } from '../components/AccountPanel'
import { CollapsibleToggleGroupRow, PresetSelectRow } from '../warship/CompactConfigFields'
import { buildGroupEntries, filterEntriesBySearch, findCompactOwner } from '../warship/compactFields'
import { isFieldVisible } from './configVisibility'
import { FleetInfoPage } from './FleetInfoPage'

/**
 * 视口命中折叠区间时返回 true：目录 <1320px、调度器栏 <1090px 自动收起
 * （阈值与 settings-modern.css 的折叠栅格同步；e2e 视口 1440/1600 都在阈值之上）。
 * matchMedia 不可用的环境（单测 jsdom）一律 false，面板照常渲染。
 */
function useFoldFlag(query: string): boolean {
  const subscribe = useCallback((listener: () => void) => {
    if (typeof window === 'undefined' || typeof window.matchMedia !== 'function') return () => {}
    const media = window.matchMedia(query)
    media.addEventListener('change', listener)
    return () => media.removeEventListener('change', listener)
  }, [query])
  const getSnapshot = useCallback(() => (
    typeof window !== 'undefined' && typeof window.matchMedia === 'function' && window.matchMedia(query).matches
  ), [query])
  return useSyncExternalStore(subscribe, getSnapshot, () => false)
}

/** 任务参数设置页：参数卡就地编辑、侧栏搜索定位、任务级说明与启动开关；工具任务页改为挂日志面板。 */
export function TaskConfig() {
  const {instance = '', task = ''} = useParams()
  const {schema, t, ui, notify} = useApp()
  const connection = useConnection()
  const railVisibility = useSyncExternalStore(subscribeRailVisible, readRailVisible, readRailVisible)
  const schedulerPosition = useSyncExternalStore(subscribeSchedulerPosition, readSchedulerPosition, readSchedulerPosition)
  // 调度器列的宽度与总览页共用同一个持久化值，拖动任一处另一边跟着变。
  const layout = useSyncExternalStore(subscribeLayout, getLayout, getLayout)
  // 窄屏自动折叠：窄视口下固定宽的目录列与调度器列会把参数卡挤到读不了，
  // 分两档收起（目录先收、调度器后收），收起后从边缘浮标唤出抽屉。
  const directoryFolded = useFoldFlag('(min-width: 951px) and (max-width: 1319px)')
  const railFolded = useFoldFlag('(min-width: 951px) and (max-width: 1089px)')
  // 抽屉一次只开一个；窗口跨回宽档或用户手动隐藏调度器栏时自动收回。
  const [popout, setPopout] = useState<'directory' | 'rail' | null>(null)
  const [mobileRailOpen, setMobileRailOpen] = useState(false)
  useEffect(() => { setMobileRailOpen(false) }, [task])
  useEffect(() => {
    if (popout === 'directory' && !directoryFolded) setPopout(null)
    if (popout === 'rail' && (!railFolded || railVisibility !== 'shown')) setPopout(null)
  }, [popout, directoryFolded, railFolded, railVisibility])
  useEffect(() => {
    if (!popout) return
    const onKey = (event: KeyboardEvent) => { if (event.key === 'Escape') setPopout(null) }
    window.addEventListener('keydown', onKey)
    return () => window.removeEventListener('keydown', onKey)
  }, [popout])
  // 右列现在同时承载目录与调度器，进页面就要拉一份总览数据。
  const [railData, setRailData] = useInstanceOverview(instance, true)
  const [config, setConfig] = useState<Config>()
  const [search, setSearch] = useState('')
  const [error, setError] = useState('')
  const [busy, setBusy] = useState(false)
  const [confirmRun, setConfirmRun] = useState(false)
  const [expandedGroups, setExpandedGroups] = useState<Record<string, boolean>>({})
  const [batchBusyId, setBatchBusyId] = useState<string | null>(null)
  useEffect(() => { setExpandedGroups({}) }, [task])

  const queue = editor(`config:${instance}`)
  const {edits, storageError} = useSyncExternalStore(queue.subscribe, queue.getSnapshot, queue.getSnapshot)
  const startupQueue = editor(`startup:${instance}`)
  const startupEdits = useSyncExternalStore(startupQueue.subscribe, startupQueue.getSnapshot, startupQueue.getSnapshot)
  const [startupEnabled, setStartupEnabled] = useState<boolean>()
  const [startupRemember, setStartupRemember] = useState<boolean>()
  const reload = useCallback(async () => {
    try {
      setConfig(await api.request('config.get', {instance}))
      setError('')
    } catch (error) {
      setError((error as Error).message)
    }
  }, [instance, queue])

  // 字段保存成功后用服务端回传的整份配置替换本地副本，并清掉被服务端联动改写的旧已保存草稿。
  useEffect(() => {
    queue.onSaved = data => {
      const next = data as Config
      setConfig(next)
      queue.reconcile(path => {
        const [taskName, groupName, argName] = path.split('.')
        return taskName && groupName && argName ? next.values[taskName]?.[groupName]?.[argName] : undefined
      })
    }
    return () => { queue.onSaved = undefined }
  }, [queue])

  // 启动开关保存成功后用服务端回传的状态替换本地值，队列丢弃已保存条目后开关不回弹。
  useEffect(() => {
    startupQueue.onSaved = data => {
      const value = data as {enabled: boolean; remember: boolean}
      setStartupEnabled(value.enabled)
      setStartupRemember(value.remember)
    }
    return () => { startupQueue.onSaved = undefined }
  }, [startupQueue])

  useEffect(() => {
    if (connection !== 'ready' || task === 'FleetInfo') return
    let active = true
    void api.request('config.get', {instance}).then(value => {
      if (active) { setConfig(value); setError('') }
    }).catch(error => { if (active) setError(error.message) })
    return () => { active = false }
  }, [connection, instance, task, queue])
  // 开关状态取自部署层的运行列表，不在任务配置里。
  useEffect(() => {
    if (connection !== 'ready' || task !== 'Alas') return
    let active = true
    void api.request('startup.get', {instance}).then(value => {
      if (active) { setStartupEnabled(value.enabled); setStartupRemember(value.remember) }
    }).catch(error => { if (active) setError(error.message) })
    return () => { active = false }
  }, [connection, instance, task, startupQueue])

  async function run() {
    setBusy(true)
    try {
      await queue.settled()
      await api.request('tasks.run', {instance, task})
      notify(ui('task.started'))
    } catch (error) {
      setError((error as Error).message)
    } finally {
      setBusy(false)
      setConfirmRun(false)
    }
  }

  async function applyBatchChanges(entryId: string, changes: Array<{ path: string; value: Value }>) {
    if (!changes.length) return
    setBatchBusyId(entryId)
    try {
      await queue.settled()
      const next = await api.request('config.patch', {instance, changes})
      setConfig(next)
      queue.reconcile(path => {
        const [taskName, groupName, argName] = path.split('.')
        return taskName && groupName && argName ? next.values[taskName]?.[groupName]?.[argName] : undefined
      })
      setError('')
    } catch (error) {
      setError((error as Error).message)
    } finally {
      setBatchBusyId(null)
    }
  }

  // WarshipPilot: a task may word a shared group's field differently (e.g.
  // Scheduler.IntervalMinutes), so prefer translations.TaskArgs[task] first.
  const scopedText = (key: string) => {
    let value: unknown = (schema?.translations as Record<string, unknown> | undefined)?.TaskArgs
    for (const part of [task, ...key.split('.')]) value = value && typeof value === 'object' ? (value as Record<string, unknown>)[part] : undefined
    return typeof value === 'string' ? value : t(key)
  }
  const groups = schema?.args[task]
  const baseGroups = Object.entries(groups ?? {}).map(([group, fields]) => {
    const visibleFields = Object.entries(fields).filter(([arg, field]) => {
      const edit = edits[`${task}.${group}.${arg}`]
      const value = edit?.status === 'saved' ? edit.value : config?.values[task]?.[group]?.[arg] ?? field.value
      return isFieldVisible(arg, field, value)
    })
    return {group, entries: buildGroupEntries(task, group, visibleFields)}
  })
  const visibleGroups = baseGroups
    .map(({group, entries}) => ({group, visible: filterEntriesBySearch(entries, group, search, scopedText)}))
    .filter(({visible}) => visible.length)
  const baseGroupsRef = useRef(baseGroups)
  baseGroupsRef.current = baseGroups

  // 关卡候选跟随本任务当前（含未保存）选择的活动目录。
  const eventEdit = edits[`${task}.Campaign.Event`]
  const eventFolder = eventEdit ? eventEdit.value : config?.values[task]?.Campaign?.Event ?? groups?.Campaign?.Event?.value
  const stageSuggestions = typeof eventFolder === 'string' ? schema?.stages?.[eventFolder] : undefined

  const tool = Object.values(schema?.menu ?? {}).some(group => group.page === 'tool' && group.tasks.includes(task))
  // 指挥喵评分保留参数卡（评分来源、截图目录等），报告面板挂在参数卡上方。
  const scorePanel = task === 'MeowfficerScore' ? <MeowfficerScorePanel instance={instance}/> : null
  const showConfigToolbar = task !== 'FleetInfo' && Boolean(groups) && (visibleGroups.length > 0 || Boolean(search))

  // 侧栏搜索点进来的定位：字段要等配置加载、分组渲染完才存在，所以轮询等它出现。
  // 挂载时查一次，覆盖从别的任务跳过来的情形；订阅覆盖命中项就在本页的情形，那时路由没变。
  useEffect(() => {
    let find: number | undefined

    const locate = () => {
      const path = peekSearchTarget()
      if (!path || !path.startsWith(`${task}.`)) return
      if (find) window.clearInterval(find)
      let attempts = 0
      // 卡片命中给两段路径（任务.分组），配置项命中给三段；聚合项先展开再定位到目标控件。
      const segments = path.split('.')
      const isCard = segments.length <= 2
      const owner = isCard ? undefined : findCompactOwner(baseGroupsRef.current, task, path)
      if (owner?.kind === 'toggle-group') {
        setExpandedGroups(prev => (prev[owner.entryId] ? prev : {...prev, [owner.entryId]: true}))
      }
      const elementId = isCard ? `group-${segments[1]}` : (owner?.elementId ?? path)
      find = window.setInterval(() => {
        const field = document.getElementById(elementId)
        attempts += 1
        if (field) {
          window.clearInterval(find)
          find = undefined
          clearSearchTarget()
          const target = field.classList.contains('compact-chip') ? field : (field.closest('.field-row') ?? field)
          target.scrollIntoView({block: isCard ? 'start' : 'center'})
          target.classList.add('is-search-target')
          window.setTimeout(() => target.classList.remove('is-search-target'), 3000)
        } else if (attempts > 20) {
          // 等不到字段（被隐藏或该任务下没有这一项）就放弃，不再重试。
          window.clearInterval(find)
          find = undefined
          clearSearchTarget()
        }
      }, 150)
    }

    locate()
    const unsubscribe = subscribeSearchTarget(locate)
    return () => {
      unsubscribe()
      if (find) window.clearInterval(find)
    }
  }, [config, task])

  if (task === 'FleetInfo') return <FleetInfoPage key={instance}/>
  if (!config) return error ? <ErrorBox message={error} retry={reload} /> : <Loading />

  const modal = confirmRun && (
    <Modal title={ui('task.runTitle', {task: t(`Task.${task}.name`)})} onClose={() => setConfirmRun(false)}>
      <p>{ui('task.runWarning')}</p>
      <button className="button primary" disabled={busy} onClick={run}>
        <Play size={15} />{ui('task.confirmRun')}
      </button>
    </Modal>
  )

  const groupCards = <>{visibleGroups.map(({group, visible}) => (
    <section className="panel config-group" key={group} id={`group-${group}`}>
      <div className="panel-heading">
        <div>
          <span className="group-indicator" />
          <h2 data-text={scopedText(`${group}._info.name`)}>{scopedText(`${group}._info.name`)}</h2>
        </div>
      </div>
      {visible.map(({entry, matchedArgs, autoExpand}) => {
        if (entry.kind === 'preset-select') {
          return (
            <PresetSelectRow
              key={entry.id}
              task={task}
              group={group}
              entry={entry}
              edits={edits}
              configValues={config.values}
              scopedText={scopedText}
              onSelect={nextArg => queue.change(`${task}.${group}.${nextArg}`, true)}
            />
          )
        }
        if (entry.kind === 'toggle-group') {
          return (
            <CollapsibleToggleGroupRow
              key={entry.id}
              task={task}
              group={group}
              entry={entry}
              edits={edits}
              configValues={config.values}
              expanded={Boolean(expandedGroups[entry.id] || autoExpand)}
              matchedArgs={matchedArgs}
              batchBusy={batchBusyId === entry.id}
              connectionReady={connection === 'ready'}
              scopedText={scopedText}
              onToggleExpand={() => setExpandedGroups(prev => ({...prev, [entry.id]: !prev[entry.id]}))}
              onToggleItem={(arg, nextValue) => queue.change(`${task}.${group}.${arg}`, nextValue)}
              onBatchChange={changes => void applyBatchChanges(entry.id, changes)}
            />
          )
        }
        const {arg, definition} = entry
        const path = `${task}.${group}.${arg}`
        const field = {...definition, option: config.options?.[path] ?? definition.option}
        const edit = edits[path]
        const value = edit ? edit.value : config.values[task]?.[group]?.[arg] ?? field.value
        const label = scopedText(`${group}.${arg}.name`)
        const help = scopedText(`${group}.${arg}.help`)
        const readonly = ['disabled', 'readonly'].includes(field.display ?? '') || ['storage', 'stored', 'state', 'lock'].includes(field.type)
        // 「立刻运行」只对每个任务的调度时间有意义，其他时间字段（如仪表盘记录时间）不显示。
        const runNow = group === 'Scheduler' && arg === 'NextRun' && !readonly
        const clearProgress = path === 'OpsiExplore.OpsiExplore.ExploreProgress'
          || path === 'OpsiScheduling.OpsiSmartExplore.Progress'
        const isMultiline = ['textarea', 'task_priority', 'yaml', 'storage'].includes(field.type) || field.mode === 'yaml'

        return (
          <div className={`field-row ${isMultiline ? 'field-row-multiline' : ''}`} key={arg}>
            <div className="field-label">
              <label htmlFor={path}>
                {label}
                {readonly && <span className="small-label">{ui('task.readonly')}</span>}
              </label>
              {help && help !== 'help' && help !== arg && <p>{htmlToPlainText(help)}</p>}
              {/* 优先级调整直接跳到图形调度编辑器：它才是真正编排顺序的地方。 */}
              {task === 'General' && group === 'YukikazeTaskManager' && arg === 'TaskPriorityAdjustment' && <Link className="button secondary" to={`/i/${instance}/task/SchedulerProgram`}>{ui('nav.schedulerProgram')}</Link>}
              {/* 多行控件的提示跟标题同一行，浮在它右端。 */}
              {isMultiline && <EditStatus id={path} edit={edit} />}
            </div>
            <div className="field-control">
              {field.type === 'storage' ? (
                <StorageField value={value} disabled={false} onClear={() => queue.change(path, {})} />
              ) : (
                <FieldInput
                  id={path}
                  value={value}
                  mode={field.mode}
                  type={field.type === 'input' && typeof field.value === 'number' ? 'number' : field.type}
                  options={field.option}
                  disabled={readonly}
                  preserveText
                  // 实测心情重新输入同一值也要提交，建立新的校准时刻。
                  resubmitOnEdit={(group === 'Emotion' && /^Fleet[12]Value$/.test(arg)) || (group === 'PublicEmotion' && arg === 'FleetValue')}
                  invalid={edit?.status === 'error'}
                  label={label}
                  translateOption={option => t(`${group}.${arg}.${option}`)}
                  suggestions={group === 'Campaign' && arg === 'Name' ? stageSuggestions : undefined}
                  onChange={next => {
                    const {payload, text, error} = prepareValue(next, field)
                    queue.change(path, text ?? next, payload, error)
                  }}
                />
              )}
              {runNow && (
                <div className="field-actions">
                  <button type="button" className="button subtle icon-only" aria-label={ui('task.runNow')} title={ui('task.runNow')} disabled={connection !== 'ready'}
                    onClick={async () => {
                      setBusy(true)
                      try {
                        const result = await api.request('tasks.runNow', {instance, task})
                        // 已保存条目由编辑队列在显示期满后自行清除，这里只需换上服务端返回的配置。
                        setConfig(result)
                        notify(ui('task.started'))
                      } catch (error) {
                        setError((error as Error).message)
                      } finally {
                        setBusy(false)
                      }
                    }}><Play size={15}/></button>
                </div>
              )}
              {clearProgress && (
                <div className="field-actions">
                  <button type="button" className="button subtle icon-only" aria-label={ui('task.clearExploreProgress')}
                    title={ui('task.clearExploreProgressHelp')} disabled={connection !== 'ready' || edit?.status === 'saving'}
                    onClick={() => queue.change(path, '')}><RotateCcw size={15}/></button>
                </div>
              )}
              {!isMultiline && <EditStatus id={path} edit={edit} />}
            </div>
          </div>
        )
      })}
    </section>
  ))}
  {search && !visibleGroups.length && <Empty icon={<Search size={26} />} title={ui('task.noConfigFound')}>{ui('task.tryOtherKeyword')}</Empty>}
  </>

  const hasGroups = task !== 'FleetInfo' && Boolean(groups) && visibleGroups.length > 0
  // 只有紧凑主题把搜索框并进左列（跳转栏下方），其余主题保持标题下方的原样。
  // 启动开关挂在系统设置（Alas）任务页顶部；搜索时只显示匹配项。
  const startupPanel = task === 'Alas' && !search && <section className="panel config-group">
    <div className="panel-heading">
      <div>
        <span className="group-indicator"/>
        <h2>{ui('instance.startup')}</h2>
      </div>
    </div>
    <div className="field-row">
      <div className="field-label">
        <span className="field-name">{ui('instance.autoRun')}</span>
        <p>{ui('instance.autoRunHelp')}</p>
      </div>
      <div className="field-control">
        <FieldInput id="instance-startup" label={ui('instance.autoRun')} value={startupEdits.edits.enabled?.value ?? startupEnabled ?? false} disabled={startupEnabled === undefined} onChange={value => startupQueue.change('enabled', value)}/>
        <EditStatus id="instance-startup" edit={startupEdits.edits.enabled}/>
      </div>
    </div>
    <div className="field-row">
      <div className="field-label">
        <span className="field-name">{ui('instance.rememberRun')}</span>
        <p>{ui('instance.rememberRunHelp')}</p>
      </div>
      <div className="field-control">
        <FieldInput id="instance-remember" label={ui('instance.rememberRun')} value={startupEdits.edits.remember?.value ?? startupRemember ?? false} disabled={startupRemember === undefined} onChange={value => startupQueue.change('remember', value)}/>
        <EditStatus id="instance-remember" edit={startupEdits.edits.remember}/>
      </div>
    </div>
  </section>

  // 任务级说明（Task.<task>.help）：作为卡片列首卡，与参数卡同宽同层。
  const taskHelp = t(`Task.${task}.help`)
  const taskHelpBlock = taskHelp && taskHelp !== 'help' && !taskHelp.startsWith('Task.')
    ? <section className="panel task-help-panel"><p className="task-help">{htmlToPlainText(taskHelp)}</p></section>
    : null

  const groupCardsBlock = <div className="config-groups">{taskHelpBlock}{startupPanel}{task === 'Alas' && !search && <AccountPanel key={instance} instance={instance}/>} {groupCards}</div>
  const groupNav = <nav className="group-nav">
    {visibleGroups.map(({group}) => (
      <a
        key={group}
        href={`#group-${group}`}
        onClick={event => {
          event.preventDefault()
          const target = document.getElementById(`group-${group}`)
          if (target) smoothScrollToElement(target)
        }}
      >
        {scopedText(`${group}._info.name`)}
      </a>
    ))}
  </nav>

  // 目录与调度器是两列，不是一栏里的两块：目录常驻设置区右侧，调度器独占一列。
  // 调度器列就是总览页那一个 ModernRail，不换外壳、不套 panel；
  // 停靠边与显隐都来自界面设置（schedulerPositionPrefs / railPrefs）。
  const directory = <aside className="task-config-directory task-rail-directory instance-page-rail" aria-label={ui('task.groupNav')} onContextMenu={event => event.preventDefault()}>
    <div className="rail-section-heading">
      <div><ListTree size={15}/><span>{ui('task.groupNav')}</span></div>
      {popout === 'directory' && <button type="button" className="icon-button rail-pop-close" aria-label={ui('nav.close')} onClick={() => setPopout(null)}><X size={15}/></button>}
    </div>
    {groupNav}
  </aside>

  const rail = <ModernRail instance={instance} data={railData} onData={setRailData}/>

  const configToolbar = showConfigToolbar && <div className="config-toolbar">
      <div className="input-icon">
        <Search size={17} />
        <Input placeholder={ui('task.searchConfigPlaceholder')} aria-label={ui('task.searchConfig')} value={search} onChange={event => setSearch(event.target.value)}/>
      </div>
    </div>

  const head = <>
    {error && <ErrorBox message={error} retry={reload} />}
    {storageError && <ErrorBox message={storageError} />}
    {configToolbar}
  </>

  const groupsSection = !hasGroups ? (
    <>{taskHelpBlock}{(search || !tool) && <Empty icon={<Settings2 size={30} />} title={ui(search ? 'task.noConfigFound' : 'task.noConfig')}>
      {search ? ui('task.tryOtherKeyword') : ui('task.viewRelated')}
    </Empty>}</>
  ) : groupCardsBlock

  const toolPanel = task === 'OpsiSimulator'
    ? <OpsiSimulatorPanel key={instance} instance={instance} beforeStart={() => queue.settled()}/>
    : tool && <section className="panel tool-log-panel" aria-label={ui('monitor.logs')}>
    <div className="panel-heading">
      <div><Terminal size={18}/><h2>{ui('monitor.logs')}</h2></div>
      <button className="button primary" onClick={() => setConfirmRun(true)} disabled={busy || connection !== 'ready'}>
        <Play size={16}/>{ui('task.runTool')}
      </button>
    </div>
    <LogPanel />
  </section>

  // 现代版式的任务详细设置：参数卡在中列，目录与调度器各占一列，页名由顶栏居中显示。
  // 调度器列的宽度沿用总览页那套 `--modern-rail-width`，边上挂同一个拖拽把手。
  return <>
    <div
      className={`task-config-page task-config-modern${schedulerPosition === 'left' ? ' rail-left' : ''}${railVisibility === 'hidden' ? ' rail-hidden' : ''}${popout ? ` pop-${popout}` : ''}${mobileRailOpen ? ' mobile-rail-open' : ''}`}
      style={layout.railWidth ? ({'--modern-rail-width': `${layout.railWidth}px`} as CSSProperties) : undefined}
    >
      <h1 className="modern-sr-title">{t(`Task.${task}.name`)}</h1>
      <div className="task-config-settings">
        {/* 换任务时重挂内容列，触发该任务的卡片入场。 */}
        <div className="task-config-settings-inner" key={task}>{head}{groupsSection}{scorePanel}{toolPanel}</div>
      </div>
      {directory}
      {railVisibility === 'shown' && <button type="button" className="mobile-rail-toggle" aria-expanded={mobileRailOpen} aria-controls="task-config-scheduler" onClick={() => setMobileRailOpen(open => !open)}><ListTree size={18}/>{mobileRailOpen ? '收起运行状态与任务计划' : '查看运行状态与任务计划'}</button>}
      <div id="task-config-scheduler" className="task-config-rail-slot" aria-label={ui('scheduler.rail')}>
        <div className="instance-page-rail-wrap">
          {rail}
          <ModernRailResizeHandle side={schedulerPosition}/>
          {popout === 'rail' && <button type="button" className="icon-button rail-pop-close rail-pop-close-rail" aria-label={ui('nav.close')} onClick={() => setPopout(null)}><X size={15}/></button>}
        </div>
      </div>
      {/* 窄屏折叠后的边缘浮标：唤出对应侧列的抽屉；手动隐藏调度器栏（界面设置）时不给浮标 */}
      {directoryFolded && <button type="button" className="rail-fold-chip rail-fold-chip-directory" aria-label={ui('task.groupNav')} title={ui('task.groupNav')} aria-expanded={popout === 'directory'} onClick={() => setPopout(current => current === 'directory' ? null : 'directory')}><ListTree size={16}/></button>}
      {railFolded && railVisibility === 'shown' && <button type="button" className={`rail-fold-chip rail-fold-chip-rail${schedulerPosition === 'left' ? ' chip-left' : ' chip-right'}`} aria-label={ui('scheduler.rail')} title={ui('scheduler.rail')} aria-expanded={popout === 'rail'} onClick={() => setPopout(current => current === 'rail' ? null : 'rail')}>{schedulerPosition === 'left' ? <PanelLeft size={16}/> : <PanelRight size={16}/>}</button>}
      {popout && <div className="task-config-pop-backdrop" onClick={() => setPopout(null)}/>}
    </div>
    {modal}
  </>
}
