"""Static catalog of Warship Girls R expeditions (chapters 1 to 10) and NGA v24 theory calculations."""
from dataclasses import dataclass
import math

CATALOG_VERSION = 'NGA第24版-2026.4.16'

ITEM_ORDER = ('fast_repair', 'fast_build', 'ship_blueprint', 'equipment_blueprint', 'other')

ITEM_CATALOG = {
    'fast_repair': '快速修理工具',
    'fast_build': '快速建造工具',
    'ship_blueprint': '舰船蓝图',
    'equipment_blueprint': '装备蓝图',
    'other': '其他道具',
}

ITEM_SHORT_NAMES = {
    'fast_repair': '快修',
    'fast_build': '快建',
    'ship_blueprint': '舰船图',
    'equipment_blueprint': '装备图',
    'other': '其他',
}

DEFAULT_RESOURCE_WEIGHTS = (1.0, 1.1, 0.7, 1.5)


def get_item_name(item_id: str) -> str:
    return ITEM_CATALOG.get(item_id, '') if item_id else ''


def _parse_fleet_segments(tagged: str) -> tuple[str, tuple[tuple[str, bool], ...]]:
    """Parse fleet string with [red] markers into plain text and (segment, required) pairs."""
    segments: list[tuple[str, bool]] = []
    for raw in tagged.split('/'):
        required = '[' in raw and ']' in raw
        clean = raw.replace('[', '').replace(']', '')
        segments.append((clean, required))
    plain = '/'.join(seg for seg, _ in segments)
    return plain, tuple(segments)


@dataclass(frozen=True)
class ExpeditionSpec:
    id: str
    chapter: int
    slot: int
    name: str
    duration_minutes: int
    fuel: int
    ammo: int
    steel: int
    bauxite: int
    item_id: str = ''
    # List-page base item count (0 or 1) used for OCR/list calibration compatibility.
    item_count: int = 0
    # NGA v24 (2026.4.16) extended metadata & default bonuses.
    great_item_count: int = 0
    normal_item_drop_note: str = ''
    flagship_level: int = 1
    admiral_exp: int = 0
    recommended_fleet: str = ''
    fleet_segments: tuple[tuple[str, bool], ...] = ()
    default_engineering_bonus: float = 0.0
    default_tenryuu_bonus: float = 0.0
    default_tatsuta_cnt_bonus: float = 0.0
    default_bearn_bonus: float = 0.0
    top_engineering_bonus: float | None = None
    top_equip_bonus: float = 0.0
    top_recommended_fleet: str = ''


def _spec(
    eid: str,
    chapter: int,
    slot: int,
    name: str,
    duration_minutes: int,
    fuel: int,
    ammo: int,
    steel: int,
    bauxite: int,
    item_id: str = '',
    item_count: int = 0,
    great_item_count: int = 0,
    normal_item_drop_note: str = '',
    flagship_level: int = 1,
    admiral_exp: int = 0,
    tagged_fleet: str = '',
    default_engineering_bonus: float = 0.0,
    default_tenryuu_bonus: float = 0.08,
    default_tatsuta_cnt_bonus: float = 0.0,
    default_bearn_bonus: float = 0.07,
    top_engineering_bonus: float | None = None,
    top_equip_bonus: float = 0.0,
    top_recommended_fleet: str = '',
) -> ExpeditionSpec:
    plain_fleet, segments = _parse_fleet_segments(tagged_fleet) if tagged_fleet else ('', ())
    return ExpeditionSpec(
        id=eid,
        chapter=chapter,
        slot=slot,
        name=name,
        duration_minutes=duration_minutes,
        fuel=fuel,
        ammo=ammo,
        steel=steel,
        bauxite=bauxite,
        item_id=item_id,
        item_count=item_count,
        great_item_count=great_item_count,
        normal_item_drop_note=normal_item_drop_note,
        flagship_level=flagship_level,
        admiral_exp=admiral_exp,
        recommended_fleet=plain_fleet,
        fleet_segments=segments,
        default_engineering_bonus=default_engineering_bonus,
        default_tenryuu_bonus=default_tenryuu_bonus,
        default_tatsuta_cnt_bonus=default_tatsuta_cnt_bonus,
        default_bearn_bonus=default_bearn_bonus,
        top_engineering_bonus=top_engineering_bonus,
        top_equip_bonus=top_equip_bonus,
        top_recommended_fleet=top_recommended_fleet,
    )


