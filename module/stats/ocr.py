"""OCR readers and template matchers for WarshipPilot resource and expedition statistics."""
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
import re

import cv2
import numpy as np

from module.ocr.ocr import Digit, Duration, Ocr
from module.stats.catalog import get_expedition, get_item_name

ROOT = Path(__file__).resolve().parents[2]

# 1280x720 RGB bounding boxes for home top resource bar (fuel, ammo, steel, bauxite).
HOME_RESOURCE_AREAS = [
    (630, 12, 718, 36),
    (765, 12, 853, 36),
    (900, 12, 988, 36),
    (1032, 12, 1120, 36),
]

# Phase 2: clicking the home resource bar opens an exact resource detail popup.
HOME_RESOURCE_CLICK_POS = (670, 24)
RESOURCE_DETAIL_CLOSE_POS = (180, 420)
RESOURCE_DETAIL_TITLE_SEARCH_BOX = (637, 58, 721, 91)
RESOURCE_DETAIL_AREAS = [
    (775, 58, 955, 88),
    (775, 100, 955, 130),
    (775, 140, 955, 170),
    (775, 178, 955, 208),
]

# 1280x720 RGB bounding boxes for expedition result rewards (fuel, ammo, steel, bauxite).
REWARD_AREAS = [
    (730, 152, 777, 174),
    (730, 186, 777, 208),
    (730, 220, 777, 242),
    (730, 254, 777, 276),
]

# Template match box for 远征完成 header (assets/game/expedition_reward.png, 171x45).
REWARD_TITLE_SEARCH_BOX = (550, 25, 729, 78)

# Right of the bauxite badge (x=777) to avoid overlapping resource numbers/icons.
GREAT_SUCCESS_BOX = (780, 260, 1170, 360)

# Expedition reward item card (optional drop on 远征完成).
REWARD_ITEM_CARD_BOX = (675, 345, 800, 445)
REWARD_ITEM_ICON_SEARCH_BOX = (678, 344, 800, 426)
REWARD_ITEM_COUNT_AREA = (766, 418, 803, 448)

# Chapter tile search area on 出征-远征 (baseline (20, 360, 294, 432) with +-10px margin).
CHAPTER_SEARCH_BOX = (10, 350, 304, 442)

_RESOURCE_RE = re.compile(r'^(\d+(?:\.\d+)?)([KM])?$')
_DETAIL_COUNTER_RE = re.compile(r'(\d+)/(\d+)')
_DIGITS_RE = re.compile(r'(\d+)')
_ZERO_LOOKALIKES = str.maketrans('OoQqCc', '000000')
_COUNTER_TRANSLATE = str.maketrans('IDSBOoQqCc', '1058000000')


@dataclass(frozen=True)
class HomeResourceReading:
    fuel: int
    ammo: int
    steel: int
    bauxite: int
    precision: str  # 'exact' or 'approx'
    raw_texts: tuple[str, str, str, str]
    limits: tuple[int, int, int, int] | None = None


@dataclass(frozen=True)
class ExpeditionRewardReading:
    fuel: int
    ammo: int
    steel: int
    bauxite: int
    great_success: bool
    item_id: str = ''
    item_name: str = ''
    item_count: int = 0


class _BatchDigit(Digit):
    """Digit OCR that preserves per-item validity flags across multi-area batches."""

    def __init__(self, *args, **kwargs):
        kwargs.setdefault('alphabet', '0123456789IDSBOoQqCc')
        super().__init__(*args, **kwargs)
        self.valid_flags: list[bool] = []

    def after_process(self, result):
        normalized = str(result).translate(_ZERO_LOOKALIKES)
        value = super().after_process(normalized)
        self.valid_flags.append(bool(self.last_valid))
        return value

    def ocr(self, image, direct_ocr=False):
        self.valid_flags = []
        values = super().ocr(image, direct_ocr=direct_ocr)
        return values if isinstance(values, list) else [values]


