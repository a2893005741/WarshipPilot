import type { WarshipExpedition24hTheory, WarshipExpeditionPlannerReference } from '../api/types'

export type PlannerPresetId = 'nga_standard' | 'nga_top' | 'event' | 'pure'

export interface ResourceWeights {
  fuel: number
  ammo: number
  steel: number
  bauxite: number
}

export interface ExpeditionBonusOverride {
  engineering?: number
  tenryuu?: number
  tatsutaCnt?: number
  bearn?: number
  equip?: number
  delayMinutes?: number
}

export interface PlannerGlobalConfig {
  preset: PlannerPresetId
  totalHours: number
  baseGreatRate: number
  delayMinutes: number
  weights: ResourceWeights
}

export interface SquadSlotSegment {
  expeditionId: string
  hours: number
}

export type SquadSchedule = [SquadSlotSegment[], SquadSlotSegment[], SquadSlotSegment[], SquadSlotSegment[]]

export interface SavedPlannerPlan {
  id: string
  name: string
  preset: PlannerPresetId
  totalHours: number
  squads: SquadSchedule
  mapOverrides: Record<string, ExpeditionBonusOverride>
  createdAt: string
}

export interface ResolvedMapBonuses {
  engineering: number
  tenryuu: number
  tatsutaCnt: number
  bearn: number
  equip: number
  delayMinutes: number
  isCustom: boolean
}

export interface ExpeditionPlanRow {
  source: WarshipExpedition24hTheory
  bonuses: ResolvedMapBonuses
  resourceRate: number
  greatRate: number
  runs: number
  normalFuel: number
  normalAmmo: number
  normalSteel: number
  normalBauxite: number
  normalTotal: number
  greatFuel: number
  greatAmmo: number
  greatSteel: number
  greatBauxite: number
  greatTotal: number
  expectedFuel: number
  expectedAmmo: number
  expectedSteel: number
  expectedBauxite: number
  expectedTotal: number
  weightedTotal: number
  expectedItems: number
  expectedAdmiralExp: number
  expectedAffection: number
  rankFuel: number
  rankAmmo: number
  rankSteel: number
  rankBauxite: number
  rankTotal: number
  rankWeighted: number
  rankExp: number
  rankAffection: number
}

export const DEFAULT_WEIGHTS: ResourceWeights = {
  fuel: 1.0,
  ammo: 1.1,
  steel: 0.7,
  bauxite: 1.5,
}

export const PRESET_META: Array<{id: PlannerPresetId; label: string; hint: string; baseGreatRate: number}> = [
  {id: 'nga_standard', label: 'NGA 量产推荐', hint: '满工程局 + 天龙 + CNT + 贝亚恩，76%基础大成', baseGreatRate: 0.76},
  {id: 'nga_top', label: 'NGA 顶配含装备', hint: '表2顶配：10-1 含35%装备、2-1 含5%装备与导巡', baseGreatRate: 0.76},
  {id: 'event', label: '圣建期 (86%大成)', hint: '圣建期间基础20% + 66%等级 = 86%基础大成', baseGreatRate: 0.86},
  {id: 'pure', label: '纯基础 (1.0×)', hint: '无工程局、无技能、无装备、不计大成功', baseGreatRate: 0},
]

export const DEFAULT_PLANNER_CONFIG: PlannerGlobalConfig = {
  preset: 'nga_standard',
  totalHours: 24,
  baseGreatRate: 0.76,
  delayMinutes: 0,
  weights: {...DEFAULT_WEIGHTS},
}