# Base durations/resources/names are cross-checked with game screenshots and NGA v24 (2026.4.16).
EXPEDITION_CATALOG: tuple[ExpeditionSpec, ...] = (
    # Chapter 1
    _spec('1-1', 1, 1, '舰炮演练', 15, 0, 30, 0, 0, '', 0, 0, '', 1, 10,
          '轻巡/贝亚恩/防巡/驱逐/潜艇/补给', 0.30),
    _spec('1-2', 1, 2, '作战演练', 30, 0, 30, 30, 0, 'fast_repair', 1, 1, '30%快修*1', 2, 20,
          '轻巡/贝亚恩/防巡/[1驱逐]/潜艇/补给', 0.30),
    _spec('1-3', 1, 3, '近海巡逻', 30, 30, 30, 30, 0, '', 0, 0, '', 3, 30,
          '轻巡/贝亚恩/防巡/[2驱逐]/潜艇', 0.25),
    _spec('1-4', 1, 4, '反潜演练', 60, 0, 100, 0, 0, 'fast_build', 1, 2, '30%快建*1 10%快建*2', 5, 40,
          '轻巡/贝亚恩/防巡/[2驱逐]/潜艇', 0.25),
    # Chapter 2
    _spec('2-1', 2, 1, '护航任务', 120, 150, 175, 20, 20, 'ship_blueprint', 1, 1, '30%船图*1', 5, 50,
          '[1轻巡]/贝亚恩/防巡/[2驱逐]/潜艇', 0.25,
          top_engineering_bonus=0.30, top_equip_bonus=0.05, top_recommended_fleet='1轻巡/贝亚恩/防巡/2驱逐/导巡'),
    _spec('2-2', 2, 2, '防空演习', 45, 0, 0, 0, 75, '', 0, 0, '', 10, 60,
          '[2轻巡]/贝亚恩/防巡/驱逐/潜艇', 0.25, default_tatsuta_cnt_bonus=0.09),
    _spec('2-3', 2, 3, '观旗演练', 60, 0, 0, 50, 30, 'equipment_blueprint', 1, 2, '40%装图*1 10%装图*2', 10, 70,
          '轻巡/贝亚恩/防巡/驱逐/潜艇/补给', 0.30),
    _spec('2-4', 2, 4, '观旗仪式', 180, 50, 100, 50, 50, 'fast_repair', 1, 1, '50%快修*1', 10, 80,
          '轻巡/贝亚恩/防巡/驱逐/潜艇/补给', 0.30),
    # Chapter 3
    _spec('3-1', 3, 1, '护卫任务', 240, 350, 0, 0, 0, 'equipment_blueprint', 1, 1, '50%装图*1', 15, 90,
          '轻巡/贝亚恩/防巡/[2驱逐]/潜艇', 0.25),
    _spec('3-2', 3, 2, '舰队前哨侦察', 90, 50, 0, 50, 30, 'fast_build', 1, 1, '30%快建*1', 20, 100,
          '轻巡/贝亚恩/防巡/[1驱逐]/潜艇/补给', 0.30),
    _spec('3-3', 3, 3, '铝材运输', 300, 0, 0, 0, 250, '', 0, 0, '', 8, 110,
          '轻巡/贝亚恩/防巡/驱逐/潜艇/[1重巡]', 0.25),
    _spec('3-4', 3, 4, '资源运输', 480, 50, 250, 200, 50, 'ship_blueprint', 1, 1, '50%船图*1', 12, 120,
          '轻巡/贝亚恩/防巡/驱逐/潜艇/[1重巡]', 0.25),
    # Chapter 4
    _spec('4-1', 4, 1, '突破封锁线', 240, 240, 300, 0, 0, 'fast_repair', 1, 1, '50%快修*1', 20, 130,
          '轻巡/贝亚恩/[4驱逐]', 0.10),
    _spec('4-2', 4, 2, '火力支援', 360, 0, 240, 200, 0, 'fast_build', 1, 1, '70%快建*1', 30, 140,
          '[2轻巡]/贝亚恩/防巡/[2驱逐]', 0.20, default_tatsuta_cnt_bonus=0.09),
    _spec('4-3', 4, 3, '支援机动部队', 720, 0, 0, 300, 400, 'ship_blueprint', 1, 2, '60%船图*1 20%船图*2', 20, 150,
          '[2轻巡]/贝亚恩/防巡/驱逐/潜艇', 0.25, default_tatsuta_cnt_bonus=0.09),
    _spec('4-4', 4, 4, '联合登陆行动', 210, 0, 200, 0, 90, '', 0, 0, '', 30, 160,
          '轻巡/贝亚恩/防巡/驱逐/潜艇/补给', 0.30),
    # Chapter 5
    _spec('5-1', 5, 1, '武装侦查', 120, 120, 0, 120, 0, 'fast_build', 1, 1, '50%快建*1', 25, 170,
          '轻巡/贝亚恩/防巡/[3驱逐]', 0.20),
    _spec('5-2', 5, 2, '主力舰出动', 300, 0, 0, 0, 180, 'equipment_blueprint', 1, 1, '40%装图*1', 25, 180,
          '轻巡/贝亚恩/防巡/[1轻母]/[2驱逐]', 0.25),
    _spec('5-3', 5, 3, '航空援护', 60, 60, 80, 0, 0, '', 0, 0, '', 40, 190,
          '轻巡/贝亚恩/防巡/[2驱逐]/[1战列]', 0.20),
    _spec('5-4', 5, 4, '夜间强袭作战', 120, 0, 0, 200, 0, 'fast_repair', 1, 2, '60%快修*1 10%快修*2', 50, 200,
          '[6驱逐]', 0.05, default_tenryuu_bonus=0.0, default_bearn_bonus=0.0),
    # Chapter 6
    _spec('6-1', 6, 1, '北冰洋航线', 540, 800, 0, 0, 0, '', 0, 0, '', 45, 210,
          '[1轻巡]/贝亚恩/防巡/[3驱逐]', 0.20),
    _spec('6-2', 6, 2, '袭击作战', 180, 0, 200, 200, 0, 'ship_blueprint', 1, 1, '50%船图*1', 50, 220,
          '轻巡/贝亚恩/防巡/驱逐/潜艇/[1战列]', 0.25),
    _spec('6-3', 6, 3, '联合舰队演习', 240, 200, 0, 0, 100, 'ship_blueprint', 1, 2, '60%船图*1 10%船图*2', 50, 230,
          '轻巡/贝亚恩/防巡/驱逐/潜艇/[1航战]', 0.30),
    _spec('6-4', 6, 4, '封锁作战', 720, 0, 1000, 0, 0, 'equipment_blueprint', 1, 1, '100%装图*1', 50, 240,
          '轻巡/贝亚恩/[2驱逐]/[2重巡]', 0.10),
    # Chapter 7
    _spec('7-1', 7, 1, '强击潜艇洞库', 600, 0, 0, 0, 600, '', 0, 0, '', 40, 250,
          '轻巡/[1贝亚恩]/防巡/驱逐/潜艇/[1重巡]', 0.25),
    _spec('7-2', 7, 2, '大西洋反潜护航', 1200, 600, 600, 600, 0, 'fast_build', 1, 1, '60%快建*1', 60, 260,
          '轻巡/贝亚恩/防巡/[2驱逐]/潜艇', 0.25),
    _spec('7-3', 7, 3, '突袭军港', 1440, 0, 0, 1200, 0, 'ship_blueprint', 1, 2, '70%船图*1 10%船图*2', 50, 270,
          '轻巡/贝亚恩/防巡/[1轻母]/[2驱逐]', 0.25),
    _spec('7-4', 7, 4, '航空封锁线', 2880, 0, 1500, 0, 300, 'fast_repair', 1, 1, '100%快修*1', 12, 280,
          '轻巡/贝亚恩/防巡/驱逐/潜艇/[1装母]', 0.25),
    # Chapter 8
    _spec('8-1', 8, 1, '加勒比海域航空演习', 300, 0, 150, 0, 150, 'fast_build', 1, 2, '50%快建*1 30%快建*2', 50, 290,
          '轻巡/[1贝亚恩]/防巡/驱逐/[1航母]', 0.20),
    _spec('8-2', 8, 2, '加勒比海域战舰演习', 360, 300, 0, 150, 0, 'fast_repair', 1, 2, '60%快修*1 20%快修*2', 55, 300,
          '轻巡/[1贝亚恩]/防巡/驱逐/[1航母]', 0.20),
    _spec('8-3', 8, 3, '特遣舰队巡航', 480, 700, 600, 0, 0, 'ship_blueprint', 1, 2, '无数据', 80, 310,
          '[2轻巡]/贝亚恩/防巡/驱逐/[1重巡]', 0.20, default_tatsuta_cnt_bonus=0.09),
    _spec('8-4', 8, 4, '远洋袭击任务', 420, 300, 0, 300, 300, '', 0, 0, '', 80, 320,
          '轻巡/贝亚恩/防巡/[3潜艇]', 0.20),
    # Chapter 9
    _spec('9-1', 9, 1, '遥感跟踪测绘任务', 120, 140, 40, 210, 0, 'ship_blueprint', 1, 2, '无数据', 90, 330,
          '轻巡/贝亚恩/[3重巡]/[1装母]', 0.05),
    _spec('9-2', 9, 2, '后勤运输任务', 180, 0, 30, 70, 270, 'fast_repair', 1, 2, '无数据', 95, 340,
          '轻巡/贝亚恩/防巡/[2补给]/[1重炮]', 0.25),
    _spec('9-3', 9, 3, '航空补给任务', 240, 90, 0, 0, 420, 'fast_build', 1, 3, '无数据', 100, 350,
          '[1轻巡]/贝亚恩/防巡/驱逐/[2轻母]', 0.25),
    _spec('9-4', 9, 4, '后勤整备任务', 240, 450, 0, 550, 30, 'equipment_blueprint', 1, 3, '无数据', 100, 360,
          '[5轻巡]/贝亚恩', 0.05, default_tatsuta_cnt_bonus=0.09),
    # Chapter 10
    _spec('10-1', 10, 1, '前沿侦测任务', 360, 120, 0, 600, 400, 'fast_repair', 1, 4, '无数据', 100, 370,
          '轻巡/贝亚恩/防巡/[1驱逐]/潜艇/[1战列]', 0.25,
          top_engineering_bonus=0.30, top_equip_bonus=0.35, top_recommended_fleet='轻巡/贝亚恩/防巡/1驱逐/导巡/1战列'),
)

