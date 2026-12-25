/**
 * @fileoverview 版本更新状态与检查 Hook；检测到服务端或前端产物变更时自动刷新页面。
 */

import { useCallback, useContext, useEffect, useState } from 'react'
import { api } from '../api/client'
import type { UpdateStatus } from '../api/types'
import { AppContext, useConnection } from './context'
import { versionReload } from './versionReload'

/**
 * 轮询版本更新状态并支持手动刷新。
 *
 * 连接就绪后空闲时每 3 秒拉取一次 `updater.status`，更新进行中缩短为 1 秒；
 * 同时监听 WebSocket `session` 握手与状态中的版本指纹，变更时自动刷新界面。
 */
export function useUpdater() {
  const connection = useConnection()
  const app = useContext(AppContext)
  const notify = app?.notify
  const [data, setData] = useState<UpdateStatus>()
  const [error, setError] = useState('')
  const [generation, setGeneration] = useState(0)
  const refresh = useCallback(() => setGeneration(value => value + 1), [])

  useEffect(() => {
    return api.onEvent(event => {
      if (event.topic !== 'session' || !event.data || typeof event.data !== 'object') return
      const payload = event.data as {serverCommit?: string; frontendHash?: string}
      versionReload.observe(
        {serverCommit: payload.serverCommit, frontendHash: payload.frontendHash},
        () => notify?.('已更新至新版本，正在自动刷新界面…'),
      )
    })
  }, [notify])

  useEffect(() => {
    if (connection !== 'ready') return
    let active = true
    let timer: ReturnType<typeof setTimeout>
    async function poll() {
      let interval = 3000
      try {
        const value = await api.request('updater.status', {})
        if (active) {
          setData(value)
          setError('')
          const updating = Boolean(
            value.busy || value.state === 'apply' || value.state === 'wait' || value.state === 'reload',
          )
          api.setFastReconnect(updating)
          if (updating) interval = 1000
          versionReload.observe(
            {serverCommit: value.localHead, frontendHash: value.frontendHash},
            () => notify?.('已更新至新版本，正在自动刷新界面…'),
          )
        }
      } catch (error) {
        if (active) setError((error as Error).message)
      }
      if (active) timer = setTimeout(poll, interval)
    }
    void poll()
    return () => {
      active = false
      clearTimeout(timer)
    }
  }, [connection, generation, notify])

  return {data, error, refresh}
}

/** useUpdater 的返回类型，经路由 Outlet 上下文传给 /updater 页消费。 */
export type UpdaterState = ReturnType<typeof useUpdater>
