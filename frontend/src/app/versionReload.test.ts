import { describe, expect, it, vi } from 'vitest'
import { VersionReloadController, makeVersionKey } from './versionReload'

function createMemoryStorage() {
  const map = new Map<string, string>()
  return {
    getItem: (k: string) => map.get(k) ?? null,
    setItem: (k: string, v: string) => { map.set(k, v) },
  }
}

describe('VersionReloadController 自动刷新控制', () => {
  it('空版本信息不触发刷新，首次观察只记录基线', () => {
    const reload = vi.fn()
    const storage = createMemoryStorage()
    const ctrl = new VersionReloadController(reload, () => storage, 0)

    expect(makeVersionKey({serverCommit: '', frontendHash: ''})).toBe('')
    expect(ctrl.observe({serverCommit: '', frontendHash: ''})).toBe(false)
    expect(ctrl.observe({serverCommit: 'abc123', frontendHash: 'hash1'})).toBe(false)
    expect(ctrl.getBaseline()).toBe('hash1@abc123')
    expect(ctrl.observe({serverCommit: 'abc123', frontendHash: 'hash1'})).toBe(false)
    expect(reload).not.toHaveBeenCalled()
  })

  it('frontendHash 或 serverCommit 变化时触发一次刷新，且同版本防无限循环', () => {
    const reload = vi.fn()
    const onReloading = vi.fn()
    const storage = createMemoryStorage()
    const ctrl1 = new VersionReloadController(reload, () => storage, 0)

    ctrl1.observe({serverCommit: 'c1', frontendHash: 'h1'})
    expect(ctrl1.observe({serverCommit: 'c2', frontendHash: 'h2'}, onReloading)).toBe(true)
    expect(onReloading).toHaveBeenCalledTimes(1)
    expect(reload).toHaveBeenCalledTimes(1)

    // 模拟页面刷新后重建控制器但收到同一个新版本目标
    const reload2 = vi.fn()
    const ctrl2 = new VersionReloadController(reload2, () => storage, 0)
    ctrl2.observe({serverCommit: 'c1', frontendHash: 'h1'})
    expect(ctrl2.observe({serverCommit: 'c2', frontendHash: 'h2'})).toBe(false)
    expect(reload2).not.toHaveBeenCalled()
  })

  it('vite:preloadError 触发分块自愈刷新且 15 秒冷却内不重复刷新', () => {
    let now = 100000
    const reload = vi.fn()
    const storage = createMemoryStorage()
    const ctrl1 = new VersionReloadController(reload, () => storage, 0, () => now)
    expect(ctrl1.reloadForChunkError()).toBe(true)
    expect(reload).toHaveBeenCalledTimes(1)

    const reload2 = vi.fn()
    const ctrl2 = new VersionReloadController(reload2, () => storage, 0, () => now + 5000)
    expect(ctrl2.reloadForChunkError()).toBe(false)
    expect(reload2).not.toHaveBeenCalled()

    const ctrl3 = new VersionReloadController(reload2, () => storage, 0, () => now + 20000)
    expect(ctrl3.reloadForChunkError()).toBe(true)
    expect(reload2).toHaveBeenCalledTimes(1)
  })
})
