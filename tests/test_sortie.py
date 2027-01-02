"""Offline replay and unit tests for sortie plans A, B and C (出征战斗)."""
from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
from tempfile import TemporaryDirectory, mkdtemp
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import cv2
import numpy as np

from module.api.alas.config_adapter import alas_schema
from module.config.config import Config
from module.config.schema import save_field, schema
from module.config.task_settings import EXECUTABLE, TaskDraft, read_tasks, save_task
from module.legacy.vm import LegacyHalt, LegacyVM, SORTIE_PLANS, identifier
from module.runtime.controller import NAMES, SUPPORTED, TaskController, legacy_next_run, next_daily
from tests.synthetic import frame_for, paint_points
from tests.test_exercise import png
from tests.test_legacy_tasks import vm
from tests.test_scheduler import Runtime

ROOT = Path(__file__).resolve().parents[1]


class SortieReplay:
    def __init__(self, task='sortie', runs=1, legacy=None, general=None, data=None):
        self.machine = LegacyVM(
            ROOT, data or Path(mkdtemp()), task,
            {'runs': runs, 'legacy': legacy or {}, 'general_legacy': general or {}},
            lambda *a: None, lambda *a: None,
        )
        self.logs = []
        self.machine.log = self.logs.append
        self.clock = 10000
        self.machine.globals[b'host_sdk'] = self.sdk
        self.inputs = []

    def sdk(self, command, *args):
        return self.clock if int(command) == 84 else self.machine.sdk(command, *args)

    def run(self, raw, transition=None, max_steps=600):
        self.machine.feed(raw)
        for index in range(max_steps):
            result = self.machine.resume() if index == 0 else self.machine.resume(0)
            if not isinstance(result, tuple):
                result = (result,)
            if result[0] == b'dead':
                return
            command, *args = result[1:]
            if command == 15:
                self.clock += float(args[0]) + 1
            elif command == 13:
                self.machine.feed(raw)
            elif command in (65, 219):
                self.inputs.append((command, args))
                if transition is not None:
                    raw = transition(command, args) or raw
                self.machine.feed(raw)
        raise AssertionError('original sortie did not finish within step budget')


