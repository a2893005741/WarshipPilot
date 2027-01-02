"""Tests for fault-triggered game restart recovery (ADB, state machine, scheduler, API)."""
from datetime import datetime, timezone
from pathlib import Path
import tempfile
import threading
import unittest
from unittest.mock import Mock, patch

from starlette.testclient import TestClient
import numpy as np

from module.api.app import create_app
from module.config.task_settings import TaskDraft, save_task
from module.device.adb_client import Adb, GAME_PACKAGE
from module.device.device import ScreenSizeError
from module.exception import RequestHumanTakeover
from module.expedition.expedition import ExpeditionResult
from module.runtime.controller import MAX_GAME_RESTARTS, MAX_TASK_FAILURES, TaskController
from module.runtime.native import GatedDevice, NativeRun, TaskStopped
from module.runtime.restart import GameRestart, RestartResult
from module.runtime.runtime import FrameRecord, Runtime
from module.ui.navigation import GameStuckError
from module.vision.color import to_screen
from tests.synthetic import DETECTOR, frame_for, handlers

ROOT = Path(__file__).resolve().parents[1]


class AdbAppControlTest(unittest.TestCase):
    def setUp(self):
        self.adb = Adb('adb.exe')

    def test_is_game_foreground_checks_resumed_activity(self):
        with patch.object(self.adb, 'shell', return_value='mResumedActivity: ActivityRecord{abc com.huanmeng.zhanjian2/.Main}') as shell:
            self.assertTrue(self.adb.is_game_foreground('127.0.0.1:16416'))
            shell.assert_called_once_with('127.0.0.1:16416', 'dumpsys', 'activity', 'activities')
        with patch.object(self.adb, 'shell', return_value='mResumedActivity: ActivityRecord{abc com.android.launcher/.Launcher}'):
            self.assertFalse(self.adb.is_game_foreground('127.0.0.1:16416'))

    def test_stop_app_resets_cache_and_calls_force_stop(self):
        self.adb.input_checked = 123.0
        with patch.object(self.adb, 'shell') as shell:
            self.adb.stop_app('127.0.0.1:16416')
        self.assertEqual(self.adb.input_checked, 0.0)
        shell.assert_called_once_with('127.0.0.1:16416', 'am', 'force-stop', GAME_PACKAGE)

    def test_start_app_prefers_am_start_and_falls_back_to_monkey(self):
        self.adb.input_checked = 99.0
        with patch.object(self.adb, 'shell', return_value='Starting: Intent { ... }') as shell:
            self.adb.start_app('127.0.0.1:16416')
        self.assertEqual(self.adb.input_checked, 0.0)
        self.assertEqual(shell.call_count, 1)
        self.assertEqual(shell.call_args.args[:4], ('127.0.0.1:16416', 'am', 'start', '-a'))

        with patch.object(self.adb, 'shell', side_effect=['Error: Activity class not exist', 'Events injected: 1']) as shell:
            self.adb.start_app('127.0.0.1:16416')
        self.assertEqual(shell.call_count, 2)
        self.assertEqual(shell.call_args_list[1].args[:3], ('127.0.0.1:16416', 'monkey', '-p'))

        with patch.object(self.adb, 'shell', side_effect=['Permission Denial', '** No activities found to run']):
            with self.assertRaises(RuntimeError):
                self.adb.start_app('127.0.0.1:16416')


class ScriptedRestartDevice:
    def __init__(self, frames, foreground_seq=None, transitions=None):
        self.frames = list(frames)
        self.foreground_seq = list(foreground_seq if foreground_seq is not None else [True])
        self.transitions = dict(transitions or {})
        self.actions = []
        self.clicks = []
        self.current_page = None

    def app_stop(self):
        self.actions.append('stop')

    def app_start(self):
        self.actions.append('start')

    def app_is_foreground(self):
        self.actions.append('fg')
        if len(self.foreground_seq) > 1:
            return self.foreground_seq.pop(0)
        return self.foreground_seq[0]

    def screenshot(self):
        item = self.frames.pop(0) if len(self.frames) > 1 else self.frames[0]
        if isinstance(item, Exception):
            raise item
        self.current_page = DETECTOR.detect(item)
        return item

    def click(self, x, y):
        self.clicks.append((self.current_page, (x, y)))
        if self.current_page in self.transitions:
            self.frames.insert(0, self.transitions[self.current_page])


