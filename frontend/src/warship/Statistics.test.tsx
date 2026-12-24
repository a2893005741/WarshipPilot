// @vitest-environment jsdom
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { MemoryRouter, Route, Routes } from 'react-router-dom'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { AppContext, type AppContextValue } from '../app/context'
import { translateUi } from '../i18n'
import { Statistics } from './Statistics'

class MockResizeObserver {
  observe() {}
  unobserve() {}
  disconnect() {}
}
vi.stubGlobal('ResizeObserver', MockResizeObserver)

vi.mock('echarts/core', () => ({
  use: vi.fn(),
  getInstanceByDom: vi.fn(() => null),
  init: vi.fn(() => ({
    setOption: vi.fn(),
    resize: vi.fn(),
    dispose: vi.fn(),
  })),
}))

const mockRequest = vi.fn()
vi.mock('../api/client', () => ({
  api: {
    request: (...args: unknown[]) => mockRequest(...args),
  },
}))

function createMockContext(): AppContextValue {
  return {
    instancesLoaded: true,
    instances: [{name: '舰R', status: 'stopped', serial: '', server: 'cn'}],
    refresh: async () => {},
    t: (key: string) => key,
    ui: (key, params) => translateUi('zh-CN', key, params),
    notify: () => {},
    previewEnabled: false,
    setPreviewEnabled: () => {},
    theme: 'modern-light',
    setTheme: () => {},
    material: 'glass',
    setMaterial: () => {},
    resolvedMode: 'light',
    customPalettes: [],
    saveCustomPalette: () => {},
    deleteCustomPalette: () => {},
    language: 'zh-CN',
    setLanguage: () => {},
  }
}