class SortieConfigAndVMTest(unittest.TestCase):
    def test_plans_a_b_c_are_executable_and_isolated(self):
        for task, expected_code, expected_switch, heavy_keys in (
            ('sortie_a', '', '前方案A', ('大破出征', '大破进击')),
            ('sortie_b', 'B', '前方案B', ('大破出征B', '大破进击B')),
            ('sortie', 'C', '前方案C', ('大破出征C', '大破进击C')),
        ):
            with self.subTest(task=task):
                self.assertIn(task, SUPPORTED)
                self.assertIn(task, EXECUTABLE)
                self.assertTrue(schema()['tasks'][task]['executable'])
                args = alas_schema()['args'][task]
                self.assertNotIn('display', args['Scheduler']['Enable'])
                self.assertEqual(args['Scheduler']['Runs']['display'], 'hide')
                end_key = {'sortie_a': '终点位置', 'sortie_b': '终点位置B', 'sortie': '终点位置C'}[task]
                self.assertEqual(schema()['args'][task]['Map'][end_key]['name'], '进图战斗次数回港')
                for key in heavy_keys:
                    self.assertEqual(args['Sortie'][key]['display'], 'disabled')

                legacy_override = {key: True for key in heavy_keys} | {
                    '前方案A': False, '前方案B': False, '前方案C': False,
                    '后方案A': True, '后方案B': True, '后方案C': True,
                    '前远征': True, '后远征': False,
                    '定时重启': True, '顶号开关': True, '休息模式': True,
                    '拆船方式': 1,
                }
                machine = SortieReplay(
                    task=task, runs=4, legacy=legacy_override,
                    general={'保持加速': True, '拆船方式': 2, '快修用量限制': '50', '战斗次数限制': '88'},
                ).machine
                self.assertEqual(machine.globals[identifier('现在方案')], expected_code.encode())
                self.assertTrue(machine.config[expected_switch])
                self.assertTrue(machine.config['后远征'])
                for other_task, info in SORTIE_PLANS.items():
                    if other_task != task:
                        self.assertFalse(machine.config[info['switch']])
                for disabled in ('后方案A', '后方案B', '后方案C', '胖次方案A', '胖次方案B', '胖次方案C',
                                 '前远征', '网络日志', '允许网络日志', '保持加速', '定时重启', '顶号开关', '休息模式',
                                 '战役开关', '演习开关', '决战开关', *heavy_keys):
                    self.assertFalse(machine.config[disabled])
                self.assertEqual(machine.config['战斗次数限制'], '88')
                self.assertEqual(machine.config['快修用量限制'], '50')
                self.assertEqual(machine.config['拆船方式'], 1)  # task setting overrides general

    def test_sortie_preserves_decisive_record_and_reads_saved_plan_values(self):
        with TemporaryDirectory() as folder:
            root = Path(folder)
            save_field(root, 'sortie.Fleet.出征舰队C', 0)
            save_field(root, 'sortie.Map.章C', 2)
            save_field(root, 'sortie.Map.图C', 4)
            tasks = read_tasks(root)
            self.assertEqual(tasks['sortie']['legacy']['出征舰队C'], 0)
            self.assertEqual(tasks['sortie']['legacy']['章C'], 2)
            self.assertEqual(tasks['sortie']['legacy']['图C'], 4)

            record = root / 'log' / 'legacy-files' / '记录文件.txt'
            record.parent.mkdir(parents=True)
            today = datetime.now().strftime('%m%d')
            record.write_text(json.dumps({'养成记录': 3, '日期': today, '决战BOSS次数': 5}), encoding='utf-8')
            machine = SortieReplay(task='sortie_a', data=root).machine
            table = machine.globals[identifier('TABLE')]
            self.assertEqual(table['决战BOSS次数'.encode()], 5)
            self.assertEqual(table['养成记录'.encode()], 3)

    def test_sdk_160_and_red_heart_check(self):
        machine = vm('sortie_a')
        image = np.full((720, 1280, 3), 100, np.uint8)
        # Pixel at 540x960 canvas (100, 200) -> frame y = round((539-100)*719/539), x = round(200*1279/959)
        fy = round((539 - 100) * 719 / 539)
        fx = round(200 * 1279 / 959)
        image[fy, fx] = [20, 30, 240]  # BGR -> R=240 > 210
        machine.feed(cv2.imencode('.png', image)[1].tobytes())
        self.assertEqual(machine.sdk(160, b'141EF0'), (240, 30, 20))
        red_heart = machine.globals[identifier('抓红心')]
        self.assertEqual(red_heart(100, 200), 1)
        self.assertEqual(red_heart(50, 50), 0)

    def test_compare_out_of_bounds_and_ddg_detection_safe(self):
        machine = vm('sortie_b')
        machine.feed(png(frame_for('港区')))
        self.assertFalse(machine.compare(-5, 100, 'FFFFFF', 0.9))
        self.assertFalse(machine.compare(100, 2000, 'FFFFFF', 0.9))
        detect = machine.globals[identifier('判断导驱防驱')]
        self.assertEqual(detect(), '都不是'.encode())
        self.assertEqual((machine.canvas, machine.physical, machine.sdk(44, 0)), ((540, 960), False, 540))

    def test_snapshot_saves_under_task_directory(self):
        with TemporaryDirectory() as folder:
            root = Path(folder)
            for task in ('sortie_a', 'sortie_b', 'sortie'):
                machine = SortieReplay(task=task, data=root).machine
                machine.feed(png(frame_for('港区')))
                self.assertEqual(machine.sdk(186, b'/sdcard/Pictures/drop.png'), 1)
                self.assertTrue((root / 'screenshots' / task / 'drop.png').is_file())


class SortieReplayTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        with patch('module.vision.color.to_screen', TaskController.screen_point):
            cls.home = png(frame_for('港区'))

    def test_plans_exit_cleanly_at_home_when_battle_limit_reached(self):
        for task, expected_plan in (('sortie_a', 'legacy-A'), ('sortie_b', 'legacy-B'), ('sortie', 'legacy-C')):
            with self.subTest(task=task):
                replay = SortieReplay(task=task, runs=1, general={'战斗次数限制': '0'})
                replay.machine.globals[identifier(SORTIE_PLANS[task]['battles'])] = 1
                replay.run(self.home)
                self.assertEqual(replay.inputs, [])
                with TemporaryDirectory() as folder:
                    root = Path(folder)
                    controller = TaskController(Runtime(root))
                    controller.vm = replay.machine
                    controller.failures[task] = 2
                    settings = read_tasks(root)[task]
                    controller.result.update(task=task, page='港区', settings=settings)
                    controller.complete()
                    self.assertEqual(controller.result['status'], 'completed')
                    self.assertEqual(controller.result['battles'], 1)
                    self.assertNotIn(task, controller.failures)
                    self.assertEqual(controller.state()['plan'], expected_plan)
                    due = datetime.fromisoformat(controller.due[task])
                    self.assertGreater(due, datetime.now(timezone.utc))

    def test_battle_limit_and_repair_limit_are_distinguished(self):
        now_utc = datetime(2026, 11, 27, 10, 0, tzinfo=timezone.utc)
        for general, counts, expected_end, expected_keyword in (
            ({'战斗次数限制': '2', '快修用量限制': '99'}, (3, 0), 'battle_limit', '通用战斗次数限制'),
            ({'战斗次数限制': '10000', '快修用量限制': '1'}, (1, 2), 'repair_limit', '快修用量已达上限'),
        ):
            with self.subTest(expected_end=expected_end):
                with TemporaryDirectory() as folder:
                    root = Path(folder)
                    controller = TaskController(Runtime(root))
                    machine = SortieReplay(task='sortie_b', runs=1, general=general).machine
                    machine.globals[identifier('战斗次数B')] = counts[0]
                    machine.globals[identifier('快修次数B')] = counts[1]
                    machine.globals[identifier('挂远征原因')] = '，因为战斗次数或者快修次数超出了限制'.encode()
                    controller.vm = machine
                    settings = read_tasks(root)['sortie_b']
                    controller.result.update(task='sortie_b', page='港区', settings=settings)
                    controller.complete()
                    self.assertEqual(controller.result['status'], 'completed')
                    due, reason = legacy_next_run('sortie_b', now_utc, settings, {'出征结束': expected_end}, 0)
                    self.assertEqual(due, now_utc + timedelta(minutes=settings['interval_minutes']))
                    self.assertIn(expected_keyword, reason)

    def test_dock_full_exits_wrapper_without_infinite_loop_and_retries_on_interval(self):
        replay = SortieReplay(task='sortie', runs=5)
        called_collect = []

        def mark_dock_full():
            replay.machine.globals[identifier('是否仓满转远征')] = 1
            replay.machine.sdk(10, '仓库满了,停止出征,转远征'.encode())

        replay.machine.globals[b'test_mark_dock_full'] = mark_dock_full
        replay.machine.globals[b'test_mark_collect'] = lambda: called_collect.append(1)
        original_collect = replay.machine.globals[identifier('收远征')]
        fake_sortie = replay.machine.lua.eval(b'function() test_mark_dock_full() end')
        wrapped_collect = replay.machine.lua.eval(b'''function(collect)
            return function()
                test_mark_collect()
                return collect()
            end
        end''')(original_collect)

        # Rebuild wrapper with pure Lua functions so coroutine.yield works normally.
        entry = replay.machine.lua.eval(b'''function(collect, sortie)
            return function()
                while true do
                    sortie()
                    local done = ''' + identifier('现在方案') + b''' == 'WAIT_PLAN'
                        or ''' + identifier('是否仓满转远征') + b''' == 1
                    collect()
                    if done then return end
                end
            end
        end'''.replace(b'WAIT_PLAN', '挂远征'.encode()))(wrapped_collect, fake_sortie)
        replay.machine.resume = replay.machine.lua.eval(b'''function(f)
            local t = coroutine.create(f)
            return function(...)
                local result = table.pack(coroutine.resume(t, ...))
                if not result[1] then error(result[2]) end
                return coroutine.status(t), table.unpack(result, 2, result.n)
            end
        end''')(entry)

        replay.run(self.home)
        self.assertEqual(len(called_collect), 1)
        self.assertEqual(replay.machine.sortie_end, 'dock_full')

        with TemporaryDirectory() as folder:
            root = Path(folder)
            controller = TaskController(Runtime(root))
            controller.vm = replay.machine
            settings = read_tasks(root)['sortie']
            settings['interval_minutes'] = 20
            controller.result.update(task='sortie', page='港区', settings=settings)
            before = datetime.now(timezone.utc)
            controller.complete()
            due = datetime.fromisoformat(controller.due['sortie'])
            self.assertLess(abs((due - before).total_seconds() - 20 * 60), 5)

    def test_ship_limit_500_and_new_ship_schedule_next_daily(self):
        now_utc = datetime(2026, 11, 27, 10, 0, tzinfo=timezone.utc)
        settings = {'interval_minutes': 30, 'start_time': '00:15', 'runs': 5}
        for end, keyword in (('ship_limit_500', '500'), ('new_ship', '新船')):
            due, reason = legacy_next_run('sortie_a', now_utc, settings, {'出征结束': end}, 0)
            self.assertEqual(due, next_daily(now_utc, '00:15'))
            self.assertIn(keyword, reason)

        with TemporaryDirectory() as folder:
            root = Path(folder)
            controller = TaskController(Runtime(root))
            machine = SortieReplay(task='sortie_a', runs=5, data=root).machine
            machine.globals[identifier('现在方案')] = '挂远征'.encode()
            machine.globals[identifier('挂远征原因')] = ',今天500条捞完了,转远征,凌晨0点恢复'.encode()
            controller.vm = machine
            settings = read_tasks(root)['sortie_a']
            settings['start_time'] = '00:15'
            controller.result.update(task='sortie_a', page='港区', settings=settings)
            controller.complete()
            due = datetime.fromisoformat(controller.due['sortie_a'])
            self.assertEqual(due.astimezone().strftime('%H:%M'), '00:15')

    def test_halt_conditions_stop_scheduler(self):
        for msg in ('新船上锁停止', '索敌失败,等待人工处理'):
            machine = vm('sortie_b')
            with self.assertRaises(LegacyHalt):
                machine.sdk(10, msg.encode())

        with TemporaryDirectory() as folder:
            root = Path(folder)
            runtime = Runtime(root)
            published = []
            runtime.launcher = SimpleNamespace(publish=published.append)
            controller = TaskController(runtime)
            controller.scheduler = True
            machine = SortieReplay(task='sortie_a', runs=10, data=root).machine
            machine.globals[identifier('挂远征原因')] = '，因为快修次数大于10且快修次数大于战斗次数的三分之一'.encode()
            controller.vm = machine
            controller.result.update(task='sortie_a', page='港区', settings=read_tasks(root)['sortie_a'])
            with self.assertRaises(LegacyHalt):
                controller.complete()

            # Simulate tick handling LegacyHalt for sortie_a
            controller.scheduler = True
            controller.vm = machine
            controller.step = lambda raw: (_ for _ in ()).throw(LegacyHalt('快修防呆停机'))
            controller.tick(None)
            self.assertFalse(controller.scheduler)
            self.assertEqual(controller.result['status'], 'stopped')
            self.assertEqual(published[-1]['title'], f'{NAMES["sortie_a"]}已停止')

    def test_incomplete_return_without_reason_raises_and_slow_repair_keeps_progress(self):
        ticks = []
        with TemporaryDirectory() as folder:
            machine = LegacyVM(
                ROOT, Path(folder), 'sortie', {'runs': 5, 'legacy': {}},
                lambda *a: None, lambda *a: None, progress=lambda: ticks.append(1),
            )
            machine.sdk(10, '有船在慢修,或者标记第一页找不到能换的船了\n100秒后等待船修完继续'.encode())
            machine.sdk(10, '晚上11点58到12点3分之间,脚本等待跨天'.encode())
            self.assertEqual(len(ticks), 2)

            controller = TaskController(Runtime(Path(folder)))
            controller.vm = machine
            controller.result.update(task='sortie', page='港区', settings=read_tasks(Path(folder))['sortie'])
            with self.assertRaisesRegex(RuntimeError, '未命中已知结束条件'):
                controller.complete()

    def test_controller_merges_general_and_schedules_sortie_plans_by_priority(self):
        with TemporaryDirectory() as folder:
            root = Path(folder)
            save_field(root, 'general.Repair.快修用量限制', '77')
            save_field(root, 'sortie_a.Scheduler.Enable', True)
            save_field(root, 'sortie_a.Scheduler.Priority', 3)
            save_field(root, 'sortie_b.Scheduler.Enable', True)
            save_field(root, 'sortie_b.Scheduler.Priority', 1)

            runtime = Runtime(root)
            runtime.resources = ROOT
            runtime.adb = SimpleNamespace(ensure_input_ready=lambda serial: None)
            controller = TaskController(runtime)
            controller.scheduler = True
            controller.schedule()
            self.assertEqual(controller.result['task'], 'sortie_b')
            self.assertEqual(controller.vm.config['快修用量限制'], '77')
            self.assertEqual(controller.state()['plan'], 'legacy-B')

    def test_pants_plan_options_moved_to_sortie_map_and_migrated_from_control(self):
        ui = alas_schema()
        for task, key in (('sortie_a', '胖次方案A'), ('sortie_b', '胖次方案B'), ('sortie', '胖次方案C')):
            self.assertIn(key, ui['args'][task]['Map'])
            self.assertNotIn(key, ui['args']['control']['Control'])
            text_info = ui['translations'].get('TaskArgs', {}).get(task, {}).get('Map', {}).get(key) \
                or ui['translations']['Map'][key]
            self.assertEqual(text_info['name'], '捞满胖次转远征')

        with TemporaryDirectory() as folder:
            root = Path(folder)
            Config(root).save_section('Tasks', {'control': {'Control': {'胖次方案B': True}}})
            self.assertTrue(read_tasks(root)['sortie_b']['legacy']['胖次方案B'])

        machine = SortieReplay(task='sortie_b', legacy={'胖次方案B': True}).machine
        self.assertTrue(machine.config['胖次方案B'])
        self.assertFalse(machine.config['前方案B'])
        self.assertTrue(machine.config['前远征'])
        self.assertTrue(machine.config['后远征'])

    def test_pants_full_exits_via_before_expedition_and_schedules_next_daily(self):
        with patch('module.vision.color.to_screen', TaskController.screen_point):
            sortie_screen = frame_for('出征-出征')
            paint_points(sortie_screen, '323|409|E6E6E6,345|415|E6E6E6,233|436|E6E6E6,344|517|E6E6E6,157|501|E6E6E6,308|600|E6E6E6')
            paint_points(sortie_screen, '509|754|22130A,522|743|A36939,507|768|925D33')
            paint_points(sortie_screen,
                         '518|777|F7F4F2,515|777|FAF8F7,512|782|FBFAF8,509|780|F7F4F2,'
                         '510|781|FFFEFE,518|778|F3EEEA,514|781|FBFAF8')
            pants_full_frame = png(sortie_screen)

        replay = SortieReplay(task='sortie_b', runs=5, legacy={'胖次方案B': True})
        replay.run(pants_full_frame, lambda *a: self.home)
        self.assertEqual(len(replay.inputs), 1)  # clicks return home once
        self.assertEqual(replay.machine.globals[identifier('现在方案')], '挂远征'.encode())
        self.assertEqual(replay.machine.globals[identifier('战斗次数B')], 0)

        with TemporaryDirectory() as folder:
            root = Path(folder)
            save_field(root, 'sortie_b.Scheduler.Enable', True)
            save_field(root, 'sortie_b.Scheduler.StartTime', '00:20')
            controller = TaskController(Runtime(root))
            controller.vm = replay.machine
            controller.result.update(task='sortie_b', page='港区', settings=read_tasks(root)['sortie_b'])
            controller.complete()
            self.assertEqual(controller.result['status'], 'completed')
            due = datetime.fromisoformat(controller.due['sortie_b'])
            self.assertEqual(due.astimezone().strftime('%H:%M'), '00:20')

    def test_pants_plan_continues_after_first_battle_when_not_full(self):
        with patch('module.vision.color.to_screen', TaskController.screen_point):
            sortie_unfull = frame_for('出征-出征')
            paint_points(sortie_unfull, '323|409|E6E6E6,345|415|E6E6E6,233|436|E6E6E6,344|517|E6E6E6,157|501|E6E6E6,308|600|E6E6E6')
            paint_points(sortie_unfull, '509|754|22130A,522|743|A36939,507|768|925D33')
            pants_unfull_frame = png(sortie_unfull)

            sortie_full = frame_for('出征-出征')
            paint_points(sortie_full, '323|409|E6E6E6,345|415|E6E6E6,233|436|E6E6E6,344|517|E6E6E6,157|501|E6E6E6,308|600|E6E6E6')
            paint_points(sortie_full, '509|754|22130A,522|743|A36939,507|768|925D33')
            paint_points(sortie_full,
                         '518|777|F7F4F2,515|777|FAF8F7,512|782|FBFAF8,509|780|F7F4F2,'
                         '510|781|FFFEFE,518|778|F3EEEA,514|781|FBFAF8')
            pants_full_frame = png(sortie_full)

        # Even if legacy/saved config still carries runs=1, sortie_b must NOT stop after 1 battle.
        replay = SortieReplay(task='sortie_b', runs=1, legacy={'胖次方案B': True})
        replay.machine.globals[identifier('战斗次数B')] = 1
        plans_at_clicks = []

        def on_input(*_args):
            plans_at_clicks.append(replay.machine.globals[identifier('现在方案')])
            if len(plans_at_clicks) == 1:
                return pants_full_frame
            return self.home

        replay.run(pants_unfull_frame, on_input)
        self.assertGreaterEqual(len(replay.inputs), 2)
        self.assertEqual(plans_at_clicks[0], b'B')
        self.assertIn('胖次没捞完,触发方案B,此提示只出现一次', replay.logs)
        self.assertEqual(replay.machine.globals[identifier('现在方案')], '挂远征'.encode())
        self.assertEqual(replay.machine.globals[identifier('挂远征原因')], ',脚本设置不战斗,转远征'.encode())


