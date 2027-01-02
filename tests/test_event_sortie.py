"""通用活动困难模式（Ex-7 ~ Ex-12，含 α/β 入口）离线识别、Lua 协程回放与更新工具测试。"""
import json
from pathlib import Path
import shutil
from tempfile import TemporaryDirectory, mkdtemp
import unittest
from unittest.mock import patch

import cv2
import numpy as np
import yaml

from dev_tools.update_event import build_event_assets, sync_project
from module.event import EventAdapter, EventConfig, load_event_config
from module.legacy.vm import LegacyHalt, LegacyVM, identifier
from module.runtime.controller import TaskController
from tests.synthetic import frame_for
from tests.test_exercise import png

ROOT = Path(__file__).resolve().parents[1]
TMPL_DIR = ROOT / 'assets' / 'game' / 'event'


def _paste(canvas: np.ndarray, filename: str, x: int, y: int) -> None:
    raw = (TMPL_DIR / filename).read_bytes()
    crop_bgr = cv2.imdecode(np.frombuffer(raw, np.uint8), cv2.IMREAD_COLOR)
    crop = cv2.cvtColor(crop_bgr, cv2.COLOR_BGR2RGB)
    h, w = crop.shape[:2]
    canvas[y:y + h, x:x + w] = crop


def make_overview_frame(mode: str, cfg: EventConfig | None = None) -> bytes:
    """用当前活动静态 UI 模板拼合 1280x720 活动总览测试帧。"""
    c = cfg or load_event_config(ROOT)
    img = np.full((720, 1280, 3), 24, dtype=np.uint8)
    tx, ty = c.crops['overview_title'][:2]
    mx, my = c.crops['mode_btn'][:2]
    if mode == 'hard':
        _paste(img, 'overview_title_hard.png', tx, ty)
        _paste(img, 'mode_btn_hard.png', mx, my)
    elif mode == 'normal':
        _paste(img, 'overview_title_normal.png', tx, ty)
        _paste(img, 'mode_btn_normal.png', mx, my)
    else:
        raise ValueError(mode)
    return png(img)


def make_detail_frame(stage: int, alpha: str = 'on', beta: str = 'off', cfg: EventConfig | None = None) -> bytes:
    """用当前活动静态 UI 模板拼合 1280x720 单图出击准备页测试帧。"""
    c = cfg or load_event_config(ROOT)
    img = np.full((720, 1280, 3), 24, dtype=np.uint8)
    _paste(img, f'stage_ex{stage}.png', *c.crops['detail_stage_title'][:2])
    _paste(img, 'detail_points_header.png', *c.crops['detail_points_header'][:2])
    _paste(img, 'detail_prep_btn.png', *c.crops['detail_prep_btn'][:2])
    _paste(img, 'detail_close_btn.png', *c.crops['detail_close_btn'][:2])

    alpha_file = {'on': 'entry_alpha_on.png', 'off': 'entry_alpha_off.png', 'locked': 'entry_locked.png'}[alpha]
    beta_file = {'on': 'entry_beta_on.png', 'off': 'entry_beta_off.png', 'locked': 'entry_locked.png'}[beta]
    _paste(img, alpha_file, *c.crops['entry_alpha'][:2])
    _paste(img, beta_file, *c.crops['entry_beta'][:2])
    return png(img)


def make_quiz_dialog_frame(cfg: EventConfig | None = None) -> bytes:
    """在活动选图总览页上叠加跨天「确认答题」弹窗，生成 1280x720 测试帧。"""
    raw = make_overview_frame('hard', cfg)
    bgr = cv2.imdecode(np.frombuffer(raw, np.uint8), cv2.IMREAD_COLOR)
    img = cv2.cvtColor(bgr, cv2.COLOR_BGR2RGB)

    title_raw = (ROOT / 'assets' / 'game' / 'event-quiz-title.png').read_bytes()
    title_rgb = cv2.cvtColor(cv2.imdecode(np.frombuffer(title_raw, np.uint8), cv2.IMREAD_COLOR), cv2.COLOR_BGR2RGB)
    th, tw = title_rgb.shape[:2]
    img[176:176 + th, 382:382 + tw] = title_rgb

    body_raw = (ROOT / 'assets' / 'game' / 'event-quiz-body.png').read_bytes()
    body_rgb = cv2.cvtColor(cv2.imdecode(np.frombuffer(body_raw, np.uint8), cv2.IMREAD_COLOR), cv2.COLOR_BGR2RGB)
    bh, bw = body_rgb.shape[:2]
    img[276:276 + bh, 535:535 + bw] = body_rgb

    img[390:429, 418:556] = (29, 125, 215)
    img[387:429, 726:862] = (156, 37, 37)
    return png(img)