export const FALLBACK_PLANNER_REFERENCE: WarshipExpeditionPlannerReference = {
  version: 'NGA第24版-2026.4.16',
  sourceNote: '数据与公式参照 NGA「远征计算器-第24版-沧月制作-张召忠粉修正-2026.4.16」（tid=27772420）。',
  defaultWeights: {...DEFAULT_WEIGHTS},
  engineeringBonuses: [
    {shipType: '驱逐/防驱/潜艇/炮潜/补给/重炮/轻母/轻巡/航巡/航战/大巡', before: '3%~5%', after: '5%', note: ''},
    {shipType: '导巡', before: '限2', after: '10%', note: '非量产，表1默认未计入，表2顶配计入'},
    {shipType: '防巡', before: '不限', after: '10%', note: '表1默认计入'},
    {shipType: '导潜', before: '限1', after: '10%', note: '受限于带路和工程局进度，优先级较低'},
    {shipType: '防战', before: '—', after: '10%（玩家反馈）', note: '帖尾#73反馈防战科技树提供10%加成'},
  ],
  shipSkills: [
    {name: '天龙', engineering: '轻巡 5%', effect: '旗舰时资源 +8%', unlock: '50级改造'},
    {name: '龙田', engineering: '轻巡 5%', effect: '旗舰时大成功率 +8%', unlock: '50级改造'},
    {name: '贝亚恩', engineering: '航母 无工程局加成', effect: '资源 +7%，大成功率 +7%', unlock: '65级改造'},
    {name: 'CNT巡洋舰', engineering: '轻巡 5%', effect: '大成功率 +9%', unlock: '45级改造'},
  ],
  equipBonuses: [
    {name: '喷火战斗机（酒桶）', bonus: '10% × 2', source: '战利品、2022年11月E5奖励'},
    {name: 'C-1', bonus: '5%', source: '战利品'},
    {name: 'PZL-M15', bonus: '5%', source: '战利品'},
    {name: 'CH-37通用直升机', bonus: '10%（限1）', source: '战利品或2024年12月舰问奖励'},
  ],
  equipSummaryNote: '远征装备可叠加最高 40%（贝亚恩 4 格 35%），优先塞 2-1 或 10-1。',
  campaignCores: [
    {campaign: '驱逐', simpleBase: '20%', hardBase: '60%', simpleTotal: '45%', hardTotal: '85%', detail: '驱逐10%/导驱5%/防驱5%/补给5%'},
    {campaign: '巡洋', simpleBase: '20%', hardBase: '60%', simpleTotal: '55%', hardTotal: '95%', detail: '补给5%/轻巡10%/重巡5%/雷巡5%/导巡5%/防巡5%'},
    {campaign: '战列', simpleBase: '20%', hardBase: '60%', simpleTotal: '45%', hardTotal: '85%', detail: '补给3%/重炮3%/战列5%/战巡5%/航战3%/导战3%/大巡3%'},
    {campaign: '航母', simpleBase: '20%', hardBase: '60%', simpleTotal: '46%', hardTotal: '86%', detail: '补给3%/轻母10%/航巡3%/航母5%/装母5%'},
    {campaign: '潜艇', simpleBase: '20%', hardBase: '60%', simpleTotal: '53%', hardTotal: '93%', detail: '补给5%/潜艇10%/炮潜10%/导潜8%'},
  ],
  fleetPriorityNote: '带路 > 好感需求 > 天龙/贝亚恩 > 防巡导巡导潜(工程局+5%) > 轻母带远征装备 > 满级船多 > 船少 > 无加成。',
  formulaNotes: [
    '资源倍率 = (1 + 工程局) × (1 + 天龙 + 贝亚恩) × (1 + 远征装备)。',
    '大成功率 = 基础(76% / 圣建86%) + 龙田/CNT + 贝亚恩（上限 100%）。',
    '提督经验不受工程局、技能和装备加成。',
  ],
  strategyNotes: [
    '2-1、8-3 不间断（高效率弹药远征 + 船图）；9-2、9-3 攒铝并补齐快修与快建。',
    '10-1 主钢辅铝产快修，是 9-4 上位或替换 9-2；缺油钢可用 9-4。',
  ],
  presetPlans: [
    {
      id: 'nga_ref_1',
      name: '2-1甲 | 8-3乙 | 9-2 | 9-3',
      description: '装备甲(+35%)给2-1、乙(+5%)给8-3，均衡刷油弹铝与快修快建船图',
      preset: 'nga_top',
      squads: [
        [{expeditionId: '2-1', hours: 24}],
        [{expeditionId: '8-3', hours: 24}],
        [{expeditionId: '9-2', hours: 24}],
        [{expeditionId: '9-3', hours: 24}],
      ],
      mapOverrides: {
        '2-1': {engineering: 0.3, equip: 0.35},
        '8-3': {engineering: 0.2, equip: 0.05},
        '10-1': {engineering: 0.25, equip: 0},
      },
    },
    {
      id: 'nga_ref_2',
      name: '2-1乙 | 8-3 | 9-3 | 10-1甲',
      description: 'NGA第24版表2默认方案：装备甲(+35%)给10-1、乙(+5%)给2-1',
      preset: 'nga_top',
      squads: [
        [{expeditionId: '2-1', hours: 24}],
        [{expeditionId: '8-3', hours: 24}],
        [{expeditionId: '9-3', hours: 24}],
        [{expeditionId: '10-1', hours: 24}],
      ],
      mapOverrides: {},
    },
    {
      id: 'nga_ref_3',
      name: '2-1乙 | 8-3 | 9-3 | 9-4甲',
      description: '装备甲(+35%)给9-4、乙(+5%)给2-1，日总资源最高（缺油钢首选）',
      preset: 'nga_top',
      squads: [
        [{expeditionId: '2-1', hours: 24}],
        [{expeditionId: '8-3', hours: 24}],
        [{expeditionId: '9-3', hours: 24}],
        [{expeditionId: '9-4', hours: 24}],
      ],
      mapOverrides: {
        '9-4': {engineering: 0.05, equip: 0.35},
        '10-1': {engineering: 0.25, equip: 0},
      },
    },
  ],
}

