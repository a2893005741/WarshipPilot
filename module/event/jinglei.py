"""《惊雷行动》冬季活动困难模式（Ex-7 ~ Ex-12，含 α/β 入口）1280x720 识别与坐标映射。"""
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

import cv2
import numpy as np

OverviewMode = Literal['hard', 'normal']
EntryName = Literal['alpha', 'beta']
EntryState = Literal['on', 'off', 'locked']

# 1280x720 实机界面测绘坐标（来自 DESKTOP-3F63TNA 1280x720 无损截图）
HOME_BANNER_CENTER = (1188, 348)         # 港区右侧《惊雷行动》横幅中心（原 540x960 (278, 891)）
OVERVIEW_BACK_BTN = (48, 42)             # 活动总览页左上角返回按钮 <
OVERVIEW_MODE_BTN = (90, 680)            # 活动总览页左下角「简单模式 / 困难模式>>>」切换按钮

# 困难模式 Ex-7 ~ Ex-12（游戏内编号 7..12，对应原脚本 图=6..11）节点区域点击坐标
HARD_STAGE_CENTERS: dict[int, tuple[int, int]] = {
    7: (200, 220),   # Ex-7 夜幕突袭(困难)
    8: (225, 480),   # Ex-8 港湾暗流(困难)
    9: (530, 200),   # Ex-9 近距突击(困难)
    10: (555, 470),  # Ex-10 短兵相接(困难)
    11: (960, 220),  # Ex-11 火球爆发(困难)
    12: (960, 465),  # Ex-12 以小搏大(困难)
}

STAGE_NAMES: dict[int, str] = {
    7: 'Ex-7 夜幕突袭(困难)',
    8: 'Ex-8 港湾暗流(困难)',
    9: 'Ex-9 近距突击(困难)',
    10: 'Ex-10 短兵相接(困难)',
    11: 'Ex-11 火球爆发(困难)',
    12: 'Ex-12 以小搏大(困难)',
}

# 有双入口（α/β）的困难关卡编号
DUAL_ENTRY_STAGES = frozenset({9, 10, 11, 12})

# 单图出击准备页右侧按钮坐标（1280x720 边框中心）
DETAIL_CLOSE_BTN = (1232, 74)            # 右上角红色关闭 ×
DETAIL_PREP_BTN = (1108, 621)            # 右下角蓝色「出击准备」
ENTRY_BTNS: dict[EntryName, tuple[int, int]] = {
    'alpha': (1105, 430),                # 第 1 个入口按钮（α入口）
    'beta': (1106, 498),                 # 第 2 个入口按钮（β入口 / ---）
}

# 模板检索 ROI：(x1, y1, x2, y2)，留出少量容错边距
ROI_OVERVIEW_TITLE = (548, 14, 812, 68)
ROI_OVERVIEW_MODE_BTN = (10, 642, 188, 708)
ROI_DETAIL_PREP_BTN = (978, 590, 1240, 654)
ROI_DETAIL_POINTS_HEADER = (978, 86, 1238, 148)
ROI_DETAIL_STAGE_TITLE = (82, 44, 326, 88)
ROI_ENTRY_ALPHA = (1042, 404, 1170, 456)
ROI_ENTRY_BETA = (1042, 473, 1170, 525)

# 原脚本 main.216（540x960）旧活动坐标 -> 1280x720 实机坐标映射表
LEGACY_OVERVIEW_TAPS: dict[tuple[int, int], tuple[int, int]] = {
    (43, 54): OVERVIEW_MODE_BTN,
    (399, 80): HARD_STAGE_CENTERS[7],
    (419, 576): HARD_STAGE_CENTERS[8],
    (416, 751): HARD_STAGE_CENTERS[9],
    (248, 192): HARD_STAGE_CENTERS[10],
    (201, 460): HARD_STAGE_CENTERS[11],
    (141, 750): HARD_STAGE_CENTERS[12],
}
LEGACY_DETAIL_TAPS: dict[tuple[int, int], tuple[int, int]] = {
    (485, 924): DETAIL_CLOSE_BTN,
    (66, 838): DETAIL_PREP_BTN,
}