describe('Statistics 统计页', () => {
  beforeEach(() => {
    localStorage.clear()
    mockRequest.mockReset()
    mockRequest.mockImplementation(async (method: string) => {
      if (method === 'warship.stats.overview') {
        return {
          latest: {
            fuel: 3200000, ammo: 3700000, steel: 3400000, bauxite: 3900000,
            precision: 'approx', source: 'home_header', recordedAt: '2026-12-23T01:00:00Z',
            display: {fuel: '~3.2M', ammo: '~3.7M', steel: '~3.4M', bauxite: '~3.9M'},
          },
          resources: [
            {name: 'Fuel', label: '油料', value: 3200000, display: '~3.2M', precision: 'approx', record: '2026-12-23T01:00:00Z'},
            {name: 'Ammo', label: '弹药', value: 3700000, display: '~3.7M', precision: 'approx', record: '2026-12-23T01:00:00Z'},
            {name: 'Steel', label: '钢材', value: 3400000, display: '~3.4M', precision: 'approx', record: '2026-12-23T01:00:00Z'},
            {name: 'Bauxite', label: '铝材', value: 3900000, display: '~3.9M', precision: 'approx', record: '2026-12-23T01:00:00Z'},
          ],
          today: {count: 2, greatCount: 2, greatRate: 100, fuel: 369, ammo: 309, steel: 140, bauxite: 98, total: 916, items: {fast_repair: 4, ship_blueprint: 1}},
          last24h: {count: 2, greatCount: 2, greatRate: 100, fuel: 369, ammo: 309, steel: 140, bauxite: 98, total: 916, items: {fast_repair: 4, ship_blueprint: 1}},
          delta: {fuel: 200000, ammo: 100000, steel: 200000, bauxite: 100000},
          series: [
            {time: '2026-12-22T01:00:00Z', fuel: 3000000, ammo: 3600000, steel: 3200000, bauxite: 3800000, precision: 'approx'},
            {time: '2026-12-23T01:00:00Z', fuel: 3200000, ammo: 3700000, steel: 3400000, bauxite: 3900000, precision: 'approx'},
          ],
          exactDetailSupported: false,
        }
      }
      if (method === 'warship.stats.expeditions') {
        return {
          summary: {count: 2, greatCount: 2, greatRate: 100, fuel: 369, ammo: 309, steel: 140, bauxite: 98, total: 916, items: {ship_blueprint: 1}},
          daily: [{date: '2026-12-23', count: 2, greatCount: 2, fuel: 369, ammo: 309, steel: 140, bauxite: 98, total: 916, items: {ship_blueprint: 1}}],
          records: [
            {id: 1, time: '2026-12-23T01:00:00Z', date: '2026-12-23', expeditionId: '2-1', chapter: 2, slot: 1, name: '护航任务', greatSuccess: true, fuel: 264, ammo: 309, steel: 35, bauxite: 35, total: 643, itemId: 'ship_blueprint', itemName: '舰船蓝图', itemCount: 1},
          ],
          totalRecords: 1,
          expeditionOptions: [{id: '2-1', name: '护航任务', count: 1}],
        }
      }
      if (method === 'warship.stats.refreshExact') {
        return {
          reading: {fuel: 3306389, ammo: 3770196, steel: 3539236, bauxite: 3992941, precision: 'exact', source: 'resource_detail'},
          overview: {instance: '舰R', revision: 'r1', status: 'stopped', tasks: [], resources: [], emulator: {}},
        }
      }
      return {
        mode: 'normal',
        extraBonus: 1,
        multiplier: 1,
        actual24hSummary: {count: 1, greatCount: 1, greatRate: 100, fuel: 264, ammo: 309, steel: 35, bauxite: 35, total: 643, items: {ship_blueprint: 1}},
        actual24h: [
          {expeditionId: '2-1', chapter: 2, slot: 1, name: '护航任务', count: 1, greatCount: 1, greatRate: 100, fuel: 264, ammo: 309, steel: 35, bauxite: 35, total: 643, items: {ship_blueprint: 1}, avgFuel: 264, avgAmmo: 309, avgSteel: 35, avgBauxite: 35, avgTotal: 643},
        ],
        hourly24: [
          {hour: '12-23 01:00', label: '01:00', count: 1, greatCount: 1, fuel: 264, ammo: 309, steel: 35, bauxite: 35, total: 643, items: {ship_blueprint: 1}},
        ],
        activeExpeditions: {expeditionIds: ['2-1'], updatedAt: '2026-12-23T01:00:00Z'},
        calibratedCount: 1,
        totalCatalogCount: 37,
        theory24h: [
          {
            expeditionId: '10-1', chapter: 10, slot: 1, name: '前沿侦测任务', durationMinutes: 360, runsPer24h: 4,
            baseFuel: 120, baseAmmo: 0, baseSteel: 600, baseBauxite: 400,
            itemId: 'fast_repair', itemName: '快速修理工具', baseItemCount: 1, greatItemCount: 4,
            normalItemDropNote: '无数据', flagshipLevel: 100, admiralExp: 370,
            recommendedFleet: '轻巡/贝亚恩/防巡/1驱逐/潜艇/1战列',
            fleetSegments: [
              {text: '轻巡', required: false},
              {text: '贝亚恩', required: false},
              {text: '防巡', required: false},
              {text: '1驱逐', required: true},
              {text: '潜艇', required: false},
              {text: '1战列', required: true},
            ],
            defaultEngineeringBonus: 0.25, defaultTenryuuBonus: 0.08, defaultTatsutaCntBonus: 0, defaultBearnBonus: 0.07,
            topEngineeringBonus: 0.3, topEquipBonus: 0.35, topRecommendedFleet: '轻巡/贝亚恩/防巡/1驱逐/导巡/1战列',
            dailyFuel: 480, dailyAmmo: 0, dailySteel: 2400, dailyBauxite: 1600, dailyTotal: 4480,
            calibrated: false, actualCount: 0, actualGreatCount: 0, actualGreatRate: 0,
            actualFuel: 0, actualAmmo: 0, actualSteel: 0, actualBauxite: 0, actualTotal: 0,
            actualItems: {}, actualItemCount: 0, achievementRate: 0,
            observedCount: 0, observedAvgFuel: null, observedAvgAmmo: null, observedAvgSteel: null, observedAvgBauxite: null,
            observedAvgTotal: null, observed24hEstimate: null,
          },
          {
            expeditionId: '2-1', chapter: 2, slot: 1, name: '护航任务', durationMinutes: 120, runsPer24h: 12,
            baseFuel: 150, baseAmmo: 175, baseSteel: 20, baseBauxite: 20,
            itemId: 'ship_blueprint', itemName: '舰船蓝图', baseItemCount: 1, greatItemCount: 1,
            normalItemDropNote: '30%船图*1', flagshipLevel: 5, admiralExp: 50,
            recommendedFleet: '1轻巡/贝亚恩/防巡/2驱逐/潜艇',
            fleetSegments: [
              {text: '1轻巡', required: true},
              {text: '贝亚恩', required: false},
              {text: '防巡', required: false},
              {text: '2驱逐', required: true},
              {text: '潜艇', required: false},
            ],
            defaultEngineeringBonus: 0.25, defaultTenryuuBonus: 0.08, defaultTatsutaCntBonus: 0, defaultBearnBonus: 0.07,
            topEngineeringBonus: 0.3, topEquipBonus: 0.05, topRecommendedFleet: '1轻巡/贝亚恩/防巡/2驱逐/导巡',
            dailyFuel: 1800, dailyAmmo: 2100, dailySteel: 240, dailyBauxite: 240, dailyTotal: 4380,
            calibrated: true, actualCount: 1, actualGreatCount: 1, actualGreatRate: 100,
            actualFuel: 264, actualAmmo: 309, actualSteel: 35, actualBauxite: 35, actualTotal: 643,
            actualItems: {ship_blueprint: 1}, actualItemCount: 1, achievementRate: 14.7,
            observedCount: 1, observedAvgFuel: 264, observedAvgAmmo: 309, observedAvgSteel: 35, observedAvgBauxite: 35,
            observedAvgTotal: 643, observed24hEstimate: 7716,
          },
        ],
      }
    })
  })

  afterEach(cleanup)

  it('展示四项资源汇总、每日流水及 24h 理论/实测排行', async () => {
    render(
      <AppContext.Provider value={createMockContext()}>
        <MemoryRouter initialEntries={['/i/%E8%88%B0R/statistics']}>
          <Routes>
            <Route path="/i/:instance/statistics" element={<Statistics />}/>
          </Routes>
        </MemoryRouter>
      </AppContext.Provider>
    )

    expect(await screen.findByText('今日远征收益')).toBeTruthy()
    expect(screen.getByText('~3.2M')).toBeTruthy()
    expect(screen.getAllByText('+916').length).toBeGreaterThan(0)
    expect(screen.getAllByText('快速修理工具').length).toBeGreaterThan(0)
    expect(screen.getAllByText('×4').length).toBeGreaterThan(0)

    fireEvent.click(screen.getByRole('tab', {name: '每日汇总与单次流水'}))
    expect(await screen.findByText('2-1 护航任务')).toBeTruthy()
    expect(screen.getAllByText('大成功').length).toBeGreaterThan(0)
    expect(screen.getAllByText('舰船蓝图').length).toBeGreaterThan(0)

    fireEvent.click(screen.getByRole('tab', {name: '各远征 24h 总收益'}))
    expect(await screen.findByText('10-1 前沿侦测任务')).toBeTruthy()
    expect(screen.getByText('已校准')).toBeTruthy()
    expect(screen.getByText('4 队远征组合 24 小时总收益计算器（已选 1 / 4）')).toBeTruthy()
    expect(screen.getAllByText('快速修理工具').length).toBeGreaterThan(0)

    // Select 10-1 into the 4-squad calculator -> 4380 + 4480 = +8,860
    fireEvent.click(screen.getByRole('checkbox', {name: '选择 10-1 前沿侦测任务'}))
    expect(screen.getByText('4 队远征组合 24 小时总收益计算器（已选 2 / 4）')).toBeTruthy()
    expect(screen.getByText('+8,860')).toBeTruthy()

    // Switch filter to actual-only
    fireEvent.click(screen.getByRole('button', {name: '仅实测 (1)'}))
    expect(screen.queryByRole('checkbox', {name: '选择 10-1 前沿侦测任务'})).toBeNull()
    fireEvent.click(screen.getByRole('button', {name: '全部 (2)'}))

    fireEvent.click(screen.getByRole('button', {name: '大成功 (1.5×)'}))
    await waitFor(() => {
      expect(mockRequest).toHaveBeenCalledWith('warship.stats.expedition24h', {
        instance: '舰R',
        mode: 'great',
        extra_bonus: 1,
      })
    })

    fireEvent.click(screen.getByRole('button', {name: '读取精确库存'}))
    await waitFor(() => {
      expect(mockRequest).toHaveBeenCalledWith('warship.stats.refreshExact', {instance: '舰R'})
    })

    // 切换到「远征规划与排行」页签并测试加权排名、预设、日夜规划与加成速查
    fireEvent.click(screen.getByRole('tab', {name: '远征规划与排行'}))
    expect(await screen.findByText('远征计算器与加权排行')).toBeTruthy()
    expect(screen.getByText('10-1 前沿侦测任务')).toBeTruthy()
    expect(screen.getByText('2-1 护航任务')).toBeTruthy()

    // 切换到 NGA 顶配预设（10-1 含 35% 装备与 30% 工程局）
    fireEvent.click(screen.getByRole('button', {name: 'NGA 顶配含装备'}))
    expect(screen.getAllByText(/12,788/).length).toBeGreaterThan(0)

    // 修改油权重
    const fuelWeightInput = screen.getByLabelText('油料权重') as HTMLInputElement
    fireEvent.change(fuelWeightInput, {target: {value: '2'}})
    expect(fuelWeightInput.value).toBe('2')

    // 切换到 4 队日夜规划与对比，保存自定义方案
    fireEvent.click(screen.getByRole('tab', {name: '4 队日夜规划与对比'}))
    expect(await screen.findByText(/4 队日夜分段规划/)).toBeTruthy()
    const planInput = screen.getByPlaceholderText('给当前 4 队方案命名（留空自动生成）')
    fireEvent.change(planInput, {target: {value: '测试方案A'}})
    fireEvent.click(screen.getByRole('button', {name: '保存为对比方案'}))
    expect(screen.getByText('测试方案A')).toBeTruthy()

    // 切换到加成速查与路线思路
    fireEvent.click(screen.getByRole('tab', {name: '加成速查与路线思路'}))
    expect(await screen.findByText('工程局远征收益加成表')).toBeTruthy()
    expect(screen.getByText('CNT巡洋舰')).toBeTruthy()
  })
})