export function getPresetBaseGreatRate(preset: PlannerPresetId): number {
  return PRESET_META.find(item => item.id === preset)?.baseGreatRate ?? 0.76
}

function round9(v: number): number {
  return Math.round(v * 1e9) / 1e9
}

export function getDefaultBonusesForPreset(item: WarshipExpedition24hTheory, preset: PlannerPresetId): ResolvedMapBonuses {
  if (preset === 'pure') {
    return {engineering: 0, tenryuu: 0, tatsutaCnt: 0, bearn: 0, equip: 0, delayMinutes: 0, isCustom: false}
  }
  const baseEng = item.defaultEngineeringBonus ?? 0
  const engineering =
    preset === 'nga_top' && item.topEngineeringBonus != null ? item.topEngineeringBonus : baseEng
  const equip = preset === 'nga_top' ? (item.topEquipBonus ?? 0) : 0
  return {
    engineering,
    tenryuu: item.defaultTenryuuBonus ?? 0,
    tatsutaCnt: item.defaultTatsutaCntBonus ?? 0,
    bearn: item.defaultBearnBonus ?? 0,
    equip,
    delayMinutes: 0,
    isCustom: false,
  }
}

export function resolveMapBonuses(
  item: WarshipExpedition24hTheory,
  config: PlannerGlobalConfig,
  override?: ExpeditionBonusOverride,
): ResolvedMapBonuses {
  const base = getDefaultBonusesForPreset(item, config.preset)
  if (!override) {
    return {...base, delayMinutes: config.delayMinutes, isCustom: false}
  }
  const engineering = override.engineering ?? base.engineering
  const tenryuu = override.tenryuu ?? base.tenryuu
  const tatsutaCnt = override.tatsutaCnt ?? base.tatsutaCnt
  const bearn = override.bearn ?? base.bearn
  const equip = override.equip ?? base.equip
  const delayMinutes = override.delayMinutes ?? config.delayMinutes
  const isCustom =
    override.engineering !== undefined ||
    override.tenryuu !== undefined ||
    override.tatsutaCnt !== undefined ||
    override.bearn !== undefined ||
    override.equip !== undefined ||
    override.delayMinutes !== undefined
  return {engineering, tenryuu, tatsutaCnt, bearn, equip, delayMinutes, isCustom}
}