def to_legacy_canvas(sx: int | float, sy: int | float) -> tuple[int, int]:
    """将 1280x720 横屏像素坐标转换为原脚本 540x960 竖屏画布坐标。"""
    vx = round(539 - float(sy) * 539 / 719)
    vy = round(float(sx) * 959 / 1279)
    return int(vx), int(vy)


def _load_rgb_template(path: Path) -> np.ndarray:
    raw = path.read_bytes()
    bgr = cv2.imdecode(np.frombuffer(raw, np.uint8), cv2.IMREAD_COLOR)
    if bgr is None:
        raise FileNotFoundError(f'无法读取活动模板：{path}')
    return cv2.cvtColor(bgr, cv2.COLOR_BGR2RGB)


def _match_score(rgb: np.ndarray, roi: tuple[int, int, int, int], template: np.ndarray) -> float:
    x1, y1, x2, y2 = roi
    patch = rgb[y1:y2, x1:x2]
    if patch.shape[0] < template.shape[0] or patch.shape[1] < template.shape[1]:
        return 0.0
    result = cv2.matchTemplate(patch, template, cv2.TM_CCOEFF_NORMED)
    return float(result.max())


def _is_near_tap(lx: float, ly: float, target: tuple[int, int], tol: int = 8) -> bool:
    return abs(lx - target[0]) <= tol and abs(ly - target[1]) <= tol


@dataclass
class JingLeiTemplates:
    overview_title_hard: np.ndarray
    overview_title_normal: np.ndarray
    mode_btn_hard: np.ndarray
    mode_btn_normal: np.ndarray
    detail_points_header: np.ndarray
    detail_prep_btn: np.ndarray
    entry_alpha_on: np.ndarray
    entry_alpha_off: np.ndarray
    entry_beta_on: np.ndarray
    entry_beta_off: np.ndarray
    entry_locked: np.ndarray
    stages: dict[int, np.ndarray]

    @classmethod
    def load(cls, resources: Path) -> 'JingLeiTemplates':
        folder = resources / 'assets' / 'game' / 'event_jinglei'
        return cls(
            overview_title_hard=_load_rgb_template(folder / 'overview_title_hard.png'),
            overview_title_normal=_load_rgb_template(folder / 'overview_title_normal.png'),
            mode_btn_hard=_load_rgb_template(folder / 'mode_btn_hard.png'),
            mode_btn_normal=_load_rgb_template(folder / 'mode_btn_normal.png'),
            detail_points_header=_load_rgb_template(folder / 'detail_points_header.png'),
            detail_prep_btn=_load_rgb_template(folder / 'detail_prep_btn.png'),
            entry_alpha_on=_load_rgb_template(folder / 'entry_alpha_on.png'),
            entry_alpha_off=_load_rgb_template(folder / 'entry_alpha_off.png'),
            entry_beta_on=_load_rgb_template(folder / 'entry_beta_on.png'),
            entry_beta_off=_load_rgb_template(folder / 'entry_beta_off.png'),
            entry_locked=_load_rgb_template(folder / 'entry_locked.png'),
            stages={num: _load_rgb_template(folder / f'stage_ex{num}.png') for num in range(7, 13)},
        )


