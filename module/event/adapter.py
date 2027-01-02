"""通用活动困难模式（Ex-7 ~ Ex-12，含 α/β 入口）1280x720 识别与坐标映射适配器。"""
from dataclasses import dataclass
import json
from pathlib import Path
from typing import Literal

import cv2
import numpy as np

OverviewMode = Literal['hard', 'normal']
EntryName = Literal['alpha', 'beta']
EntryState = Literal['on', 'off', 'locked']

QUIZ_CANCEL_BTN = (793, 407)
QUIZ_TITLE_ROI = (376, 170, 564, 230)
QUIZ_BODY_ROI = (528, 270, 752, 332)
QUIZ_CONFIRM_PIXEL = (425, 409)
QUIZ_CANCEL_PIXEL = (735, 407)


def to_legacy_canvas(sx: int | float, sy: int | float) -> tuple[int, int]:
    """将 1280x720 横屏像素坐标转换为原脚本 540x960 竖屏画布坐标。"""
    vx = round(539 - float(sy) * 539 / 719)
    vy = round(float(sx) * 959 / 1279)
    return int(vx), int(vy)


def _pair(raw: list[int] | tuple[int, int]) -> tuple[int, int]:
    return int(raw[0]), int(raw[1])


def _rect(raw: list[int] | tuple[int, int, int, int]) -> tuple[int, int, int, int]:
    return int(raw[0]), int(raw[1]), int(raw[2]), int(raw[3])


@dataclass(frozen=True)
class EventConfig:
    """从 assets/game/event/config.json 加载的当前活动数据配置。"""

    name: str
    slug: str
    home_banner_center: tuple[int, int]
    overview_back_btn: tuple[int, int]
    overview_mode_btn: tuple[int, int]
    detail_close_btn: tuple[int, int]
    detail_prep_btn: tuple[int, int]
    entry_btns: dict[EntryName, tuple[int, int]]
    hard_stage_centers: dict[int, tuple[int, int]]
    stage_names: dict[int, str]
    dual_entry_stages: frozenset[int]
    rois: dict[str, tuple[int, int, int, int]]
    crops: dict[str, tuple[int, int, int, int]]
    color_check: dict[str, tuple[int, int, int, int]]

    @classmethod
    def from_dict(cls, data: dict) -> 'EventConfig':
        return cls(
            name=str(data['name']),
            slug=str(data['slug']),
            home_banner_center=_pair(data['home_banner_center']),
            overview_back_btn=_pair(data['overview_back_btn']),
            overview_mode_btn=_pair(data['overview_mode_btn']),
            detail_close_btn=_pair(data['detail_close_btn']),
            detail_prep_btn=_pair(data['detail_prep_btn']),
            entry_btns={
                'alpha': _pair(data['entry_btns']['alpha']),
                'beta': _pair(data['entry_btns']['beta']),
            },
            hard_stage_centers={int(k): _pair(v) for k, v in data['hard_stage_centers'].items()},
            stage_names={int(k): str(v) for k, v in data['stage_names'].items()},
            dual_entry_stages=frozenset(int(x) for x in data['dual_entry_stages']),
            rois={k: _rect(v) for k, v in data['rois'].items()},
            crops={k: _rect(v) for k, v in data['crops'].items()},
            color_check={k: _rect(v) for k, v in data['color_check'].items()},
        )


def load_event_config(resources: Path) -> EventConfig:
    """加载 assets/game/event/config.json。"""
    path = resources / 'assets' / 'game' / 'event' / 'config.json'
    return EventConfig.from_dict(json.loads(path.read_text(encoding='utf-8')))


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
class EventTemplates:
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
    quiz_title: np.ndarray | None = None
    quiz_body: np.ndarray | None = None

    @classmethod
    def load(cls, resources: Path) -> 'EventTemplates':
        folder = resources / 'assets' / 'game' / 'event'
        quiz_title_path = resources / 'assets' / 'game' / 'event-quiz-title.png'
        quiz_body_path = resources / 'assets' / 'game' / 'event-quiz-body.png'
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
            quiz_title=_load_rgb_template(quiz_title_path) if quiz_title_path.is_file() else None,
            quiz_body=_load_rgb_template(quiz_body_path) if quiz_body_path.is_file() else None,
        )