export function calcExpeditionPlanRow(
  item: WarshipExpedition24hTheory,
  config: PlannerGlobalConfig,
  override?: ExpeditionBonusOverride,
): ExpeditionPlanRow {
  const bonuses = resolveMapBonuses(item, config, override)
  const resourceRate = (1 + bonuses.engineering) * (1 + bonuses.tenryuu + bonuses.bearn) * (1 + bonuses.equip)
  const rawGreatRate =
    config.preset === 'pure' && override?.tatsutaCnt === undefined && override?.bearn === undefined
      ? config.baseGreatRate
      : config.baseGreatRate + bonuses.tatsutaCnt + bonuses.bearn
  const greatRate = Math.min(1, Math.max(0, rawGreatRate))

  const calcNormal = (v: number) => Math.floor(round9(Math.ceil(v) * resourceRate))
  const calcGreat = (v: number) => Math.floor(round9(Math.ceil(round9(v * 1.5)) * resourceRate))

  const normalFuel = calcNormal(item.baseFuel)
  const normalAmmo = calcNormal(item.baseAmmo)
  const normalSteel = calcNormal(item.baseSteel)
  const normalBauxite = calcNormal(item.baseBauxite)
  const normalTotal = normalFuel + normalAmmo + normalSteel + normalBauxite

  const greatFuel = calcGreat(item.baseFuel)
  const greatAmmo = calcGreat(item.baseAmmo)
  const greatSteel = calcGreat(item.baseSteel)
  const greatBauxite = calcGreat(item.baseBauxite)
  const greatTotal = greatFuel + greatAmmo + greatSteel + greatBauxite

  const cycleHours = item.durationMinutes / 60 + Math.max(0, bonuses.delayMinutes) / 60
  const runs = cycleHours > 0 ? Math.max(0, config.totalHours) / cycleHours : 0

  const expRes = (nVal: number, gVal: number) => runs * (greatRate * gVal + (1 - greatRate) * nVal)
  const expectedFuel = expRes(normalFuel, greatFuel)
  const expectedAmmo = expRes(normalAmmo, greatAmmo)
  const expectedSteel = expRes(normalSteel, greatSteel)
  const expectedBauxite = expRes(normalBauxite, greatBauxite)
  const expectedTotal = expectedFuel + expectedAmmo + expectedSteel + expectedBauxite
  const weightedTotal =
    expectedFuel * config.weights.fuel +
    expectedAmmo * config.weights.ammo +
    expectedSteel * config.weights.steel +
    expectedBauxite * config.weights.bauxite

  const admiralExp = item.admiralExp ?? 0
  const expectedAdmiralExp =
    runs * (greatRate * Math.ceil(round9(admiralExp * 1.5)) + (1 - greatRate) * Math.ceil(admiralExp))

  const flagGreatAff = Math.max(0, item.durationMinutes * 0.003 - 0.1)
  const flagNormalAff = flagGreatAff * 0.5
  const expectedAffection = runs * (greatRate * flagGreatAff + (1 - greatRate) * flagNormalAff) * 2

  const greatItems = item.greatItemCount ?? item.baseItemCount ?? 0
  const expectedItems = runs * (greatRate * greatItems + (1 - greatRate) * (greatItems / 2))

  return {
    source: item,
    bonuses,
    resourceRate,
    greatRate,
    runs,
    normalFuel,
    normalAmmo,
    normalSteel,
    normalBauxite,
    normalTotal,
    greatFuel,
    greatAmmo,
    greatSteel,
    greatBauxite,
    greatTotal,
    expectedFuel,
    expectedAmmo,
    expectedSteel,
    expectedBauxite,
    expectedTotal,
    weightedTotal,
    expectedItems,
    expectedAdmiralExp,
    expectedAffection,
    rankFuel: 1,
    rankAmmo: 1,
    rankSteel: 1,
    rankBauxite: 1,
    rankTotal: 1,
    rankWeighted: 1,
    rankExp: 1,
    rankAffection: 1,
  }
}

function assignRanks(rows: ExpeditionPlanRow[], getter: (r: ExpeditionPlanRow) => number, setter: (r: ExpeditionPlanRow, rank: number) => void) {
  const ordered = [...rows].sort((a, b) => getter(b) - getter(a))
  let prevVal: number | null = null
  let prevRank = 1
  ordered.forEach((row, index) => {
    const val = round9(getter(row))
    const rank = prevVal !== null && Math.abs(val - prevVal) < 1e-6 ? prevRank : index + 1
    prevVal = val
    prevRank = rank
    setter(row, rank)
  })
}

export function buildRankedExpeditionRows(
  catalog: WarshipExpedition24hTheory[],
  config: PlannerGlobalConfig,
  overrides: Record<string, ExpeditionBonusOverride> = {},
): ExpeditionPlanRow[] {
  const rows = catalog.map(item => calcExpeditionPlanRow(item, config, overrides[item.expeditionId]))
  assignRanks(rows, r => r.expectedFuel, (r, v) => { r.rankFuel = v })
  assignRanks(rows, r => r.expectedAmmo, (r, v) => { r.rankAmmo = v })
  assignRanks(rows, r => r.expectedSteel, (r, v) => { r.rankSteel = v })
  assignRanks(rows, r => r.expectedBauxite, (r, v) => { r.rankBauxite = v })
  assignRanks(rows, r => r.expectedTotal, (r, v) => { r.rankTotal = v })
  assignRanks(rows, r => r.weightedTotal, (r, v) => { r.rankWeighted = v })
  assignRanks(rows, r => r.expectedAdmiralExp, (r, v) => { r.rankExp = v })
  assignRanks(rows, r => r.expectedAffection, (r, v) => { r.rankAffection = v })
  return rows
}

export type DurationCheckStatus = 'empty' | 'ok_24h' | 'ok_multiple' | 'invalid_multiple'

