// @vitest-environment jsdom
import { cleanup, fireEvent, render, screen } from '@testing-library/react'
import { afterEach, expect, it, vi } from 'vitest'
import DeviceMethods, {type DeviceState} from './DeviceMethods'

vi.mock('./context', () => ({fullTime: String}))
vi.mock('../app/context', () => ({useApp: () => ({ui: (key: string) => key})}))
afterEach(cleanup)

it('显示已保存的恢复开关并随设备设置提交', () => {
  const api = vi.fn().mockResolvedValue({})
  const device: DeviceState = {
    screenshot_method: 'ADB', control_method: 'ADB', mumu_path: '', auto_restart_emulator: true, auto_restart_game: true,
    screenshot_methods: ['ADB'], control_methods: ['ADB'], ready: false, error: '',
    benchmark: {running: false, kind: '', progress: '', error: '', results: {}},
  }
  render(<DeviceMethods api={api} device={device} serial="" connectError="" connected={false}
    onChanged={vi.fn()} onError={vi.fn()} />)
  const emulatorCheck = screen.getByRole('checkbox', {name: '崩溃后自动重启'}) as HTMLInputElement
  const gameCheck = screen.getByRole('checkbox', {name: '重试失败后自动重启游戏'}) as HTMLInputElement
  expect(emulatorCheck.checked).toBe(true)
  expect(gameCheck.checked).toBe(true)
  fireEvent.click(emulatorCheck)
  fireEvent.click(gameCheck)
  fireEvent.click(screen.getByRole('button', {name: '保存并重新初始化'}))
  expect(api).toHaveBeenCalledWith('device-config', {
    screenshot_method: 'ADB', control_method: 'ADB', mumu_path: '', auto_restart_emulator: false, auto_restart_game: false,
  })
})