def parse_resource_text(text: str) -> tuple[int, str, bool] | None:
    """Parse an in-game resource counter string like '123456', '123.4K', or '3.2M'."""
    cleaned = text.strip().replace(',', '').replace(' ', '').upper()
    match = _RESOURCE_RE.fullmatch(cleaned)
    if not match:
        return None
    number_str, suffix = match.groups()
    if suffix is None:
        if '.' in number_str:
            return None
        return int(number_str), number_str, True
    value = float(number_str)
    scale = 1_000_000 if suffix == 'M' else 1_000
    return round(value * scale), f'{number_str}{suffix}', False


def _load_rgb(path: Path) -> np.ndarray:
    image = cv2.imdecode(np.fromfile(path, np.uint8), cv2.IMREAD_COLOR)
    if image is None:
        raise FileNotFoundError(f'无法读取模板图像：{path}')
    return cv2.cvtColor(image, cv2.COLOR_BGR2RGB)


def _white_ink_mask(patch: np.ndarray) -> np.ndarray:
    return ((patch[:, :, 0] > 185) & (patch[:, :, 1] > 185) & (patch[:, :, 2] > 185)).astype(np.uint8) * 255


@lru_cache(maxsize=1)
def _reward_title_template() -> np.ndarray:
    return _load_rgb(ROOT / 'assets' / 'game' / 'expedition_reward.png')


@lru_cache(maxsize=1)
def _resource_detail_title_mask() -> np.ndarray:
    rgb = _load_rgb(ROOT / 'assets' / 'game' / 'resource-detail-title.png')
    return _white_ink_mask(rgb)


@lru_cache(maxsize=1)
def _chapter_templates() -> list[tuple[int, np.ndarray]]:
    templates = []
    folder = ROOT / 'assets' / 'game' / 'expedition'
    for chapter in range(1, 11):
        rgb = _load_rgb(folder / f'tile-ch{chapter}.png')
        templates.append((chapter, cv2.cvtColor(rgb, cv2.COLOR_RGB2GRAY)))
    return templates


def _load_item_templates(folder: Path) -> list[tuple[str, np.ndarray]]:
    if not folder.exists():
        return []
    return [(path.stem, _load_rgb(path)) for path in sorted(folder.glob('*.png'))]


@lru_cache(maxsize=1)
def _reward_item_templates() -> list[tuple[str, np.ndarray]]:
    return _load_item_templates(ROOT / 'assets' / 'game' / 'expedition-items')


@lru_cache(maxsize=1)
def _list_item_templates() -> list[tuple[str, np.ndarray]]:
    return _load_item_templates(ROOT / 'assets' / 'game' / 'expedition-list-items')


def read_home_resources(image: np.ndarray) -> HomeResourceReading | None:
    """Read fuel, ammo, steel and bauxite from the 港区 top resource bar."""
    if image is None or image.shape[:2] != (720, 1280):
        return None
    reader = Ocr(HOME_RESOURCE_AREAS, letter=(255, 255, 255), threshold=128,
                 alphabet='0123456789.KM', name='HOME_RESOURCES')
    texts = reader.ocr(image)
    if not isinstance(texts, list) or len(texts) != 4:
        return None
    parsed = [parse_resource_text(item) for item in texts]
    if any(item is None for item in parsed):
        return None
    values = [item[0] for item in parsed]
    raws = tuple(item[1] for item in parsed)
    exact = all(item[2] for item in parsed)
    return HomeResourceReading(
        fuel=values[0],
        ammo=values[1],
        steel=values[2],
        bauxite=values[3],
        precision='exact' if exact else 'approx',
        raw_texts=raws,
    )