EXPEDITION_PLANNER_REFERENCE: dict = {
    'version': CATALOG_VERSION,
    'sourceNote': '数据与公式参照 NGA「远征计算器-第24版-沧月制作-张召忠粉修正-2026.4.16」（tid=27772420）。',
    'defaultWeights': {'fuel': 1.0, 'ammo': 1.1, 'steel': 0.7, 'bauxite': 1.5},
    'engineeringBonuses': [
        {'shipType': '驱逐', 'before': '3%', 'after': '5%', 'note': ''},
        {'shipType': '防驱', 'before': '3%', 'after': '5%', 'note': ''},
        {'shipType': '潜艇', 'before': '3%', 'after': '5%', 'note': ''},
        {'shipType': '炮潜', 'before': '3%', 'after': '5%', 'note': ''},
        {'shipType': '补给', 'before': '5%', 'after': '5%', 'note': ''},
        {'shipType': '重炮', 'before': '3%', 'after': '5%', 'note': ''},
        {'shipType': '轻母', 'before': '5%', 'after': '5%', 'note': ''},
        {'shipType': '轻巡', 'before': '3%', 'after': '5%', 'note': ''},
        {'shipType': '航巡', 'before': '5%', 'after': '5%', 'note': ''},
        {'shipType': '航战', 'before': '3%', 'after': '5%', 'note': ''},
        {'shipType': '大巡', 'before': '3%', 'after': '5%', 'note': ''},
        {'shipType': '导巡', 'before': '限2', 'after': '10%', 'note': '非量产，表1默认未计入，表2顶配计入'},
        {'shipType': '防巡', 'before': '不限', 'after': '10%', 'note': '表1默认计入'},
        {'shipType': '导潜', 'before': '限1', 'after': '10%', 'note': '受限于带路和工程局进度，优先级较低'},
        {'shipType': '防战', 'before': '—', 'after': '10%（玩家反馈）', 'note': '帖尾#73玩家反馈防战科技树可提供10%远征加成，可在单图自定义中自行加上'},
    ],
    'shipSkills': [
        {'name': '天龙', 'engineering': '轻巡 5%', 'effect': '旗舰时资源 +8%', 'unlock': '50级改造'},
        {'name': '龙田', 'engineering': '轻巡 5%', 'effect': '旗舰时大成功率 +8%', 'unlock': '50级改造（与天龙互斥旗舰）'},
        {'name': '贝亚恩', 'engineering': '航母 无工程局加成', 'effect': '资源 +7%，大成功率 +7%', 'unlock': '65级改造'},
        {'name': 'CNT巡洋舰', 'engineering': '轻巡 5%', 'effect': '大成功率 +9%', 'unlock': '45级改造（多轻巡图替代龙田，可与天龙同队）'},
    ],
    'equipBonuses': [
        {'name': '喷火战斗机（酒桶）', 'bonus': '10% × 2（最多拥有2个）', 'source': '战利品、2022年11月E5奖励'},
        {'name': 'C-1', 'bonus': '5%', 'source': '战利品'},
        {'name': 'PZL-M15', 'bonus': '5%', 'source': '战利品'},
        {'name': 'CH-37通用直升机', 'bonus': '10%（限拥有1个）', 'source': '战利品或2024年12月舰问奖励'},
    ],
    'equipSummaryNote': '2022.11.18更新后远征装备加成可叠加，最高合计 40%（贝亚恩 4 格满载 35%），优先塞给 2-1 或 10-1 等资源效率最高的图。',
    'campaignCores': [
        {'campaign': '驱逐', 'simpleBase': '20%', 'hardBase': '60%', 'simpleTotal': '45%', 'hardTotal': '85%', 'detail': '驱逐10% / 导驱5% / 防驱5% / 补给5%'},
        {'campaign': '巡洋', 'simpleBase': '20%', 'hardBase': '60%', 'simpleTotal': '55%', 'hardTotal': '95%', 'detail': '补给5% / 轻巡10% / 重巡5% / 雷巡5% / 导巡5% / 防巡5%'},
        {'campaign': '战列', 'simpleBase': '20%', 'hardBase': '60%', 'simpleTotal': '45%', 'hardTotal': '85%', 'detail': '补给3% / 重炮3% / 战列5% / 战巡5% / 航战3% / 导战3% / 大巡3%'},
        {'campaign': '航母', 'simpleBase': '20%', 'hardBase': '60%', 'simpleTotal': '46%', 'hardTotal': '86%', 'detail': '补给3% / 轻母10% / 航巡3% / 航母5% / 装母5%'},
        {'campaign': '潜艇', 'simpleBase': '20%', 'hardBase': '60%', 'simpleTotal': '53%', 'hardTotal': '93%', 'detail': '补给5% / 潜艇10% / 炮潜10% / 导潜8%'},
    ],
    'fleetPriorityNote': '带路 > 好感需求 > 天龙/贝亚恩 > 防巡/导巡/导潜（工程局多5%上限）> 轻母带远征装备 > 满级船多（驱逐=潜艇=补给=重炮）> 船少（炮潜=航战=航巡=大巡）> 无加成（航母/装母/战列/战巡/导战/导驱/重巡/雷巡）。',
    'formulaNotes': [
        '资源先加后乘：资源倍率 = (1 + 工程局) × (1 + 天龙 + 贝亚恩) × (1 + 远征装备)；单次向下取整前先对基础值（大成功×1.5）向上取整。',
        '大成功率加算：大成功率 = 基础(日常76% / 圣建86%) + 龙田/CNT + 贝亚恩，上限 100%（日常满级编队 660 级提升 66% + 基础 10% = 76%）。',
        '道具数量期望 = 次数 × [大成功率 × 大成掉落数 + (1 - 大成功率) × (大成掉落数 / 2)]（假设非大成掉落数在 [0, 大成掉落数] 均匀分布）。',
        '提督经验不受工程局加成；舰队好感 = 单次旗舰期望好感 × 2 × 次数（旗舰 + 5 僚舰合计 = 2 × 旗舰）。',
    ],
    'strategyNotes': [
        '2-1、8-3 不间断：出征消耗最大的是弹药，其次是铝；效率高且时长在 1 小时以上的弹药远征就只有 2-1 和 8-3。',
        '9-2、9-3 跑铝：平时多攒铝方便活动挥霍；同时 2-1/8-3 产船图，9-2/9-3 产快修与快建，道具更均衡。',
        '缺油和钢跑 9-4（资源最多但装备蓝图偏溢）或 9-1（资源偏少但有船图）；10-1 主钢辅铝产快修，是 9-4 上位也可替代 9-2。',
        '长时挂机或睡前可跑 9-4、8-4，或按「单次大成合计」降序挑选合适时长的远征。',
    ],
    'presetPlans': [
        {
            'id': 'nga_ref_1',
            'name': '2-1甲 | 8-3乙 | 9-2 | 9-3',
            'description': '装备甲(+35%)给2-1、乙(+5%)给8-3，均衡刷油弹铝与快修快建船图',
            'preset': 'nga_top',
            'squads': [
                [{'expeditionId': '2-1', 'hours': 24}],
                [{'expeditionId': '8-3', 'hours': 24}],
                [{'expeditionId': '9-2', 'hours': 24}],
                [{'expeditionId': '9-3', 'hours': 24}],
            ],
            'mapOverrides': {
                '2-1': {'engineering': 0.30, 'equip': 0.35},
                '8-3': {'engineering': 0.20, 'equip': 0.05},
                '10-1': {'engineering': 0.25, 'equip': 0.0},
            },
        },
        {
            'id': 'nga_ref_2',
            'name': '2-1乙 | 8-3 | 9-3 | 10-1甲',
            'description': 'NGA第24版表2默认方案：装备甲(+35%)给10-1、乙(+5%)给2-1，兼顾钢铝与快修',
            'preset': 'nga_top',
            'squads': [
                [{'expeditionId': '2-1', 'hours': 24}],
                [{'expeditionId': '8-3', 'hours': 24}],
                [{'expeditionId': '9-3', 'hours': 24}],
                [{'expeditionId': '10-1', 'hours': 24}],
            ],
            'mapOverrides': {},
        },
        {
            'id': 'nga_ref_3',
            'name': '2-1乙 | 8-3 | 9-3 | 9-4甲',
            'description': '装备甲(+35%)给9-4、乙(+5%)给2-1，日总资源最高（缺油钢首选）',
            'preset': 'nga_top',
            'squads': [
                [{'expeditionId': '2-1', 'hours': 24}],
                [{'expeditionId': '8-3', 'hours': 24}],
                [{'expeditionId': '9-3', 'hours': 24}],
                [{'expeditionId': '9-4', 'hours': 24}],
            ],
            'mapOverrides': {
                '9-4': {'engineering': 0.05, 'equip': 0.35},
                '10-1': {'engineering': 0.25, 'equip': 0.0},
            },
        },
    ],
}