export function checkSegmentDuration(
  durationMinutes: number | undefined,
  hours: number,
  totalHours = 24,
): DurationCheckStatus {
  if (!durationMinutes || hours <= 0) return 'empty'
  if (Math.abs(hours - totalHours) < 1e-6 && totalHours === 24) return 'ok_24h'
  const minutes = hours * 60
  const rem = minutes % durationMinutes
  if (Math.abs(rem) < 1e-5 || Math.abs(rem - durationMinutes) < 1e-5) {
    return 'ok_multiple'
  }
  return 'invalid_multiple'
}

export interface SquadSummaryResult {
  fuel: number
  ammo: number
  steel: number
  bauxite: number
  total: number
  weightedTotal: number
  items: {
    ship_blueprint: number
    equipment_blueprint: number
    fast_build: number
    fast_repair: number
    other: number
  }
  admiralExp: number
  affection: number
  perSquadHours: [number, number, number, number]
  hasInvalidMultiple: boolean
  hasDurationMismatch: boolean
  actualMatched: {
    fuel: number
    ammo: number
    steel: number
    bauxite: number
    total: number
    count: number
    items: Record<string, number>
  }
}

export function calcSquadScheduleSummary(
  squads: SquadSchedule,
  rowsById: Map<string, ExpeditionPlanRow>,
  totalHours = 24,
): SquadSummaryResult {
  const result: SquadSummaryResult = {
    fuel: 0,
    ammo: 0,
    steel: 0,
    bauxite: 0,
    total: 0,
    weightedTotal: 0,
    items: {ship_blueprint: 0, equipment_blueprint: 0, fast_build: 0, fast_repair: 0, other: 0},
    admiralExp: 0,
    affection: 0,
    perSquadHours: [0, 0, 0, 0],
    hasInvalidMultiple: false,
    hasDurationMismatch: false,
    actualMatched: {fuel: 0, ammo: 0, steel: 0, bauxite: 0, total: 0, count: 0, items: {}},
  }

  const uniqueIds = new Set<string>()
  const baseHours = totalHours > 0 ? totalHours : 24

  squads.forEach((segments, squadIdx) => {
    let squadHours = 0
    for (const seg of segments) {
      if (!seg.expeditionId || seg.hours <= 0) continue
      const row = rowsById.get(seg.expeditionId)
      if (!row) continue
      squadHours += seg.hours
      uniqueIds.add(seg.expeditionId)
      const factor = seg.hours / baseHours
      result.fuel += row.expectedFuel * factor
      result.ammo += row.expectedAmmo * factor
      result.steel += row.expectedSteel * factor
      result.bauxite += row.expectedBauxite * factor
      result.total += row.expectedTotal * factor
      result.weightedTotal += row.weightedTotal * factor
      result.admiralExp += row.expectedAdmiralExp * factor
      result.affection += row.expectedAffection * factor

      const itemId = row.source.itemId
      if (itemId && row.expectedItems > 0) {
        const key = itemId in result.items ? (itemId as keyof typeof result.items) : 'other'
        result.items[key] += row.expectedItems * factor
      }

      if (checkSegmentDuration(row.source.durationMinutes, seg.hours, baseHours) === 'invalid_multiple') {
        result.hasInvalidMultiple = true
      }
    }
    result.perSquadHours[squadIdx] = squadHours
    if (squadHours > 0 && Math.abs(squadHours - baseHours) > 1e-4) {
      result.hasDurationMismatch = true
    }
  })

  for (const eid of uniqueIds) {
    const src = rowsById.get(eid)?.source
    if (!src || src.actualCount <= 0) continue
    result.actualMatched.fuel += src.actualFuel
    result.actualMatched.ammo += src.actualAmmo
    result.actualMatched.steel += src.actualSteel
    result.actualMatched.bauxite += src.actualBauxite
    result.actualMatched.total += src.actualTotal
    result.actualMatched.count += src.actualCount
    for (const [k, v] of Object.entries(src.actualItems ?? {})) {
      result.actualMatched.items[k] = (result.actualMatched.items[k] ?? 0) + Number(v ?? 0)
    }
  }

  return result
}

export function createEmptySquads(defaultHours = 24): SquadSchedule {
  return [
    [{expeditionId: '', hours: defaultHours}],
    [{expeditionId: '', hours: defaultHours}],
    [{expeditionId: '', hours: defaultHours}],
    [{expeditionId: '', hours: defaultHours}],
  ]
}