class GameRestartStateMachineTest(unittest.TestCase):
    def test_restart_walks_through_login_and_popups_to_home(self):
        black = np.zeros((720, 1280, 3), np.uint8)
        sequence = [
            black,
            frame_for('进入游戏'),
            frame_for('选择大区'),
            frame_for('选择服务器'),
            frame_for('公告'),
            frame_for('每日签到'),
            frame_for('港区'),
            frame_for('港区'),
        ]
        device = ScriptedRestartDevice(sequence, foreground_seq=[False, True, True])
        worker = GameRestart(
            device, detector=DETECTOR, handlers=handlers(), sleep=lambda _s: None,
            stop_wait=0, settle_wait=0, interval=0, enter_wait=0, confirm_wait=0,
        )
        result = worker.run()
        self.assertTrue(result.arrived)
        self.assertEqual(device.actions, ['stop', 'start', 'fg', 'fg'])
        expected_pages = ['进入游戏', '选择大区', '选择服务器', '公告', '每日签到']
        self.assertEqual([p for p, _ in device.clicks], expected_pages)
        h = handlers()
        for page, pos in device.clicks:
            self.assertEqual(pos, to_screen(*h[page]['first_tap']))
        self.assertEqual(result.pages, [*expected_pages, '港区'])

    def test_restart_stops_without_clicking_on_account_login(self):
        device = ScriptedRestartDevice([frame_for('进入游戏'), frame_for('账号登录')])
        worker = GameRestart(
            device, detector=DETECTOR, handlers=handlers(), sleep=lambda _s: None,
            stop_wait=0, settle_wait=0, interval=0, enter_wait=0,
        )
        with self.assertRaises(RequestHumanTakeover):
            worker.run()
        self.assertEqual([p for p, _ in device.clicks], ['进入游戏'])

    def test_restart_raises_when_foreground_times_out(self):
        device = ScriptedRestartDevice([frame_for('港区')], foreground_seq=[False])
        worker = GameRestart(
            device, detector=DETECTOR, handlers=handlers(), sleep=lambda _s: None,
            stop_wait=0, foreground_timeout=0.0, foreground_interval=0.0,
        )
        with self.assertRaisesRegex(RuntimeError, '未进入前台'):
            worker.run()

    def test_restart_detects_background_drop_during_unknown_screens(self):
        black = np.zeros((720, 1280, 3), np.uint8)
        device = ScriptedRestartDevice([black], foreground_seq=[True, False])
        worker = GameRestart(
            device, detector=DETECTOR, handlers=handlers(), sleep=lambda _s: None,
            stop_wait=0, settle_wait=0, interval=0, foreground_check_interval=3,
        )
        with self.assertRaisesRegex(RuntimeError, '退到后台或闪退'):
            worker.run()

    def test_restart_repeat_limit_and_transient_size_error(self):
        stuck_dev = ScriptedRestartDevice([frame_for('公告')])
        stuck = GameRestart(
            stuck_dev, detector=DETECTOR, handlers=handlers(), sleep=lambda _s: None,
            stop_wait=0, settle_wait=0, interval=0, repeat_limit=2,
        )
        with self.assertRaises(GameStuckError):
            stuck.run()
        self.assertEqual(len(stuck_dev.clicks), 3)

        dev = ScriptedRestartDevice([ScreenSizeError('720x1280'), frame_for('港区'), frame_for('港区')])
        worker = GameRestart(
            dev, detector=DETECTOR, handlers=handlers(), sleep=lambda _s: None,
            stop_wait=0, settle_wait=0, interval=0, confirm_wait=0, transient_size_limit=2,
        )
        self.assertTrue(worker.run().arrived)

    def test_gated_device_stop_interrupts_restart_run(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        with patch.object(Runtime, '_loop', return_value=None):
            runtime = Runtime(Path(tmp.name), ROOT)
            runtime.thread.join()
        self.addCleanup(runtime.close)
        runtime.serial = '127.0.0.1:16416'
        runtime.adb = Mock(spec=Adb)
        run = NativeRun(runtime, 'restart', {}, lambda _r, _s: None)
        gated = GatedDevice(runtime, run)
        run.stop('用户停止')
        with self.assertRaises(TaskStopped):
            gated.app_stop()
        runtime.adb.stop_app.assert_not_called()


class SchedulerRestartIntegrationTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        with patch.object(Runtime, '_loop', return_value=None):
            self.r = Runtime(self.root, ROOT)
            self.r.thread.join()
        self.addCleanup(self.r.close)
        self.r.serial = '127.0.0.1:16416'
        self.r.status = 'live'
        self.r.adb = Mock(spec=Adb, path='adb.exe')
        self.r.emulator = Mock()
        self.r.emulator.config = Mock(Emulator_ScreenshotMethod='ADB', Emulator_ControlMethod='ADB')
        self.r.emulator.screenshot.return_value = frame_for('港区')
        self.r.frame = FrameRecord(rgb=frame_for('港区'), id=1, time='2027-01-02T00:00:00+00:00', serial=self.r.serial)
        self.r.launcher = Mock()
        save_task(self.root, 'expedition', TaskDraft(enabled=True, priority=1))
        save_task(self.root, 'sortie_a', TaskDraft(enabled=True, priority=2))
        self.c = self.r.automation
        self.c.scheduler = True

    def _fail_n_times_via_legacy(self, task, count, message='同一页面一分钟重复十次同一操作（战斗中），已停止并保存现场'):
        for _ in range(count):
            self.c.result.update(task=task, name=task, status='running', page='战斗中')
            self.c.legacy_fault(message)

    def test_first_two_failures_do_not_restart_third_saves_fault_before_restart(self):
        order = []
        orig_save = self.r.save_fault

        def tracked_save(reason):
            fid = orig_save(reason)
            folder = self.root / 'log' / 'error' / fid
            self.assertTrue((folder / 'last-frame.png').is_file())
            self.assertTrue((folder / 'log.txt').is_file())
            order.append(('save_fault', fid))
            return fid

        self.r.save_fault = tracked_save
        self._fail_n_times_via_legacy('sortie_a', 2)
        self.assertIsNone(self.c.pending_restart)
        self.assertEqual(len(order), 2)
        self.assertTrue(self.c.scheduler)

        self._fail_n_times_via_legacy('sortie_a', 1)
        self.assertEqual(len(order), 3)
        self.assertIsNotNone(self.c.pending_restart)
        self.assertEqual(self.c.pending_restart['fault_id'], order[-1][1])
        self.assertTrue(self.c.scheduler)

        self.r.adb.stop_app.side_effect = lambda *_args: order.append(('app_stop', ''))
        with patch('module.runtime.restart.GameRestart.run', return_value=RestartResult(arrived=True, pages=['港区'])):
            def fake_start(self_run):
                order.append(('restart_thread', ''))
                res = RestartResult(arrived=True, pages=['港区'])
                self_run.result = res
                self_run.worker = Mock(result=res)
                self_run.on_done(self_run, 'completed')

            # Let NativeRun run synchronously against mocked GameRestart.
            with patch.object(NativeRun, 'start', fake_start):
                self.c.schedule()
        self.assertEqual(order[2][0], 'save_fault')
        self.assertEqual(order[3][0], 'restart_thread')
        self.assertEqual(self.c.game_restarts, 1)
        self.assertNotIn('sortie_a', self.c.failures)
        self.assertLessEqual(datetime.fromisoformat(self.c.due['sortie_a']), datetime.now(timezone.utc))
        self.assertTrue(self.c.scheduler)
        self.r.launcher.publish.assert_not_called()

        # Normal task completion resets consecutive restart counter.
        fake_exp = type('Run', (), {'task': 'expedition', 'result': ExpeditionResult(collected=0, remaining=[]),
                                    'worker': None, 'page': '港区', 'inputs': 0, 'last_action': '', 'error': ''})()
        self.c.native = fake_exp
        self.c.result.update(task='expedition', name='远征', settings={'enabled': True, 'interval_minutes': 30})
        self.c.native_done(fake_exp, 'completed')
        self.assertEqual(self.c.game_restarts, 0)

    def test_native_fault_refreshes_frame_saves_fault_then_schedules_restart(self):
        events = []
        orig_save = self.r.save_fault

        def tracked_refresh():
            events.append('refresh')

        def tracked_save(reason):
            events.append('save_fault')
            return orig_save(reason)

        self.r.refresh_fault_frame = tracked_refresh
        self.r.save_fault = tracked_save
        self.c.failures['expedition'] = MAX_TASK_FAILURES - 1

        fake_run = type('Run', (), {'task': 'expedition', 'result': None, 'worker': None,
                                    'page': '出征-远征', 'inputs': 1, 'last_action': '',
                                    'error': 'GameStuckError: 无法到达港区'})()
        self.c.native = fake_run
        self.c.result.update(task='expedition', name='远征', settings={'enabled': True, 'interval_minutes': 30})
        self.c.native_done(fake_run, 'fault')
        self.assertEqual(events, ['refresh', 'save_fault'])
        self.assertIsNotNone(self.c.pending_restart)
        self.assertEqual(self.c.pending_restart['task'], 'expedition')

    def test_restart_limit_stops_scheduler_and_notifies(self):
        self.c.game_restarts = MAX_GAME_RESTARTS
        self._fail_n_times_via_legacy('sortie_a', MAX_TASK_FAILURES)
        self.assertIsNone(self.c.pending_restart)
        self.assertFalse(self.c.scheduler)
        self.r.launcher.publish.assert_called_once()
        self.assertIn('连续重启游戏', self.r.launcher.publish.call_args.args[0]['content'])

    def test_restart_own_failure_stops_scheduler_without_retrying_restart(self):
        self.c.pending_restart = {'task': 'sortie_a', 'reason': 'stuck', 'fault_id': 'f1'}
        events = []
        orig_save = self.r.save_fault
        self.r.save_fault = lambda reason: (events.append('save_fault'), orig_save(reason))[1]

        def fail_start(self_run):
            events.append('restart_run')
            self_run.error = 'RequestHumanTakeover: 重启游戏后停在账号登录界面，请手动登录后重新启动调度'
            self_run.on_done(self_run, 'fault')

        with patch.object(NativeRun, 'start', fail_start):
            self.c.schedule()
        self.assertEqual(events, ['restart_run', 'save_fault'])
        self.assertFalse(self.c.scheduler)
        self.assertIsNone(self.c.pending_restart)
        self.r.launcher.publish.assert_called_once()
        self.assertIn('自动重启游戏失败', self.r.launcher.publish.call_args.args[0]['title'])

    def test_exclusions_never_trigger_game_restart(self):
        excluded = [
            'ScreenSizeError: ADB 截图尺寸为 720×1280，请把模拟器分辨率设为 1280×720',
            'error: closed',
            'adb.exe: device offline',
            'EmulatorNotRunningError: screenshot_adb() 重试失败',
            'RequestHumanTakeover: 请关闭保活',
            '旧脚本或提取工具仍在运行，不能同时接管输入',
        ]
        for msg in excluded:
            with self.subTest(msg=msg):
                self.c.scheduler = True
                self.r.status = 'live'
                self.c.failures.clear()
                self.c.pending_restart = None
                self._fail_n_times_via_legacy('sortie_a', MAX_TASK_FAILURES, message=msg)
                self.assertIsNone(self.c.pending_restart)
                self.assertFalse(self.c.scheduler)

        # Manual run (scheduler=False) never restarts game
        self.c.scheduler = False
        self.r.status = 'live'
        self.c.failures.clear()
        self.c.pending_restart = None
        self._fail_n_times_via_legacy('sortie_a', 1)
        self.assertIsNone(self.c.pending_restart)

        # Setting disabled never restarts game
        self.c.scheduler = True
        self.r.config['auto_restart_game'] = False
        self.c.failures.clear()
        self._fail_n_times_via_legacy('sortie_a', MAX_TASK_FAILURES)
        self.assertIsNone(self.c.pending_restart)
        self.assertFalse(self.c.scheduler)


class DeviceSettingsApiTest(unittest.TestCase):
    def test_auto_restart_game_setting_persists_and_keeps_legacy_clients(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        with patch.object(Runtime, '_loop', return_value=None):
            r = Runtime(Path(tmp.name), ROOT)
            r.thread.join()
        self.addCleanup(r.close)
        client = TestClient(create_app(r, 'secret', Mock()), headers={'Authorization': 'Bearer secret'})
        self.assertTrue(r.device_state()['auto_restart_game'])
        body = dict(screenshot_method='ADB', control_method='ADB', mumu_path='')
        res = client.post('/api/device-config', json=body | {'auto_restart_game': False})
        self.assertEqual(res.status_code, 200)
        self.assertFalse(res.json()['auto_restart_game'])
        # Omitting auto_restart_game keeps saved value
        res2 = client.post('/api/device-config', json=body)
        self.assertEqual(res2.status_code, 200)
        self.assertFalse(res2.json()['auto_restart_game'])
        self.assertFalse(r.settings.section('Device')['auto_restart_game'])
        # Non-boolean rejected with 400
        self.assertEqual(client.post('/api/device-config', json=body | {'auto_restart_game': 'false'}).status_code, 400)


if __name__ == '__main__':
    unittest.main()