def is_resource_detail_popup(image: np.ndarray, threshold: float = 0.75) -> bool:
    """Detect whether the 港区 '资源产量' exact-resource detail popup is open."""
    if image is None or image.shape[:2] != (720, 1280):
        return False
    x0, y0, x1, y1 = RESOURCE_DETAIL_TITLE_SEARCH_BOX
    template = _resource_detail_title_mask()
    patch = _white_ink_mask(image[y0:y1, x0:x1])
    if patch.shape[0] < template.shape[0] or patch.shape[1] < template.shape[1]:
        return False
    score = float(cv2.matchTemplate(patch, template, cv2.TM_CCOEFF_NORMED).max())
    return score >= threshold


def read_resource_detail_exact(image: np.ndarray) -> HomeResourceReading | None:
    """Read exact fuel, ammo, steel and bauxite integers from the 港区 '资源产量' popup."""
    if not is_resource_detail_popup(image):
        return None
    reader = Ocr(
        RESOURCE_DETAIL_AREAS,
        letter=(255, 255, 255),
        threshold=128,
        alphabet='0123456789/IDSBOoQqCc',
        name='RESOURCE_DETAIL',
    )
    texts = reader.ocr(image)
    if not isinstance(texts, list) or len(texts) != 4:
        return None
    values: list[int] = []
    limits: list[int] = []
    raws: list[str] = []
    for raw in texts:
        cleaned = str(raw).translate(_COUNTER_TRANSLATE)
        match = _DETAIL_COUNTER_RE.search(cleaned)
        if not match:
            return None
        val, lim = int(match.group(1)), int(match.group(2))
        values.append(val)
        limits.append(lim)
        raws.append(str(val))
    return HomeResourceReading(
        fuel=values[0],
        ammo=values[1],
        steel=values[2],
        bauxite=values[3],
        precision='exact',
        raw_texts=tuple(raws),
        limits=tuple(limits),
    )


def is_expedition_reward_page(image: np.ndarray, threshold: float = 0.85) -> bool:
    """Verify the frame is the expedition result screen rather than a sortie battle result."""
    if image is None or image.shape[:2] != (720, 1280):
        return False
    x0, y0, x1, y1 = REWARD_TITLE_SEARCH_BOX
    template = _reward_title_template()
    patch = image[y0:y1, x0:x1]
    if patch.shape[0] < template.shape[0] or patch.shape[1] < template.shape[1]:
        return False
    score = float(cv2.matchTemplate(patch, template, cv2.TM_CCOEFF_NORMED).max())
    return score >= threshold


def detect_great_success(image: np.ndarray) -> bool:
    """Detect golden '远征大成功！' banner in the non-overlapping right ROI."""
    x0, y0, x1, y1 = GREAT_SUCCESS_BOX
    roi = image[y0:y1, x0:x1]
    if roi.size == 0:
        return False
    mask = (roi[:, :, 0] > 220) & (roi[:, :, 1] > 175) & (roi[:, :, 2] < 110)
    return float(mask.mean()) >= 0.08


def _match_best_template(patch: np.ndarray, templates: list[tuple[str, np.ndarray]]) -> tuple[str | None, float]:
    best_id: str | None = None
    best_score = -1.0
    for item_id, template in templates:
        if patch.shape[0] < template.shape[0] or patch.shape[1] < template.shape[1]:
            continue
        score = float(cv2.matchTemplate(patch, template, cv2.TM_CCOEFF_NORMED).max())
        if score > best_score:
            best_score = score
            best_id = item_id
    return best_id, best_score


