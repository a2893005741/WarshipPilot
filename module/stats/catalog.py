"""Static catalog of Warship Girls R expeditions (chapters 1 to 10) and 24h theory calculations."""
from dataclasses import dataclass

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


def get_item_name(item_id: str) -> str:
    return ITEM_CATALOG.get(item_id, '') if item_id else ''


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
    item_count: int = 0


# Chapters 1-3 and 10 are verified against live screenshots in evidence/.
EXPEDITION_CATALOG: tuple[ExpeditionSpec, ...] = (
    # Chapter 1
    ExpeditionSpec('1-1', 1, 1, '舰炮演练', 15, 0, 30, 0, 0),
    ExpeditionSpec('1-2', 1, 2, '作战演练', 30, 0, 30, 30, 0, 'fast_repair', 1),
    ExpeditionSpec('1-3', 1, 3, '近海巡逻', 30, 30, 30, 30, 0),
    ExpeditionSpec('1-4', 1, 4, '反潜演练', 60, 0, 100, 0, 0, 'fast_build', 1),
    # Chapter 2
    ExpeditionSpec('2-1', 2, 1, '护航任务', 120, 150, 175, 20, 20, 'ship_blueprint', 1),
    ExpeditionSpec('2-2', 2, 2, '防空演习', 45, 0, 0, 0, 75),
    ExpeditionSpec('2-3', 2, 3, '观旗演练', 60, 0, 0, 50, 30, 'equipment_blueprint', 1),
    ExpeditionSpec('2-4', 2, 4, '观旗仪式', 180, 50, 100, 50, 50, 'fast_repair', 1),
    # Chapter 3
    ExpeditionSpec('3-1', 3, 1, '护卫任务', 240, 350, 0, 0, 0, 'equipment_blueprint', 1),
    ExpeditionSpec('3-2', 3, 2, '舰队前哨侦察', 90, 50, 0, 50, 30, 'fast_build', 1),
    ExpeditionSpec('3-3', 3, 3, '铝材运输', 300, 0, 0, 0, 250),
    ExpeditionSpec('3-4', 3, 4, '资源运输', 480, 50, 250, 200, 50, 'ship_blueprint', 1),
    # Chapter 4
    ExpeditionSpec('4-1', 4, 1, '突破封锁线', 240, 240, 300, 0, 0, 'fast_repair', 1),
    ExpeditionSpec('4-2', 4, 2, '火力支援', 360, 0, 240, 200, 0, 'fast_build', 1),
    ExpeditionSpec('4-3', 4, 3, '支援机动部队', 720, 0, 0, 300, 400, 'ship_blueprint', 1),
    ExpeditionSpec('4-4', 4, 4, '联合登陆行动', 210, 0, 200, 0, 90),
    # Chapter 5
    ExpeditionSpec('5-1', 5, 1, '武装侦查', 120, 120, 0, 120, 0, 'fast_build', 1),
    ExpeditionSpec('5-2', 5, 2, '主力舰出动', 300, 0, 0, 0, 180, 'equipment_blueprint', 1),
    ExpeditionSpec('5-3', 5, 3, '航空援护', 60, 60, 80, 0, 0),
    ExpeditionSpec('5-4', 5, 4, '夜间强袭作战', 120, 0, 0, 200, 0, 'fast_repair', 1),
    # Chapter 6
    ExpeditionSpec('6-1', 6, 1, '北冰洋航线', 540, 800, 0, 0, 0),
    ExpeditionSpec('6-2', 6, 2, '袭击作战', 180, 0, 200, 200, 0, 'ship_blueprint', 1),
    ExpeditionSpec('6-3', 6, 3, '联合舰队演习', 240, 200, 0, 0, 100, 'ship_blueprint', 1),
    ExpeditionSpec('6-4', 6, 4, '封锁作战', 720, 0, 1000, 0, 0, 'equipment_blueprint', 1),
    # Chapter 7
    ExpeditionSpec('7-1', 7, 1, '强击潜艇洞库', 600, 0, 0, 0, 600),
    ExpeditionSpec('7-2', 7, 2, '大西洋反潜护航', 1200, 600, 600, 600, 0, 'fast_build', 1),
    ExpeditionSpec('7-3', 7, 3, '突袭军港', 1440, 0, 0, 2100, 0, 'ship_blueprint', 1),
    ExpeditionSpec('7-4', 7, 4, '航空封锁线', 2880, 0, 1500, 0, 300, 'fast_repair', 1),
    # Chapter 8
    ExpeditionSpec('8-1', 8, 1, '加勒比海域航空演习', 300, 0, 150, 0, 150, 'fast_build', 1),
    ExpeditionSpec('8-2', 8, 2, '加勒比海域战舰演习', 360, 300, 0, 150, 0, 'fast_repair', 1),
    ExpeditionSpec('8-3', 8, 3, '特遣舰队巡航', 480, 700, 600, 0, 0, 'ship_blueprint', 1),
    ExpeditionSpec('8-4', 8, 4, '远洋袭击任务', 420, 300, 0, 300, 300),
    # Chapter 9
    ExpeditionSpec('9-1', 9, 1, '遥感跟踪测绘任务', 120, 140, 40, 210, 0, 'ship_blueprint', 1),
    ExpeditionSpec('9-2', 9, 2, '后勤运输任务', 180, 0, 30, 70, 270, 'fast_repair', 1),
    ExpeditionSpec('9-3', 9, 3, '航空补给任务', 240, 90, 0, 0, 420, 'fast_build', 1),
    ExpeditionSpec('9-4', 9, 4, '后勤整备任务', 240, 0, 0, 550, 0, 'equipment_blueprint', 1),
    # Chapter 10
    ExpeditionSpec('10-1', 10, 1, '前沿侦测任务', 360, 120, 0, 600, 400, 'fast_repair', 1),
)

_BY_CHAPTER_SLOT = {(spec.chapter, spec.slot): spec for spec in EXPEDITION_CATALOG}
_BY_ID = {spec.id: spec for spec in EXPEDITION_CATALOG}


def get_expedition(chapter: int, slot: int) -> ExpeditionSpec | None:
    return _BY_CHAPTER_SLOT.get((chapter, slot))


def get_expedition_by_id(expedition_id: str) -> ExpeditionSpec | None:
    return _BY_ID.get(expedition_id)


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
        'dailyFuel': fuel,
        'dailyAmmo': ammo,
        'dailySteel': steel,
        'dailyBauxite': bauxite,
        'dailyTotal': fuel + ammo + steel + bauxite,
    }
