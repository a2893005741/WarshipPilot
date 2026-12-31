"""《惊雷行动》困难模式（Ex-7 ~ Ex-12，含 α/β 入口）离线识别与 Lua 协程回放测试。"""
from pathlib import Path
from tempfile import mkdtemp
import unittest
from unittest.mock import patch

import cv2
import numpy as np

from module.event.jinglei import (
    DETAIL_CLOSE_BTN,
    DETAIL_PREP_BTN,
    ENTRY_BTNS,
    HARD_STAGE_CENTERS,
    OVERVIEW_BACK_BTN,
    OVERVIEW_MODE_BTN,
    JingLeiAdapter,
)
from module.legacy.vm import LegacyHalt, LegacyVM, identifier
from module.runtime.controller import TaskController
from tests.synthetic import frame_for
from tests.test_exercise import png

ROOT = Path(__file__).resolve().parents[1]
TMPL_DIR = ROOT / 'assets' / 'game' / 'event_jinglei'


def _paste(canvas: np.ndarray, filename: str, x: int, y: int) -> None:
    raw = (TMPL_DIR / filename).read_bytes()
    crop_bgr = cv2.imdecode(np.frombuffer(raw, np.uint8), cv2.IMREAD_COLOR)
    crop = cv2.cvtColor(crop_bgr, cv2.COLOR_BGR2RGB)
    h, w = crop.shape[:2]
    canvas[y:y + h, x:x + w] = crop


def make_overview_frame(mode: str) -> bytes:
    """用静态 UI 模板拼合 1280x720 活动总览测试帧（BGR->PNG）。"""
    img = np.full((720, 1280, 3), 24, dtype=np.uint8)
    if mode == 'hard':
        _paste(img, 'overview_title_hard.png', 560, 20)
        _paste(img, 'mode_btn_hard.png', 20, 650)
    elif mode == 'normal':
        _paste(img, 'overview_title_normal.png', 560, 20)
        _paste(img, 'mode_btn_normal.png', 20, 650)
    else:
        raise ValueError(mode)
    return png(img)


def make_detail_frame(stage: int, alpha: str = 'on', beta: str = 'off') -> bytes:
    """用静态 UI 模板拼合 1280x720 活动单图出击准备页测试帧（BGR->PNG）。"""
    img = np.full((720, 1280, 3), 24, dtype=np.uint8)
    _paste(img, f'stage_ex{stage}.png', 90, 50)
    _paste(img, 'detail_points_header.png', 985, 92)
    _paste(img, 'detail_prep_btn.png', 988, 598)
    _paste(img, 'detail_close_btn.png', 1208, 49)

    alpha_file = {'on': 'entry_alpha_on.png', 'off': 'entry_alpha_off.png', 'locked': 'entry_locked.png'}[alpha]
    beta_file = {'on': 'entry_beta_on.png', 'off': 'entry_beta_off.png', 'locked': 'entry_locked.png'}[beta]
    _paste(img, alpha_file, 1050, 410)
    _paste(img, beta_file, 1050, 479)
    return png(img)


def to_screen_xy(vx: float, vy: float) -> tuple[int, int]:
    return TaskController.screen_point(vx, vy)


class JingLeiEventTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        with patch('module.vision.color.to_screen', TaskController.screen_point):
            cls.home = png(frame_for('港区'))
        cls.overview_hard = make_overview_frame('hard')
        cls.overview_normal = make_overview_frame('normal')

    def _run_sortie_step(self, task='sortie_a', map_idx=6, entry_idx=0, frames=None, limit='10000', general=None):
        """使用真实 LegacyVM.resume() 协程驱动选图与单图流程，记录每次点击的 1280x720 坐标。"""
        legacy = {'自定义': True, '章': 10, '图': map_idx, '入口': entry_idx}
        if task == 'sortie_b':
            legacy = {'自定义B': True, '章B': 10, '图B': map_idx, '入口B': entry_idx}
        elif task == 'sortie':
            legacy = {'自定义C': True, '章C': 10, '图C': map_idx, '入口C': entry_idx}

        gen = {'战斗次数限制': limit}
        if general:
            gen.update(general)

        vm = LegacyVM(ROOT, Path(mkdtemp()), task, {'runs': 1, 'legacy': legacy, 'general_legacy': gen},
                      lambda *a: None, lambda *a: None)
        logs = []
        vm.log = logs.append
        clock = 10000
        orig_sdk = vm.sdk

        def sdk(cmd, *args):
            return clock if int(cmd) == 84 else orig_sdk(cmd, *args)

        vm.globals[b'host_sdk'] = sdk
        # Avoid blocking wait on 10-minute expedition check
        vm.globals[identifier('活动时间戳')] = clock

        idx = 0
        taps = []
        vm.feed(frames[0])
        for step in range(80):
            res = vm.resume() if step == 0 else vm.resume(0)
            if not isinstance(res, tuple):
                res = (res,)
            if res[0] == b'dead':
                return taps, logs, vm
            cmd, *args = res[1:]
            if cmd == 15:
                clock += float(args[0]) + 1
            elif cmd == 13:
                vm.feed(frames[min(idx, len(frames) - 1)])
            elif cmd == 65:
                taps.append(to_screen_xy(args[0], args[1]))
                if idx + 1 < len(frames):
                    idx += 1
                    vm.feed(frames[idx])
                else:
                    return taps, logs, vm
        return taps, logs, vm

    def test_adapter_recognizes_all_synthetic_pages_and_entries(self):
        adapter = JingLeiAdapter(ROOT)
        for mode in ('hard', 'normal'):
            bgr = cv2.imdecode(np.frombuffer(make_overview_frame(mode), np.uint8), cv2.IMREAD_COLOR)
            rgb = cv2.cvtColor(bgr, cv2.COLOR_BGR2RGB)
            self.assertEqual(adapter.detect_overview(rgb), mode)
            self.assertIsNone(adapter.detect_stage_detail(rgb))

        for stage in range(7, 13):
            bgr = cv2.imdecode(np.frombuffer(make_detail_frame(stage, 'off', 'on'), np.uint8), cv2.IMREAD_COLOR)
            rgb = cv2.cvtColor(bgr, cv2.COLOR_BGR2RGB)
            self.assertIsNone(adapter.detect_overview(rgb))
            self.assertEqual(adapter.detect_stage_detail(rgb), stage)
            self.assertEqual(adapter.detect_entry_states(rgb), ('off', 'on'))

    def test_normal_overview_switches_to_hard_then_selects_stage(self):
        # 简单总览 -> 点切换按钮 -> 困难总览 -> 点 Ex-12 -> 到达单图页面后以达战斗上限结束回港
        ex12_beta = make_detail_frame(12, alpha='off', beta='on')
        taps, _, _ = self._run_sortie_step(
            task='sortie_a', map_idx=11, entry_idx=1,
            frames=[self.overview_normal, self.overview_hard, ex12_beta, self.home],
        )
        # 1st tap: mode toggle (90, 680) +- random jitter
        self.assertAlmostEqual(taps[0][0], OVERVIEW_MODE_BTN[0], delta=10)
        self.assertAlmostEqual(taps[0][1], OVERVIEW_MODE_BTN[1], delta=10)
        # 2nd tap: Ex-12 on hard overview (960, 465) +- jitter
        self.assertAlmostEqual(taps[1][0], HARD_STAGE_CENTERS[12][0], delta=10)
        self.assertAlmostEqual(taps[1][1], HARD_STAGE_CENTERS[12][1], delta=10)
        # 3rd tap: 出击准备 on Ex-12 (1108, 621) +- jitter
        self.assertAlmostEqual(taps[2][0], DETAIL_PREP_BTN[0], delta=10)
        self.assertAlmostEqual(taps[2][1], DETAIL_PREP_BTN[1], delta=10)

    def test_all_hard_stages_map_to_real_overview_coordinates(self):
        for stage, expected_xy in HARD_STAGE_CENTERS.items():
            with self.subTest(stage=stage):
                detail = make_detail_frame(stage, alpha='on', beta='locked' if stage <= 8 else 'off')
                taps, _, _ = self._run_sortie_step(
                    task='sortie_b', map_idx=stage - 1, entry_idx=0,
                    frames=[self.overview_hard, detail],
                )
                self.assertGreaterEqual(len(taps), 2)
                self.assertAlmostEqual(taps[0][0], expected_xy[0], delta=10)
                self.assertAlmostEqual(taps[0][1], expected_xy[1], delta=10)
                self.assertAlmostEqual(taps[1][0], DETAIL_PREP_BTN[0], delta=10)
                self.assertAlmostEqual(taps[1][1], DETAIL_PREP_BTN[1], delta=10)

    def test_wrong_stage_detail_closes_modal_and_logs_mismatch(self):
        wrong_ex7 = make_detail_frame(7, alpha='on', beta='locked')
        right_ex11 = make_detail_frame(11, alpha='on', beta='off')
        taps, logs, _ = self._run_sortie_step(
            task='sortie', map_idx=10, entry_idx=0,
            frames=[wrong_ex7, self.overview_hard, right_ex11],
        )
        self.assertTrue(any('疑似进错图了' in msg for msg in logs))
        # 1st tap: close X (1232, 74)
        self.assertAlmostEqual(taps[0][0], DETAIL_CLOSE_BTN[0], delta=10)
        self.assertAlmostEqual(taps[0][1], DETAIL_CLOSE_BTN[1], delta=10)
        # 2nd tap: Ex-11 (960, 220)
        self.assertAlmostEqual(taps[1][0], HARD_STAGE_CENTERS[11][0], delta=10)
        self.assertAlmostEqual(taps[1][1], HARD_STAGE_CENTERS[11][1], delta=10)
        # 3rd tap: 出击准备 (1108, 621)
        self.assertAlmostEqual(taps[2][0], DETAIL_PREP_BTN[0], delta=10)
        self.assertAlmostEqual(taps[2][1], DETAIL_PREP_BTN[1], delta=10)

    def test_entry_switch_from_alpha_to_beta_before_prepare(self):
        ex12_alpha = make_detail_frame(12, alpha='on', beta='off')
        ex12_beta = make_detail_frame(12, alpha='off', beta='on')
        taps, logs, _ = self._run_sortie_step(
            task='sortie_a', map_idx=11, entry_idx=1,
            frames=[ex12_alpha, ex12_beta],
        )
        self.assertTrue(any('切换 Ex-12 以小搏大(困难) 入口为 β入口' in msg for msg in logs))
        self.assertGreaterEqual(len(taps), 2)
        # 1st tap: β入口 (1106, 498)
        self.assertAlmostEqual(taps[0][0], ENTRY_BTNS['beta'][0], delta=10)
        self.assertAlmostEqual(taps[0][1], ENTRY_BTNS['beta'][1], delta=10)
        # 2nd tap: 出击准备 (1108, 621)
        self.assertAlmostEqual(taps[1][0], DETAIL_PREP_BTN[0], delta=10)
        self.assertAlmostEqual(taps[1][1], DETAIL_PREP_BTN[1], delta=10)

    def test_safety_halts_raise_legacy_halt(self):
        ex7 = make_detail_frame(7, alpha='on', beta='locked')
        ex9_locked_beta = make_detail_frame(9, alpha='on', beta='locked')
        cases = [
            ('normal_map_not_supported', 0, 0, self.overview_hard, '仅适配困难模式'),
            ('invalid_entry_gamma', 8, 2, ex9_locked_beta, '仅支持 α 或 β 入口'),
            ('beta_on_single_entry_stage', 6, 1, ex7, '仅有 α 入口'),
            ('locked_beta_entry', 8, 1, ex9_locked_beta, '尚未解锁'),
        ]
        for name, map_idx, entry_idx, frame, expected_msg in cases:
            with self.subTest(case=name):
                with self.assertRaises(LegacyHalt) as ctx:
                    self._run_sortie_step(task='sortie_a', map_idx=map_idx, entry_idx=entry_idx, frames=[frame])
                self.assertIn(expected_msg, str(ctx.exception))

    def test_return_home_exits_detail_then_overview(self):
        # 触发通用战斗次数上限后，原脚本进入 收远征(有用=0) 从单图 -> 总览 -> 港区
        ex10 = make_detail_frame(10, alpha='on', beta='off')
        vm = LegacyVM(
            ROOT, Path(mkdtemp()), 'sortie_a',
            {'runs': 1, 'legacy': {'自定义': True, '章': 10, '图': 9, '入口': 0}, 'general_legacy': {'战斗次数限制': '0'}},
            lambda *a: None, lambda *a: None,
        )
        vm.globals[identifier('战斗次数')] = 1
        vm.globals[identifier('有用')] = 0
        step_collect = vm.lua.eval(b'''function(f)
            local t = coroutine.create(f)
            return function(...)
                local res = table.pack(coroutine.resume(t, ...))
                if not res[1] then error(res[2]) end
                return coroutine.status(t), table.unpack(res, 2, res.n)
            end
        end''')(vm.globals[identifier('收远征')])
        frames = [ex10, self.overview_hard, self.home]
        idx = 0
        taps = []
        vm.feed(frames[0])
        for step in range(40):
            res = step_collect() if step == 0 else step_collect(0)
            if not isinstance(res, tuple):
                res = (res,)
            if res[0] == b'dead':
                break
            cmd, *args = res[1:]
            if cmd == 13:
                vm.feed(frames[min(idx, len(frames) - 1)])
            elif cmd == 65:
                taps.append(to_screen_xy(args[0], args[1]))
                if idx + 1 < len(frames):
                    idx += 1
                vm.feed(frames[idx])
        self.assertGreaterEqual(len(taps), 2)
        self.assertAlmostEqual(taps[0][0], DETAIL_CLOSE_BTN[0], delta=10)
        self.assertAlmostEqual(taps[0][1], DETAIL_CLOSE_BTN[1], delta=10)
        self.assertAlmostEqual(taps[1][0], OVERVIEW_BACK_BTN[0], delta=10)
        self.assertAlmostEqual(taps[1][1], OVERVIEW_BACK_BTN[1], delta=10)

    def test_normal_chapter_does_not_enable_event_adapter(self):
        vm = LegacyVM(ROOT, Path(mkdtemp()), 'sortie_a', {'runs': 1, 'legacy': {'章': 5, '图': 0}},
                      lambda *a: None, lambda *a: None)
        self.assertIsNone(vm.event_adapter)


if __name__ == '__main__':
    unittest.main()