export function squadsFromIds(ids: string[], defaultHours = 24): SquadSchedule {
  const next = createEmptySquads(defaultHours)
  ids.slice(0, 4).forEach((id, idx) => {
    if (id) next[idx] = [{expeditionId: id, hours: defaultHours}]
  })
  return next
}

const STORAGE_KEYS = {
  config: 'warship.stats.planner.v1.config',
  overrides: 'warship.stats.planner.v1.overrides',
  squads: 'warship.stats.planner.v1.squads',
  savedPlans: 'warship.stats.planner.v1.savedPlans',
}

function safeReadJson<T>(key: string, fallback: T): T {
  try {
    const raw = localStorage.getItem(key)
    if (!raw) return fallback
    return JSON.parse(raw) as T
  } catch {
    return fallback
  }
}

function safeWriteJson(key: string, value: unknown): void {
  try {
    localStorage.setItem(key, JSON.stringify(value))
  } catch {
    /* ignore storage quota or private mode errors */
  }
}

export function loadPlannerConfig(): PlannerGlobalConfig {
  const parsed = safeReadJson<Partial<PlannerGlobalConfig>>(STORAGE_KEYS.config, {})
  const preset: PlannerPresetId =
    parsed.preset && PRESET_META.some(p => p.id === parsed.preset) ? parsed.preset : 'nga_standard'
  const totalHours = typeof parsed.totalHours === 'number' && parsed.totalHours > 0 && parsed.totalHours <= 720 ? parsed.totalHours : 24
  const baseGreatRate =
    typeof parsed.baseGreatRate === 'number' && parsed.baseGreatRate >= 0 && parsed.baseGreatRate <= 1
      ? parsed.baseGreatRate
      : getPresetBaseGreatRate(preset)
  const delayMinutes =
    typeof parsed.delayMinutes === 'number' && parsed.delayMinutes >= 0 && parsed.delayMinutes <= 180 ? parsed.delayMinutes : 0
  const w = parsed.weights
  const weights: ResourceWeights = {
    fuel: typeof w?.fuel === 'number' && w.fuel >= 0 ? w.fuel : DEFAULT_WEIGHTS.fuel,
    ammo: typeof w?.ammo === 'number' && w.ammo >= 0 ? w.ammo : DEFAULT_WEIGHTS.ammo,
    steel: typeof w?.steel === 'number' && w.steel >= 0 ? w.steel : DEFAULT_WEIGHTS.steel,
    bauxite: typeof w?.bauxite === 'number' && w.bauxite >= 0 ? w.bauxite : DEFAULT_WEIGHTS.bauxite,
  }
  return {preset, totalHours, baseGreatRate, delayMinutes, weights}
}

export function savePlannerConfig(config: PlannerGlobalConfig): void {
  safeWriteJson(STORAGE_KEYS.config, config)
}

export function loadMapOverrides(): Record<string, ExpeditionBonusOverride> {
  const parsed = safeReadJson<unknown>(STORAGE_KEYS.overrides, {})
  if (!parsed || typeof parsed !== 'object' || Array.isArray(parsed)) return {}
  return parsed as Record<string, ExpeditionBonusOverride>
}

export function saveMapOverrides(overrides: Record<string, ExpeditionBonusOverride>): void {
  safeWriteJson(STORAGE_KEYS.overrides, overrides)
}

export function loadPlannerSquads(): SquadSchedule | null {
  const parsed = safeReadJson<unknown>(STORAGE_KEYS.squads, null)
  if (!Array.isArray(parsed) || parsed.length !== 4) return null
  const valid = parsed.every(
    team =>
      Array.isArray(team) &&
      team.length >= 1 &&
      team.length <= 3 &&
      team.every(seg => seg && typeof seg.expeditionId === 'string' && typeof seg.hours === 'number'),
  )
  return valid ? (parsed as SquadSchedule) : null
}

export function savePlannerSquads(squads: SquadSchedule): void {
  safeWriteJson(STORAGE_KEYS.squads, squads)
}

export function loadSavedPlans(): SavedPlannerPlan[] {
  const parsed = safeReadJson<unknown>(STORAGE_KEYS.savedPlans, [])
  return Array.isArray(parsed) ? (parsed as SavedPlannerPlan[]) : []
}

export function saveSavedPlans(plans: SavedPlannerPlan[]): void {
  safeWriteJson(STORAGE_KEYS.savedPlans, plans)
}