_BY_CHAPTER_SLOT = {(spec.chapter, spec.slot): spec for spec in EXPEDITION_CATALOG}
_BY_ID = {spec.id: spec for spec in EXPEDITION_CATALOG}


def get_expedition(chapter: int, slot: int) -> ExpeditionSpec | None:
    return _BY_CHAPTER_SLOT.get((chapter, slot))


def get_expedition_by_id(expedition_id: str) -> ExpeditionSpec | None:
    return _BY_ID.get(expedition_id)


def calc_nga_expedition_metrics(
    spec: ExpeditionSpec,
    total_hours: float = 24.0,
    base_great_rate: float = 0.76,
    engineering_bonus: float | None = None,
    tenryuu_bonus: float | None = None,
    tatsuta_cnt_bonus: float | None = None,
    bearn_bonus: float | None = None,
    equip_bonus: float = 0.0,
    delay_minutes: float = 0.0,
    weights: tuple[float, float, float, float] = DEFAULT_RESOURCE_WEIGHTS,
) -> dict:
    """Compute NGA v24 (2026.4.16) exact single-run and expected total-duration expedition metrics."""
    eng = spec.default_engineering_bonus if engineering_bonus is None else float(engineering_bonus)
    tl = spec.default_tenryuu_bonus if tenryuu_bonus is None else float(tenryuu_bonus)
    cnt = spec.default_tatsuta_cnt_bonus if tatsuta_cnt_bonus is None else float(tatsuta_cnt_bonus)
    br = spec.default_bearn_bonus if bearn_bonus is None else float(bearn_bonus)
    eq = float(equip_bonus)

    resource_rate = (1.0 + eng) * (1.0 + tl + br) * (1.0 + eq)
    great_rate = min(1.0, max(0.0, float(base_great_rate) + cnt + br))

    def _normal(val: int) -> int:
        return math.floor(round(math.ceil(val) * resource_rate, 9))

    def _great(val: int) -> int:
        return math.floor(round(math.ceil(round(val * 1.5, 9)) * resource_rate, 9))

    normal_fuel, normal_ammo, normal_steel, normal_bauxite = (
        _normal(spec.fuel),
        _normal(spec.ammo),
        _normal(spec.steel),
        _normal(spec.bauxite),
    )
    great_fuel, great_ammo, great_steel, great_bauxite = (
        _great(spec.fuel),
        _great(spec.ammo),
        _great(spec.steel),
        _great(spec.bauxite),
    )

    cycle_hours = spec.duration_minutes / 60.0 + max(0.0, float(delay_minutes)) / 60.0
    runs = float(total_hours) / cycle_hours if cycle_hours > 0 else 0.0

    def _expected(n_val: int, g_val: int) -> float:
        return runs * (great_rate * g_val + (1.0 - great_rate) * n_val)

    exp_fuel = _expected(normal_fuel, great_fuel)
    exp_ammo = _expected(normal_ammo, great_ammo)
    exp_steel = _expected(normal_steel, great_steel)
    exp_bauxite = _expected(normal_bauxite, great_bauxite)
    exp_total = exp_fuel + exp_ammo + exp_steel + exp_bauxite

    # Admiral EXP is NOT affected by engineering/skill/equip resource bonuses (fixed in NGA 2026.4.16).
    exp_admiral = runs * (
        great_rate * math.ceil(round(spec.admiral_exp * 1.5, 9))
        + (1.0 - great_rate) * math.ceil(spec.admiral_exp)
    )

    flag_great_aff = max(0.0, spec.duration_minutes * 0.003 - 0.1)
    flag_normal_aff = flag_great_aff * 0.5
    exp_affection = runs * (great_rate * flag_great_aff + (1.0 - great_rate) * flag_normal_aff) * 2.0

    g_items = float(spec.great_item_count)
    exp_items = runs * (great_rate * g_items + (1.0 - great_rate) * (g_items / 2.0))

    wf, wa, ws, wb = weights
    weighted_total = exp_fuel * wf + exp_ammo * wa + exp_steel * ws + exp_bauxite * wb

    return {
        'resourceRate': resource_rate,
        'greatRate': great_rate,
        'runs': runs,
        'normalFuel': normal_fuel,
        'normalAmmo': normal_ammo,
        'normalSteel': normal_steel,
        'normalBauxite': normal_bauxite,
        'normalTotal': normal_fuel + normal_ammo + normal_steel + normal_bauxite,
        'greatFuel': great_fuel,
        'greatAmmo': great_ammo,
        'greatSteel': great_steel,
        'greatBauxite': great_bauxite,
        'greatTotal': great_fuel + great_ammo + great_steel + great_bauxite,
        'expectedFuel': exp_fuel,
        'expectedAmmo': exp_ammo,
        'expectedSteel': exp_steel,
        'expectedBauxite': exp_bauxite,
        'expectedTotal': exp_total,
        'weightedTotal': weighted_total,
        'expectedAdmiralExp': exp_admiral,
        'expectedAffection': exp_affection,
        'expectedItems': exp_items,
    }