def read_expedition_item(
    image: np.ndarray,
    chapter: int = 0,
    slot: int = 0,
    fallback_item_id: str | None = None,
    threshold: float = 0.78,
) -> tuple[str, str, int]:
    """Read optional expedition reward item (item_id, item_name, item_count) on 远征完成."""
    if image is None or image.shape[:2] != (720, 1280):
        return '', '', 0
    x0, y0, x1, y1 = REWARD_ITEM_CARD_BOX
    card_patch = image[y0:y1, x0:x1]
    if card_patch.size == 0 or float((card_patch.mean(axis=2) > 120).mean()) < 0.35:
        return '', '', 0

    sx0, sy0, sx1, sy1 = REWARD_ITEM_ICON_SEARCH_BOX
    icon_patch = image[sy0:sy1, sx0:sx1]
    matched_id, score = _match_best_template(icon_patch, _reward_item_templates())
    spec = get_expedition(chapter, slot) if chapter and slot else None
    if matched_id is not None and score >= threshold:
        item_id = matched_id
    elif fallback_item_id:
        item_id = fallback_item_id
    elif spec and spec.item_id:
        item_id = spec.item_id
    else:
        item_id = 'other'

    reader = Ocr(
        [REWARD_ITEM_COUNT_AREA],
        letter=(255, 255, 255),
        threshold=128,
        alphabet='0123456789IDSBOoQqCc',
        name='EXPEDITION_ITEM_COUNT',
    )
    texts = reader.ocr(image)
    raw = texts[0] if isinstance(texts, list) and texts else str(texts or '')
    cleaned = str(raw).translate(_COUNTER_TRANSLATE)
    match = _DIGITS_RE.search(cleaned)
    count = int(match.group(1)) if match else 0
    if not 1 <= count <= 99:
        count = spec.item_count if spec and spec.item_count > 0 else 1
    return item_id, get_item_name(item_id), count


def read_expedition_reward(
    image: np.ndarray,
    chapter: int = 0,
    slot: int = 0,
    fallback_item_id: str | None = None,
) -> ExpeditionRewardReading | None:
    """Read exact earned fuel, ammo, steel, bauxite, item and great-success flag from 远征完成."""
    if not is_expedition_reward_page(image):
        return None
    reader = _BatchDigit(REWARD_AREAS, letter=(231, 178, 115), threshold=110, name='EXPEDITION_REWARD')
    values = reader.ocr(image)
    if len(values) != 4 or len(reader.valid_flags) != 4 or not all(reader.valid_flags):
        return None
    if sum(values) <= 0:
        return None
    item_id, item_name, item_count = read_expedition_item(
        image, chapter=chapter, slot=slot, fallback_item_id=fallback_item_id
    )
    return ExpeditionRewardReading(
        fuel=values[0],
        ammo=values[1],
        steel=values[2],
        bauxite=values[3],
        great_success=detect_great_success(image),
        item_id=item_id,
        item_name=item_name,
        item_count=item_count,
    )


def match_expedition_chapter(image: np.ndarray, threshold: float = 0.90) -> int | None:
    """Match selected chapter tile (1..10) on 出征-远征 using template search margin."""
    if image is None or image.shape[:2] != (720, 1280):
        return None
    x0, y0, x1, y1 = CHAPTER_SEARCH_BOX
    patch = cv2.cvtColor(image[y0:y1, x0:x1], cv2.COLOR_RGB2GRAY)
    best_chapter = None
    best_score = -1.0
    for chapter, template in _chapter_templates():
        if patch.shape[0] < template.shape[0] or patch.shape[1] < template.shape[1]:
            continue
        score = float(cv2.matchTemplate(patch, template, cv2.TM_CCOEFF_NORMED).max())
        if score > best_score:
            best_score = score
            best_chapter = chapter
    if best_chapter is not None and best_score >= threshold:
        return best_chapter
    return None


def read_list_slot_rewards(image: np.ndarray, row: int) -> tuple[int, int, int, int] | None:
    """Read base fuel, ammo, steel, bauxite of slot `row` (0..3) on 出征-远征."""
    if image is None or image.shape[:2] != (720, 1280) or not 0 <= row <= 3:
        return None
    y0 = round(195 + 142.5 * row)
    areas = [
        (436, y0, 482, y0 + 24),
        (515, y0, 561, y0 + 24),
        (596, y0, 642, y0 + 24),
        (670, y0, 725, y0 + 24),
    ]
    reader = _BatchDigit(areas, letter=(200, 180, 94), threshold=120, name=f'EXPEDITION_SLOT_{row + 1}')
    values = reader.ocr(image)
    if len(values) != 4 or len(reader.valid_flags) != 4 or not all(reader.valid_flags):
        return None
    if sum(values) <= 0:
        return None
    return values[0], values[1], values[2], values[3]


