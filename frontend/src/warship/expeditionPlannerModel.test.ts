import { describe, expect, it } from 'vitest'
import type { WarshipExpedition24hTheory } from '../api/types'
import {
  buildRankedExpeditionRows,
  calcExpeditionPlanRow,
  calcSquadScheduleSummary,
  checkSegmentDuration,
  DEFAULT_PLANNER_CONFIG,
  FALLBACK_PLANNER_REFERENCE,
  getPresetBaseGreatRate,
  type PlannerGlobalConfig,
  type SquadSchedule,
} from './expeditionPlannerModel'

function makeTheory(overrides: Partial<WarshipExpedition24hTheory> & {expeditionId: string; durationMinutes: number}): WarshipExpedition24hTheory {
  const [ch, sl] = overrides.expeditionId.split('-').map(Number)
  return {
    chapter: ch || 1,
    slot: sl || 1,
    name: overrides.name ?? overrides.expeditionId,
    runsPer24h: Number((1440 / overrides.durationMinutes).toFixed(2)),
    baseFuel: 0,
    baseAmmo: 0,
    baseSteel: 0,
    baseBauxite: 0,
    itemId: '',
    itemName: '',
    baseItemCount: 0,
    greatItemCount: 0,
    normalItemDropNote: '',
    flagshipLevel: 1,
    admiralExp: 0,
    recommendedFleet: '',
    fleetSegments: [],
    defaultEngineeringBonus: 0,
    defaultTenryuuBonus: 0.08,
    defaultTatsutaCntBonus: 0,
    defaultBearnBonus: 0.07,
    topEngineeringBonus: null,
    topEquipBonus: 0,
    topRecommendedFleet: '',
    dailyFuel: 0,
    dailyAmmo: 0,
    dailySteel: 0,
    dailyBauxite: 0,
    dailyTotal: 0,
    calibrated: false,
    actualCount: 0,
    actualGreatCount: 0,
    actualGreatRate: 0,
    actualFuel: 0,
    actualAmmo: 0,
    actualSteel: 0,
    actualBauxite: 0,
    actualTotal: 0,
    actualItems: {},
    actualItemCount: 0,
    achievementRate: 0,
    observedCount: 0,
    observedAvgFuel: null,
    observedAvgAmmo: null,
    observedAvgSteel: null,
    observedAvgBauxite: null,
    observedAvgTotal: null,
    observed24hEstimate: null,
    ...overrides,
  }
}