def to_screen_xy(vx: float, vy: float) -> tuple[int, int]:
    return TaskController.screen_point(vx, vy)


class EventSortieTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.cfg = load_event_config(ROOT)
        with patch('module.vision.color.to_screen', TaskController.screen_point):
            cls.home = png(frame_for('港区'))
        cls.overview_hard = make_overview_frame('hard', cls.cfg)
        cls.overview_normal = make_overview_frame('normal', cls.cfg)

    def _run_sortie_step(self, task='sortie_a', map_idx=6, entry_idx=0, frames=None, limit='10000', general=None):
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
        vm.globals[b'host_sdk'] = lambda cmd, *a: clock if int(cmd) == 84 else orig_sdk(cmd, *a)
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
        adapter = EventAdapter(ROOT)
        for mode in ('hard', 'normal'):
            bgr = cv2.imdecode(np.frombuffer(make_overview_frame(mode, self.cfg), np.uint8), cv2.IMREAD_COLOR)
            rgb = cv2.cvtColor(bgr, cv2.COLOR_BGR2RGB)
            self.assertEqual(adapter.detect_overview(rgb), mode)
            self.assertIsNone(adapter.detect_stage_detail(rgb))

        for stage in range(7, 13):
            bgr = cv2.imdecode(np.frombuffer(make_detail_frame(stage, 'off', 'on', self.cfg), np.uint8), cv2.IMREAD_COLOR)
            rgb = cv2.cvtColor(bgr, cv2.COLOR_BGR2RGB)
            self.assertIsNone(adapter.detect_overview(rgb))
            self.assertEqual(adapter.detect_stage_detail(rgb), stage)
            self.assertEqual(adapter.detect_entry_states(rgb), ('off', 'on'))

    def test_normal_overview_switches_to_hard_then_selects_stage(self):
        ex12_beta = make_detail_frame(12, alpha='off', beta='on', cfg=self.cfg)
        taps, _, _ = self._run_sortie_step(
            task='sortie_a', map_idx=11, entry_idx=1,
            frames=[self.overview_normal, self.overview_hard, ex12_beta, self.home],
        )
        self.assertAlmostEqual(taps[0][0], self.cfg.overview_mode_btn[0], delta=10)
        self.assertAlmostEqual(taps[0][1], self.cfg.overview_mode_btn[1], delta=10)
        self.assertAlmostEqual(taps[1][0], self.cfg.hard_stage_centers[12][0], delta=10)
        self.assertAlmostEqual(taps[1][1], self.cfg.hard_stage_centers[12][1], delta=10)
        self.assertAlmostEqual(taps[2][0], self.cfg.detail_prep_btn[0], delta=10)
        self.assertAlmostEqual(taps[2][1], self.cfg.detail_prep_btn[1], delta=10)

    def test_all_hard_stages_map_to_configured_overview_coordinates(self):
        for stage, expected_xy in self.cfg.hard_stage_centers.items():
            with self.subTest(stage=stage):
                detail = make_detail_frame(
                    stage, alpha='on',
                    beta='off' if stage in self.cfg.dual_entry_stages else 'locked',
                    cfg=self.cfg,
                )
                taps, _, _ = self._run_sortie_step(
                    task='sortie_b', map_idx=stage - 1, entry_idx=0,
                    frames=[self.overview_hard, detail],
                )
                self.assertGreaterEqual(len(taps), 2)
                self.assertAlmostEqual(taps[0][0], expected_xy[0], delta=10)
                self.assertAlmostEqual(taps[0][1], expected_xy[1], delta=10)
                self.assertAlmostEqual(taps[1][0], self.cfg.detail_prep_btn[0], delta=10)
                self.assertAlmostEqual(taps[1][1], self.cfg.detail_prep_btn[1], delta=10)

    def test_wrong_stage_detail_closes_modal_and_logs_mismatch(self):
        wrong_ex7 = make_detail_frame(7, alpha='on', beta='locked', cfg=self.cfg)
        right_ex11 = make_detail_frame(11, alpha='on', beta='off', cfg=self.cfg)
        taps, logs, _ = self._run_sortie_step(
            task='sortie', map_idx=10, entry_idx=0,
            frames=[wrong_ex7, self.overview_hard, right_ex11],
        )
        self.assertTrue(any('疑似进错图了' in msg for msg in logs))
        self.assertAlmostEqual(taps[0][0], self.cfg.detail_close_btn[0], delta=10)
        self.assertAlmostEqual(taps[0][1], self.cfg.detail_close_btn[1], delta=10)
        self.assertAlmostEqual(taps[1][0], self.cfg.hard_stage_centers[11][0], delta=10)
        self.assertAlmostEqual(taps[1][1], self.cfg.hard_stage_centers[11][1], delta=10)
        self.assertAlmostEqual(taps[2][0], self.cfg.detail_prep_btn[0], delta=10)
        self.assertAlmostEqual(taps[2][1], self.cfg.detail_prep_btn[1], delta=10)

    def test_entry_switch_from_alpha_to_beta_before_prepare(self):
        dual_stage = max(self.cfg.dual_entry_stages)
        ex_alpha = make_detail_frame(dual_stage, alpha='on', beta='off', cfg=self.cfg)
        ex_beta = make_detail_frame(dual_stage, alpha='off', beta='on', cfg=self.cfg)
        taps, logs, _ = self._run_sortie_step(
            task='sortie_a', map_idx=dual_stage - 1, entry_idx=1,
            frames=[ex_alpha, ex_beta],
        )
        expected_stage_name = self.cfg.stage_names[dual_stage]
        self.assertTrue(any(f'切换 {expected_stage_name} 入口为 β入口' in msg for msg in logs))
        self.assertGreaterEqual(len(taps), 2)
        self.assertAlmostEqual(taps[0][0], self.cfg.entry_btns['beta'][0], delta=10)
        self.assertAlmostEqual(taps[0][1], self.cfg.entry_btns['beta'][1], delta=10)
        self.assertAlmostEqual(taps[1][0], self.cfg.detail_prep_btn[0], delta=10)
        self.assertAlmostEqual(taps[1][1], self.cfg.detail_prep_btn[1], delta=10)

    def test_safety_halts_raise_legacy_halt(self):
        single_stage = min(s for s in range(7, 13) if s not in self.cfg.dual_entry_stages)
        dual_stage = min(self.cfg.dual_entry_stages)
        ex_single = make_detail_frame(single_stage, alpha='on', beta='locked', cfg=self.cfg)
        ex_locked_beta = make_detail_frame(dual_stage, alpha='on', beta='locked', cfg=self.cfg)
        cases = [
            ('normal_map_not_supported', 0, 0, self.overview_hard, '仅适配困难模式'),
            ('invalid_entry_gamma', dual_stage - 1, 2, ex_locked_beta, '仅支持 α 或 β 入口'),
            ('beta_on_single_entry_stage', single_stage - 1, 1, ex_single, '仅有 α 入口'),
            ('locked_beta_entry', dual_stage - 1, 1, ex_locked_beta, '尚未解锁'),
        ]
        for name, map_idx, entry_idx, frame, expected_msg in cases:
            with self.subTest(case=name):
                with self.assertRaises(LegacyHalt) as ctx:
                    self._run_sortie_step(task='sortie_a', map_idx=map_idx, entry_idx=entry_idx, frames=[frame])
                self.assertIn(expected_msg, str(ctx.exception))

    def test_return_home_exits_detail_then_overview(self):
        ex10 = make_detail_frame(10, alpha='on', beta='off', cfg=self.cfg)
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
        self.assertAlmostEqual(taps[0][0], self.cfg.detail_close_btn[0], delta=10)
        self.assertAlmostEqual(taps[0][1], self.cfg.detail_close_btn[1], delta=10)
        self.assertAlmostEqual(taps[1][0], self.cfg.overview_back_btn[0], delta=10)
        self.assertAlmostEqual(taps[1][1], self.cfg.overview_back_btn[1], delta=10)

    def test_normal_chapter_does_not_enable_event_adapter(self):
        vm = LegacyVM(ROOT, Path(mkdtemp()), 'sortie_a', {'runs': 1, 'legacy': {'章': 5, '图': 0}},
                      lambda *a: None, lambda *a: None)
        self.assertIsNone(vm.event_adapter)

    def test_quiz_dialog_is_dismissed_before_selecting_stage(self):
        from module.event.adapter import QUIZ_CANCEL_BTN
        quiz = make_quiz_dialog_frame(self.cfg)
        quiz_rgb = cv2.cvtColor(cv2.imdecode(np.frombuffer(quiz, np.uint8), cv2.IMREAD_COLOR), cv2.COLOR_BGR2RGB)
        adapter = EventAdapter(ROOT)
        self.assertTrue(adapter.is_quiz_dialog(quiz_rgb))
        self.assertIsNone(adapter.detect_overview(quiz_rgb))

        ex11 = make_detail_frame(11, alpha='on', beta='off', cfg=self.cfg)
        taps, logs, _ = self._run_sortie_step(
            task='sortie_a', map_idx=10, entry_idx=0,
            frames=[quiz, self.overview_hard, ex11],
        )
        self.assertTrue(any('确认答题' in msg for msg in logs))
        self.assertAlmostEqual(taps[0][0], QUIZ_CANCEL_BTN[0], delta=10)
        self.assertAlmostEqual(taps[0][1], QUIZ_CANCEL_BTN[1], delta=10)
        self.assertAlmostEqual(taps[1][0], self.cfg.hard_stage_centers[11][0], delta=10)
        self.assertAlmostEqual(taps[1][1], self.cfg.hard_stage_centers[11][1], delta=10)
        self.assertAlmostEqual(taps[2][0], self.cfg.detail_prep_btn[0], delta=10)
        self.assertAlmostEqual(taps[2][1], self.cfg.detail_prep_btn[1], delta=10)

    def test_non_event_task_exits_event_pages_to_home(self):
        from module.event.adapter import QUIZ_CANCEL_BTN
        quiz = make_quiz_dialog_frame(self.cfg)
        ex11 = make_detail_frame(11, alpha='on', beta='off', cfg=self.cfg)
        vm = LegacyVM(ROOT, Path(mkdtemp()), 'reward', {'runs': 1, 'legacy': {}},
                      lambda *a: None, lambda *a: None)
        self.assertIsNone(vm.event_adapter)
        frames = [quiz, ex11, self.overview_hard, self.home]
        idx = 0
        taps = []
        vm.feed(frames[0])
        for step in range(40):
            res = vm.resume() if step == 0 else vm.resume(0)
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
        self.assertGreaterEqual(len(taps), 3)
        self.assertAlmostEqual(taps[0][0], QUIZ_CANCEL_BTN[0], delta=10)
        self.assertAlmostEqual(taps[0][1], QUIZ_CANCEL_BTN[1], delta=10)
        self.assertAlmostEqual(taps[1][0], self.cfg.detail_close_btn[0], delta=10)
        self.assertAlmostEqual(taps[1][1], self.cfg.detail_close_btn[1], delta=10)
        self.assertAlmostEqual(taps[2][0], self.cfg.overview_back_btn[0], delta=10)
        self.assertAlmostEqual(taps[2][1], self.cfg.overview_back_btn[1], delta=10)

    def test_update_event_build_and_sync_in_temp_workspace(self):
        with TemporaryDirectory() as tmp:
            tmp_root = Path(tmp)
            cap_dir = tmp_root / 'cap'
            cap_dir.mkdir()
            (cap_dir / '01_home.png').write_bytes(self.home)
            (cap_dir / '03_overview_normal.png').write_bytes(self.overview_normal)
            (cap_dir / '04_overview_hard.png').write_bytes(self.overview_hard)
            for s in range(7, 13):
                alpha_s = 'on'
                beta_s = 'locked' if s not in self.cfg.dual_entry_stages else ('on' if s == 10 else 'off')
                if s == 10:
                    alpha_s = 'off'
                (cap_dir / f'{s - 2:02d}_ex{s}.png').write_bytes(
                    make_detail_frame(s, alpha=alpha_s, beta=beta_s, cfg=self.cfg)
                )

            # 复制配置与 README 骨架到临时目录验证 build_event_assets + sync_project
            arg_dst = tmp_root / 'module' / 'config' / 'argument'
            arg_dst.mkdir(parents=True)
            for fname in ('task.yaml', 'argument.yaml', 'default.yaml', 'override.yaml', 'gui.yaml'):
                shutil.copy2(ROOT / 'module' / 'config' / 'argument' / fname, arg_dst / fname)
            shutil.copy2(ROOT / 'README.md', tmp_root / 'README.md')

            meta = {
                'name': '测试新活动',
                'slug': 'test_ev',
                'home_banner_center': list(self.cfg.home_banner_center),
                'hard_stage_centers': {str(k): list(v) for k, v in self.cfg.hard_stage_centers.items()},
                'stage_names': {str(k): f'Ex-{k} 测试关{k}(困难)' for k in range(7, 13)},
                'dual_entry_stages': [9, 10, 11, 12],
            }
            new_cfg = build_event_assets(cap_dir, meta, tmp_root)
            self.assertEqual(new_cfg.name, '测试新活动')
            self.assertTrue((tmp_root / 'assets' / 'game' / 'event' / 'config.json').is_file())

            sync_project(tmp_root, new_cfg)
            arg_yaml = yaml.safe_load((arg_dst / 'argument.yaml').read_text(encoding='utf-8'))
            self.assertEqual(arg_yaml['sortie_a']['Map']['章']['option'][10]['label'], '测试新活动')
            self.assertEqual(arg_yaml['sortie']['Map']['章C']['option'][10]['label'], '测试新活动')
            args_json = json.loads((arg_dst / 'args.json').read_text(encoding='utf-8'))
            self.assertIn('测试新活动', args_json['sortie_a']['Map']['章']['help'])
            self.assertIn('将「章」设为「测试新活动」', (tmp_root / 'README.md').read_text(encoding='utf-8'))


if __name__ == '__main__':
    unittest.main()