class TaskControllerInputGuardTest(unittest.TestCase):
    def _controller(self, root):
        runtime = Runtime(root)
        runtime.adb = SimpleNamespace(
            ensure_input_ready=lambda *a: None,
            click=lambda *a: None,
            swipe=lambda *a: None,
        )
        runtime.frame = None
        return TaskController(runtime)

    def test_cross_page_retreat_loop_does_not_trigger_stuck_guard(self):
        with TemporaryDirectory() as folder:
            controller = self._controller(Path(folder))
            now_t = [100.0]
            with patch('module.runtime.controller.time.monotonic', side_effect=lambda: now_t[0]):
                for _ in range(6):
                    for page_name, coords in (
                        ('出征-出征', (564, 639)),
                        ('出征准备', (497, 546)),
                        ('二选一A', (13, 359)),
                        ('遭遇敌方舰队', (13, 359)),
                        ('敌方阵型', (1000, 650)),
                    ):
                        now_t[0] += 1.5
                        controller.page(page_name)
                        now_t[0] += 0.3
                        controller.input('tap', coords)
            self.assertEqual(controller.result['inputs'], 30)

    def test_same_page_repeated_tap_triggers_stuck_guard_with_page_name(self):
        with TemporaryDirectory() as folder:
            controller = self._controller(Path(folder))
            now_t = [100.0]
            with patch('module.runtime.controller.time.monotonic', side_effect=lambda: now_t[0]):
                controller.page('遭遇敌方舰队')
                for _ in range(10):
                    now_t[0] += 1.0
                    controller.input('tap', (13, 359))
                now_t[0] += 1.0
                with self.assertRaises(RuntimeError) as ctx:
                    controller.input('tap', (13, 359))
            self.assertIn('同一页面一分钟重复十次同一操作（遭遇敌方舰队）', str(ctx.exception))

    def test_same_page_burst_taps_within_burst_window_do_not_trigger(self):
        with TemporaryDirectory() as folder:
            controller = self._controller(Path(folder))
            now_t = [100.0]
            with patch('module.runtime.controller.time.monotonic', side_effect=lambda: now_t[0]):
                controller.page('战斗中')
                for _ in range(15):
                    now_t[0] += 0.1
                    controller.input('tap', (500, 300))
            self.assertEqual(controller.result['inputs'], 15)

    def test_sortie_runs_past_30_minutes_without_trial_halt(self):
        with patch('module.vision.color.to_screen', TaskController.screen_point):
            home = png(frame_for('港区'))
        replay = SortieReplay(
            task='sortie_a',
            legacy={'前方案A': True, '章': 5, '图': 0},
            general={'战斗次数限制': '0'},
        )
        replay.machine.globals[identifier('战斗次数')] = 1
        replay.clock = 1_900_000  # 超过 30 分钟（1800000 ms）原脚本试用阈值与 5 分钟心跳阈值
        replay.run(home)
        self.assertFalse(any('SL试用结束' in msg for msg in replay.logs))
        self.assertEqual(replay.machine.globals[identifier('试用')], 0)


if __name__ == '__main__':
    unittest.main()