const SAMPLE_CATALOG: WarshipExpedition24hTheory[] = [
  makeTheory({
    expeditionId: '1-1', name: '舰炮演练', durationMinutes: 15,
    baseAmmo: 30, admiralExp: 10, defaultEngineeringBonus: 0.30,
  }),
  makeTheory({
    expeditionId: '2-1', name: '护航任务', durationMinutes: 120,
    baseFuel: 150, baseAmmo: 175, baseSteel: 20, baseBauxite: 20,
    itemId: 'ship_blueprint', itemName: '舰船蓝图', baseItemCount: 1, greatItemCount: 1,
    admiralExp: 50, defaultEngineeringBonus: 0.25, topEngineeringBonus: 0.30, topEquipBonus: 0.05,
  }),
  makeTheory({
    expeditionId: '5-4', name: '夜间强袭作战', durationMinutes: 120,
    baseSteel: 200, itemId: 'fast_repair', itemName: '快速修理工具', baseItemCount: 1, greatItemCount: 2,
    admiralExp: 200, defaultEngineeringBonus: 0.05, defaultTenryuuBonus: 0, defaultBearnBonus: 0,
  }),
  makeTheory({
    expeditionId: '8-3', name: '特遣舰队巡航', durationMinutes: 480,
    baseFuel: 700, baseAmmo: 600, itemId: 'ship_blueprint', itemName: '舰船蓝图', baseItemCount: 1, greatItemCount: 2,
    admiralExp: 310, defaultEngineeringBonus: 0.20, defaultTatsutaCntBonus: 0.09,
  }),
  makeTheory({
    expeditionId: '9-2', name: '后勤运输任务', durationMinutes: 180,
    baseAmmo: 30, baseSteel: 70, baseBauxite: 270, itemId: 'fast_repair', itemName: '快速修理工具', baseItemCount: 1, greatItemCount: 2,
    admiralExp: 340, defaultEngineeringBonus: 0.25,
  }),
  makeTheory({
    expeditionId: '9-3', name: '航空补给任务', durationMinutes: 240,
    baseFuel: 90, baseBauxite: 420, itemId: 'fast_build', itemName: '快速建造工具', baseItemCount: 1, greatItemCount: 3,
    admiralExp: 350, defaultEngineeringBonus: 0.25,
  }),
  makeTheory({
    expeditionId: '9-4', name: '后勤整备任务', durationMinutes: 240,
    baseFuel: 450, baseSteel: 550, baseBauxite: 30, itemId: 'equipment_blueprint', itemName: '装备蓝图', baseItemCount: 1, greatItemCount: 3,
    admiralExp: 360, defaultEngineeringBonus: 0.05, defaultTatsutaCntBonus: 0.09,
  }),
  makeTheory({
    expeditionId: '10-1', name: '前沿侦测任务', durationMinutes: 360,
    baseFuel: 120, baseSteel: 600, baseBauxite: 400, itemId: 'fast_repair', itemName: '快速修理工具', baseItemCount: 1, greatItemCount: 4,
    admiralExp: 370, defaultEngineeringBonus: 0.25, topEngineeringBonus: 0.30, topEquipBonus: 0.35,
  }),
]