class JingLeiAdapter:
    """《惊雷行动》活动识别、入口切换与原脚本坐标适配。"""

    def __init__(self, resources: Path):
        self.templates = JingLeiTemplates.load(resources)

    def is_stage_detail_page(self, rgb: np.ndarray) -> bool:
        """判断是否处于单图出击准备弹窗页（需优先于总览页判别）。"""
        prep_score = _match_score(rgb, ROI_DETAIL_PREP_BTN, self.templates.detail_prep_btn)
        header_score = _match_score(rgb, ROI_DETAIL_POINTS_HEADER, self.templates.detail_points_header)
        return prep_score >= 0.85 and header_score >= 0.80

    def detect_overview(self, rgb: np.ndarray) -> OverviewMode | None:
        """若处于《惊雷行动》选图总览页，返回 'hard' 或 'normal'；否则返回 None。"""
        if self.is_stage_detail_page(rgb):
            return None
        hard_title = _match_score(rgb, ROI_OVERVIEW_TITLE, self.templates.overview_title_hard)
        norm_title = _match_score(rgb, ROI_OVERVIEW_TITLE, self.templates.overview_title_normal)
        hard_btn = _match_score(rgb, ROI_OVERVIEW_MODE_BTN, self.templates.mode_btn_hard)
        norm_btn = _match_score(rgb, ROI_OVERVIEW_MODE_BTN, self.templates.mode_btn_normal)
        hard_score = (hard_title + hard_btn) / 2
        norm_score = (norm_title + norm_btn) / 2
        if max(hard_score, norm_score) < 0.78:
            return None
        # 模板白字+纯色底在归一化相关上分值接近，结合标题横幅 R-B 与左下按钮 B-R 通道差值做确定性判别
        title_patch = rgb[22:60, 565:795].astype(np.int16)
        title_rb = float(np.mean(title_patch[:, :, 0] - title_patch[:, :, 2]))
        btn_patch = rgb[654:696, 24:170].astype(np.int16)
        btn_br = float(np.mean(btn_patch[:, :, 2] - btn_patch[:, :, 0]))
        if title_rb > 30 and btn_br > 20:
            return 'hard'
        if title_rb < -30 and btn_br < -30:
            return 'normal'
        return 'hard' if hard_score >= norm_score else 'normal'

    def detect_stage_detail(self, rgb: np.ndarray) -> int | None:
        """在单图出击准备页识别当前关卡（返回 7..12，未命中返回 None）。"""
        if not self.is_stage_detail_page(rgb):
            return None
        scored = sorted(
            ((_match_score(rgb, ROI_DETAIL_STAGE_TITLE, tmpl), num) for num, tmpl in self.templates.stages.items()),
            reverse=True,
        )
        best_score, best_num = scored[0]
        second_score = scored[1][0] if len(scored) > 1 else 0.0
        if best_score < 0.84 or (best_score - second_score) < 0.05:
            return None
        return best_num

    def detect_entry_states(self, rgb: np.ndarray) -> tuple[EntryState | None, EntryState | None]:
        """返回单图出击准备页 (α入口状态, β入口状态)。"""
        if not self.is_stage_detail_page(rgb):
            return None, None
        return (
            self._classify_entry(rgb, ROI_ENTRY_ALPHA, self.templates.entry_alpha_on, self.templates.entry_alpha_off),
            self._classify_entry(rgb, ROI_ENTRY_BETA, self.templates.entry_beta_on, self.templates.entry_beta_off),
        )

    def _classify_entry(
        self,
        rgb: np.ndarray,
        roi: tuple[int, int, int, int],
        on_tmpl: np.ndarray,
        off_tmpl: np.ndarray,
    ) -> EntryState | None:
        scores: list[tuple[float, EntryState]] = [
            (_match_score(rgb, roi, on_tmpl), 'on'),
            (_match_score(rgb, roi, off_tmpl), 'off'),
            (_match_score(rgb, roi, self.templates.entry_locked), 'locked'),
        ]
        scores.sort(reverse=True)
        best_score, best_state = scores[0]
        return best_state if best_score >= 0.80 else None

    def resolve_legacy_points(self, rgb: np.ndarray, expression: str) -> bool | None:
        """接管原脚本在选图页检查简单/困难模式的像素表达式。"""
        if expression not in ('499|367|BB7125', '499|367|272187'):
            return None
        mode = self.detect_overview(rgb)
        if mode is None:
            return None
        if expression == '499|367|BB7125':
            return mode == 'normal'
        return mode == 'hard'

    def map_legacy_tap(self, page: str | None, lx: float, ly: float) -> tuple[int, int] | None:
        """将原脚本在旧活动页的 540x960 点击坐标重映射到《惊雷行动》坐标。"""
        if page == '最强之舟选图':
            mapping = LEGACY_OVERVIEW_TAPS
        elif page == '最强之舟出击准备':
            mapping = LEGACY_DETAIL_TAPS
        else:
            return None
        for old_pt, screen_pt in mapping.items():
            if _is_near_tap(lx, ly, old_pt):
                return to_legacy_canvas(*screen_pt)
        return None