class EventAdapter:
    """数据驱动的活动识别、入口切换与原脚本坐标适配。"""

    def __init__(self, resources: Path):
        self.config = load_event_config(resources)
        self.templates = EventTemplates.load(resources)
        c = self.config
        self._home_taps: dict[tuple[int, int], tuple[int, int]] = {
            (278, 891): c.home_banner_center,
        }
        self._overview_taps: dict[tuple[int, int], tuple[int, int]] = {
            (43, 54): c.overview_mode_btn,
            (399, 80): c.hard_stage_centers[7],
            (419, 576): c.hard_stage_centers[8],
            (416, 751): c.hard_stage_centers[9],
            (248, 192): c.hard_stage_centers[10],
            (201, 460): c.hard_stage_centers[11],
            (141, 750): c.hard_stage_centers[12],
        }
        self._detail_taps: dict[tuple[int, int], tuple[int, int]] = {
            (485, 924): c.detail_close_btn,
            (66, 838): c.detail_prep_btn,
        }

    def is_quiz_dialog(self, rgb: np.ndarray) -> bool:
        """判断是否处于活动选图页弹出的跨天「确认答题」对话框。"""
        if self.templates.quiz_title is None or self.templates.quiz_body is None:
            return False
        if _match_score(rgb, QUIZ_TITLE_ROI, self.templates.quiz_title) < 0.90:
            return False
        if _match_score(rgb, QUIZ_BODY_ROI, self.templates.quiz_body) < 0.90:
            return False
        cx, cy = QUIZ_CONFIRM_PIXEL
        kx, ky = QUIZ_CANCEL_PIXEL
        confirm_ok = bool(np.all(np.abs(rgb[cy, cx].astype(np.int16) - np.array([29, 125, 215])) <= 40))
        cancel_ok = bool(np.all(np.abs(rgb[ky, kx].astype(np.int16) - np.array([156, 37, 37])) <= 40))
        return confirm_ok and cancel_ok

    def is_stage_detail_page(self, rgb: np.ndarray) -> bool:
        """判断是否处于单图出击准备弹窗页（优先于总览页判别）。"""
        rois = self.config.rois
        prep_score = _match_score(rgb, rois['detail_prep_btn'], self.templates.detail_prep_btn)
        header_score = _match_score(rgb, rois['detail_points_header'], self.templates.detail_points_header)
        return prep_score >= 0.85 and header_score >= 0.80

    def detect_overview(self, rgb: np.ndarray) -> OverviewMode | None:
        """若处于活动选图总览页，返回 'hard' 或 'normal'；否则返回 None。"""
        if self.is_stage_detail_page(rgb) or self.is_quiz_dialog(rgb):
            return None
        rois = self.config.rois
        hard_title = _match_score(rgb, rois['overview_title'], self.templates.overview_title_hard)
        norm_title = _match_score(rgb, rois['overview_title'], self.templates.overview_title_normal)
        hard_btn = _match_score(rgb, rois['overview_mode_btn'], self.templates.mode_btn_hard)
        norm_btn = _match_score(rgb, rois['overview_mode_btn'], self.templates.mode_btn_normal)
        hard_score = (hard_title + hard_btn) / 2
        norm_score = (norm_title + norm_btn) / 2
        if max(hard_score, norm_score) < 0.78:
            return None
        tx1, ty1, tx2, ty2 = self.config.color_check['title_box']
        bx1, by1, bx2, by2 = self.config.color_check['mode_btn_box']
        title_patch = rgb[ty1:ty2, tx1:tx2].astype(np.int16)
        title_rb = float(np.mean(title_patch[:, :, 0] - title_patch[:, :, 2]))
        btn_patch = rgb[by1:by2, bx1:bx2].astype(np.int16)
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
        roi = self.config.rois['detail_stage_title']
        scored = sorted(
            ((_match_score(rgb, roi, tmpl), num) for num, tmpl in self.templates.stages.items()),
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
        rois = self.config.rois
        return (
            self._classify_entry(rgb, rois['entry_alpha'], self.templates.entry_alpha_on, self.templates.entry_alpha_off),
            self._classify_entry(rgb, rois['entry_beta'], self.templates.entry_beta_on, self.templates.entry_beta_off),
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
        """将原脚本在旧活动页/港口的 540x960 点击坐标重映射到当前活动坐标。"""
        if page == '港区':
            mapping = self._home_taps
        elif page == '最强之舟选图':
            mapping = self._overview_taps
        elif page == '最强之舟出击准备':
            mapping = self._detail_taps
        else:
            return None
        for old_pt, screen_pt in mapping.items():
            if _is_near_tap(lx, ly, old_pt):
                return to_legacy_canvas(*screen_pt)
        return None