describe('expeditionPlanner NGA第24版计算引擎', () => {
  it('量产预设逐项对齐 NGA 第24版表1数值', () => {
    const rows = buildRankedExpeditionRows(SAMPLE_CATALOG, DEFAULT_PLANNER_CONFIG)
    const byId = new Map(rows.map(r => [r.source.expeditionId, r]))

    const r11 = byId.get('1-1')!
    expect(r11.normalAmmo).toBe(44)
    expect(r11.greatAmmo).toBe(67)
    expect(r11.expectedAmmo).toBeCloseTo(6056.64, 2)
    expect(r11.weightedTotal).toBeCloseTo(6662.30, 2)
    expect(r11.expectedAdmiralExp).toBeCloseTo(1358.40, 2)
    expect(r11.expectedAffection).toBeCloseTo(0, 4)

    const r21 = byId.get('2-1')!
    expect([r21.normalFuel, r21.normalAmmo, r21.normalSteel, r21.normalBauxite]).toEqual([215, 251, 28, 28])
    expect([r21.greatFuel, r21.greatAmmo, r21.greatSteel, r21.greatBauxite]).toEqual([323, 378, 43, 43])
    expect(r21.expectedTotal).toBeCloseTo(8903.40, 2)
    expect(r21.weightedTotal).toBeCloseTo(9428.17, 2)
    expect(r21.expectedItems).toBeCloseTo(10.98, 2)
    expect(r21.expectedAdmiralExp).toBeCloseTo(849.00, 2)
    expect(r21.expectedAffection).toBeCloseTo(5.71, 2)

    const r54 = byId.get('5-4')!
    expect(r54.normalSteel).toBe(210)
    expect(r54.greatSteel).toBe(315)
    expect(r54.expectedSteel).toBeCloseTo(3477.60, 2)
    expect(r54.expectedItems).toBeCloseTo(21.12, 2)
    expect(r54.expectedAdmiralExp).toBeCloseTo(3312.00, 2)
    expect(r54.expectedAffection).toBeCloseTo(5.49, 2)

    const r94 = byId.get('9-4')!
    expect([r94.normalFuel, r94.normalAmmo, r94.normalSteel, r94.normalBauxite]).toEqual([543, 0, 664, 36])
    expect([r94.greatFuel, r94.greatAmmo, r94.greatSteel, r94.greatBauxite]).toEqual([815, 0, 996, 54])
    expect(r94.expectedTotal).toBeCloseTo(10891.44, 2)
    expect(r94.weightedTotal).toBeCloseTo(9304.13, 2)
    expect(r94.expectedItems).toBeCloseTo(17.28, 2)
    expect(r94.expectedAdmiralExp).toBeCloseTo(3153.60, 2)
    expect(r94.expectedAffection).toBeCloseTo(7.14, 2)

    const r101 = byId.get('10-1')!
    expect([r101.normalFuel, r101.normalAmmo, r101.normalSteel, r101.normalBauxite]).toEqual([172, 0, 862, 575])
    expect([r101.greatFuel, r101.greatAmmo, r101.greatSteel, r101.greatBauxite]).toEqual([258, 0, 1293, 862])
    expect(r101.expectedTotal).toBeCloseTo(9105.28, 2)
    expect(r101.weightedTotal).toBeCloseTo(9268.02, 2)
    expect(r101.expectedItems).toBeCloseTo(14.64, 2)
    expect(r101.expectedAdmiralExp).toBeCloseTo(2094.20, 2)
    expect(r101.expectedAffection).toBeCloseTo(7.17, 2)
  })

  it('NGA表2 4队参照方案 2-1乙|8-3|9-3|10-1甲 汇总完全一致', () => {
    const topConfig: PlannerGlobalConfig = {
      ...DEFAULT_PLANNER_CONFIG,
      preset: 'nga_top',
      baseGreatRate: getPresetBaseGreatRate('nga_top'),
    }
    const rows = buildRankedExpeditionRows(SAMPLE_CATALOG, topConfig)
    const byId = new Map(rows.map(r => [r.source.expeditionId, r]))
    const plan = FALLBACK_PLANNER_REFERENCE.presetPlans[1]
    if (!plan) throw new Error('missing presetPlans[1]')
    const [sq0, sq1, sq2, sq3] = plan.squads
    if (!sq0 || !sq1 || !sq2 || !sq3) throw new Error('missing preset plan squads')
    const squads: SquadSchedule = [sq0, sq1, sq2, sq3]
    const summary = calcSquadScheduleSummary(squads, byId, 24)
    expect(summary.fuel).toBeCloseTo(10693.78, 2)
    expect(summary.ammo).toBeCloseTo(8289.12, 2)
    expect(summary.steel).toBeCloseTo(7383.28, 2)
    expect(summary.bauxite).toBeCloseTo(10219.28, 2)
    expect(summary.total).toBeCloseTo(36585.46, 2)
    expect(summary.items.ship_blueprint).toBeCloseTo(16.74, 2)
    expect(summary.items.fast_build).toBeCloseTo(16.47, 2)
    expect(summary.items.fast_repair).toBeCloseTo(14.64, 2)
    expect(summary.admiralExp).toBeCloseTo(7272.50, 2)
    expect(summary.affection).toBeCloseTo(27.41, 2)
    expect(summary.hasInvalidMultiple).toBe(false)
    expect(summary.hasDurationMismatch).toBe(false)
  })

  it('支持纯基础 1.0× 预设、延误时间、以及单次时长整数倍检测', () => {
    const sample21 = SAMPLE_CATALOG[1]
    if (!sample21) throw new Error('missing SAMPLE_CATALOG[1]')
    const pureRow = calcExpeditionPlanRow(sample21, {
      ...DEFAULT_PLANNER_CONFIG,
      preset: 'pure',
      baseGreatRate: 0,
    })
    expect(pureRow.resourceRate).toBe(1)
    expect(pureRow.expectedTotal).toBe(4380)

    expect(checkSegmentDuration(480, 24, 24)).toBe('ok_24h')
    expect(checkSegmentDuration(480, 8, 24)).toBe('ok_multiple')
    expect(checkSegmentDuration(480, 10, 24)).toBe('invalid_multiple')
  })
})