def calc_24h_theory(spec: ExpeditionSpec, multiplier: float = 1.0) -> dict:
    """Calculate theoretical 24-hour full-uptime yield for an expedition."""
    runs_per_24h = 1440.0 / spec.duration_minutes if spec.duration_minutes > 0 else 0.0
    factor = runs_per_24h * multiplier
    fuel = round(spec.fuel * factor)
    ammo = round(spec.ammo * factor)
    steel = round(spec.steel * factor)
    bauxite = round(spec.bauxite * factor)
    return {
        'expeditionId': spec.id,
        'chapter': spec.chapter,
        'slot': spec.slot,
        'name': spec.name,
        'durationMinutes': spec.duration_minutes,
        'runsPer24h': round(runs_per_24h, 2),
        'baseFuel': spec.fuel,
        'baseAmmo': spec.ammo,
        'baseSteel': spec.steel,
        'baseBauxite': spec.bauxite,
        'itemId': spec.item_id,
        'itemName': get_item_name(spec.item_id),
        'baseItemCount': spec.item_count,
        'greatItemCount': spec.great_item_count,
        'normalItemDropNote': spec.normal_item_drop_note,
        'flagshipLevel': spec.flagship_level,
        'admiralExp': spec.admiral_exp,
        'recommendedFleet': spec.recommended_fleet,
        'fleetSegments': [{'text': text, 'required': req} for text, req in spec.fleet_segments],
        'defaultEngineeringBonus': spec.default_engineering_bonus,
        'defaultTenryuuBonus': spec.default_tenryuu_bonus,
        'defaultTatsutaCntBonus': spec.default_tatsuta_cnt_bonus,
        'defaultBearnBonus': spec.default_bearn_bonus,
        'topEngineeringBonus': spec.top_engineering_bonus,
        'topEquipBonus': spec.top_equip_bonus,
        'topRecommendedFleet': spec.top_recommended_fleet,
        'dailyFuel': fuel,
        'dailyAmmo': ammo,
        'dailySteel': steel,
        'dailyBauxite': bauxite,
        'dailyTotal': fuel + ammo + steel + bauxite,
    }
