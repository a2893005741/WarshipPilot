/**
 * @fileoverview 服务端版本 / 前端构建指纹变化监听与无感自动刷新。
 */

export interface VersionInfo {
  serverCommit?: string | null
  frontendHash?: string | null
}

const RELOADED_KEY = 'warship.reloadedVersion'
const CHUNK_RELOAD_AT_KEY = 'warship.chunkReloadAt'
const CHUNK_RELOAD_COOLDOWN_MS = 15000

export function makeVersionKey(info: VersionInfo): string {
  const commit = (info.serverCommit ?? '').trim()
  const hash = (info.frontendHash ?? '').trim()
  if (!commit && !hash) return ''
  return `${hash}@${commit}`
}

interface StorageLike {
  getItem: (key: string) => string | null
  setItem: (key: string, value: string) => void
}

function defaultStorage(): StorageLike | null {
  try {
    return typeof window !== 'undefined' ? window.sessionStorage : null
  } catch {
    return null
  }
}

export class VersionReloadController {
  private baseline = ''
  private pending = false

  constructor(
    private reloadFn: () => void = () => { window.location.reload() },
    private storageProvider: () => StorageLike | null = defaultStorage,
    private delayMs = 250,
    private nowFn: () => number = () => Date.now(),
  ) {}

  getBaseline(): string {
    return this.baseline
  }

  observe(info: VersionInfo, onReloading?: () => void): boolean {
    const key = makeVersionKey(info)
    if (!key || this.pending) return false
    if (!this.baseline) {
      this.baseline = key
      return false
    }
    if (key === this.baseline) return false

    const storage = this.storageProvider()
    try {
      if (storage?.getItem(RELOADED_KEY) === key) {
        this.baseline = key
        return false
      }
      storage?.setItem(RELOADED_KEY, key)
    } catch {
      /* sessionStorage 不可用时仍执行一次刷新。 */
    }

    this.pending = true
    onReloading?.()
    if (this.delayMs <= 0) {
      this.reloadFn()
    } else {
      setTimeout(() => this.reloadFn(), this.delayMs)
    }
    return true
  }

  reloadForChunkError(): boolean {
    if (this.pending) return false
    const now = this.nowFn()
    const storage = this.storageProvider()
    try {
      const last = Number(storage?.getItem(CHUNK_RELOAD_AT_KEY) ?? '0')
      if (Number.isFinite(last) && last > 0 && now - last < CHUNK_RELOAD_COOLDOWN_MS) {
        return false
      }
      storage?.setItem(CHUNK_RELOAD_AT_KEY, String(now))
    } catch {
      /* 忽略存储异常 */
    }
    this.pending = true
    this.reloadFn()
    return true
  }
}

export const versionReload = new VersionReloadController()

let chunkListenerInstalled = false

export function installChunkErrorAutoReload(): void {
  if (chunkListenerInstalled || typeof window === 'undefined') return
  chunkListenerInstalled = true
  window.addEventListener('vite:preloadError', event => {
    if (versionReload.reloadForChunkError()) {
      event.preventDefault()
    }
  })
}