def read_list_slot_item(image: np.ndarray, row: int, threshold: float = 0.78) -> tuple[str, int] | None:
    """Read optional reward item (item_id, base_count) of slot `row` (0..3) on 出征-远征."""
    if image is None or image.shape[:2] != (720, 1280) or not 0 <= row <= 3:
        return None
    y0 = round(176 + 142.5 * row)
    search = image[y0 - 3:y0 + 49, 940:1002]
    if search.size == 0:
        return None
    nonwhite = float(((search[:, :, 0] < 225) | (search[:, :, 1] < 225) | (search[:, :, 2] < 225)).mean())
    if nonwhite < 0.05:
        return '', 0
    best_id, best_score = _match_best_template(search, _list_item_templates())
    if best_id is None or best_score < threshold:
        return None
    reader = Ocr(
        [(995, y0 + 4, 1055, y0 + 40)],
        letter=(30, 30, 30),
        threshold=128,
        alphabet='xX0123456789IDSBOoQqCc',
        name=f'EXPEDITION_SLOT_ITEM_{row + 1}',
    )
    texts = reader.ocr(image)
    raw = texts[0] if isinstance(texts, list) and texts else str(texts or '')
    cleaned = str(raw).upper().lstrip('X').translate(_COUNTER_TRANSLATE)
    match = _DIGITS_RE.search(cleaned)
    count = int(match.group(1)) if match else 1
    if not 1 <= count <= 99:
        count = 1
    return best_id, count


def read_idle_slot_durations(image: np.ndarray) -> dict[int, int]:
    """Read grey base durations (in minutes) for idle slots (0..3) on 出征-远征."""
    if image is None or image.shape[:2] != (720, 1280):
        return {}
    from module.expedition import timer as exp_timer
    gray = cv2.cvtColor(image, cv2.COLOR_RGB2GRAY)
    idle_rows = [row for row in range(len(exp_timer.ROW_TOPS)) if exp_timer.row_state(gray, row) == 'idle']
    if not idle_rows:
        return {}
    areas = [exp_timer.row_area(row) for row in idle_rows]
    reader = Duration(areas, letter=(180, 180, 180), threshold=45, name='EXPEDITION_IDLE_DURATION')
    values = reader.ocr(image)
    values = values if isinstance(values, list) else [values]
    durations: dict[int, int] = {}
    for row, val, ok in zip(idle_rows, values, reader.last_valid):
        minutes = int(val.total_seconds()) // 60
        if ok and minutes >= 1:
            durations[row] = minutes
    return durations


def scan_expedition_chapter(image: np.ndarray) -> dict | None:
    """Scan chapter number, running slots, idle durations, and base rewards on 出征-远征."""
    chapter = match_expedition_chapter(image)
    if chapter is None:
        return None
    from module.expedition import timer as exp_timer
    gray = cv2.cvtColor(image, cv2.COLOR_RGB2GRAY)
    states = [exp_timer.row_state(gray, row) for row in range(len(exp_timer.ROW_TOPS))]
    durations = read_idle_slot_durations(image)
    slots = []
    running_slots = []
    for row, state in enumerate(states):
        if state == 'none':
            continue
        if state == 'running':
            running_slots.append(row + 1)
        rewards = read_list_slot_rewards(image, row)
        item = read_list_slot_item(image, row)
        slots.append({
            'slot': row + 1,
            'state': state,
            'duration_minutes': durations.get(row),
            'rewards': rewards,
            'item': item,
        })
    return {
        'chapter': chapter,
        'running_slots': running_slots,
        'slots': slots,
    }
