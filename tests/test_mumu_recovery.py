"""MuMu process control and the device-owner recovery loop, without a real device."""
import json
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import Mock, call, patch

from starlette.testclient import TestClient

from module.api.app import create_app
from module.device.adb_client import Adb, GAME_PACKAGE
from module.device.mumu import MuMuInstance
from module.runtime.runtime import Runtime

TARGET = '127.0.0.1:16416'
ROOT = Path(__file__).resolve().parents[1]


class ManagerTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name) / 'MuMu Player'
        self.exe = self.root / 'nx_main' / 'MuMuManager.exe'
        self.exe.parent.mkdir(parents=True)
        self.exe.touch()
        self.enterContext(patch('module.device.mumu.os.getenv', return_value=''))
        self.folders = self.enterContext(patch('module.device.mumu.find_mumu_folders', return_value=[self.root]))
        self.run = self.enterContext(patch('module.device.mumu.subprocess.run'))
        self.run.return_value.returncode = 0
        self.live = dict(index='1', error_code=0, is_process_started=True, is_android_started=True,
                         created_timestamp=42, adb_port=16416)
        self.down = dict(index='1', error_code=0, is_process_started=False, is_android_started=False,
                         created_timestamp=42)

    def info(self, data):
        self.run.return_value.stdout = json.dumps(data).encode()

    def test_bind_and_launch_use_only_selected_index_and_game(self):
        self.info({'1': self.live})
        instance = MuMuInstance.bind(TARGET, str(self.exe))
        self.assertFalse(instance.stopped())
        self.info(self.down)
        self.assertTrue(instance.stopped())
        instance.launch()
        self.assertEqual([c.args[0] for c in self.run.call_args_list],
                         [[str(self.exe), 'info', '-v', '1']] * 3 +
                         [[str(self.exe), 'control', '-v', '1', 'launch', '-pkg', GAME_PACKAGE]])
        self.assertTrue(all(c.kwargs['timeout'] and not c.kwargs.get('shell') for c in self.run.call_args_list))

    def test_refuse_alias_ambiguous_installation_and_wrong_port(self):
        for serial in ('emulator-5556', '127.0.0.1:7555', 'usb', '10.0.0.2:16416'):
            self.assertIsNone(MuMuInstance.bind(serial, ''))
        other = self.root.parent / 'other'
        (other / 'shell').mkdir(parents=True)
        (other / 'shell' / 'MuMuManager.exe').touch()
        self.folders.return_value.append(other)
        for path in ('', str(self.root.parent / 'unknown')):
            with self.assertRaises(RuntimeError):
                MuMuInstance.bind(TARGET, path)
        self.run.assert_not_called()
        self.info(self.live | {'adb_port': 16384})
        with self.assertRaises(RuntimeError):
            MuMuInstance.bind(TARGET, str(self.root))

    def test_unknown_or_replaced_instance_is_not_stopped(self):
        self.info(self.live)
        instance = MuMuInstance.bind(TARGET, '')
        for change in ({'index': 0}, {'created_timestamp': 43}, {'error_code': -1}):
            self.info(self.down | change)
            with self.assertRaises(RuntimeError):
                instance.stopped()
        self.info(self.down | {'is_process_started': None})
        self.assertFalse(instance.stopped())
        self.run.return_value.stdout = b'unknown command'
        with self.assertRaises(RuntimeError):
            instance.stopped()


class CrashRecoveryTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        with patch.object(Runtime, '_loop', return_value=None):
            self.r = r = Runtime(Path(tmp.name), ROOT)
            r.thread.join()
        self.addCleanup(r.close)
        r.adb = Mock(spec=Adb, path='adb.exe')
        r.open_emulator = Mock()
        r._target_listening = Mock(return_value=False)
        self.instance = Mock(serial=TARGET, index=1)
        self.instance.stopped.return_value = True
        self.bind = self.enterContext(patch.object(MuMuInstance, 'bind', return_value=self.instance))
        r.adb.profile.return_value = {'version': '5.6', 'game_foreground': True}
        r.config['serial'] = TARGET
        r.automation.scheduler = True
        r.adb.device_state.return_value = ''

    def offline(self):
        self.r._select(TARGET)
        self.r.status = 'fault'

    def poll(self):
        self.r.next_connect = 0
        self.r._auto_connect_if_due()

    def test_launch_once_wait_for_game_and_resume_same_serial(self):
        r = self.r
        self.offline()
        r.adb.device_state.return_value = 'offline'
        self.poll()
        r.adb.reconnect.assert_called_once_with(TARGET)
        self.instance.launch.assert_called_once_with()
        self.assertEqual((r.status, r.serial), ('idle', ''))
        self.poll()
        r.adb.restart_service.assert_not_called()
        self.instance.launch.assert_called_once_with()
        r.adb.device_state.return_value = 'device'
        r.adb.profile.return_value['game_foreground'] = False
        self.poll()
        self.assertIn('等待舰R', r.connect_error)
        self.assertEqual(r.status, 'idle')
        r.adb.profile.return_value['game_foreground'] = True
        self.poll()
        self.assertEqual((r.status, r.serial, r.connect_error), ('live', TARGET, ''))
        self.assertTrue(r.automation.scheduler)
        self.assertEqual(r.open_emulator.call_args_list, [call(TARGET), call(TARGET)])
        r.status = 'fault'
        r.adb.device_state.return_value = ''
        self.poll()
        self.instance.launch.assert_called_once_with()  # still in cooldown

    def test_no_cold_start_or_revival_after_target_change(self):
        self.poll()
        self.bind.assert_not_called()
        self.offline()
        self.r.set_serial('16384')
        self.poll()
        self.instance.launch.assert_not_called()

    def test_only_restart_after_confirmed_exit_while_scheduling(self):
        r = self.r
        self.offline()
        r.automation.scheduler = False
        self.poll()
        r.automation.scheduler = True
        r.automation.update_pending = True
        self.poll()
        r.automation.update_pending = False
        r.adb.device_state.return_value = 'unauthorized'
        self.poll()
        r.adb.device_state.return_value = ''
        r._target_listening.return_value = True
        self.poll()
        self.instance.stopped.assert_not_called()
        r._target_listening.return_value = False
        self.instance.stopped.return_value = False
        self.poll()
        self.instance.stopped.assert_called_once_with()
        r.control('disconnect')
        self.poll()
        self.instance.launch.assert_not_called()

    def test_manager_failure_does_not_block_adb_recovery(self):
        r = self.r
        self.offline()
        r.adb.device_state.side_effect = ['offline', 'offline', 'device']
        self.instance.stopped.side_effect = RuntimeError('unknown status')
        self.poll()
        self.instance.launch.assert_not_called()
        r.adb.restart_service.assert_called_once_with()
        self.assertEqual((r.serial, r.status), (TARGET, 'live'))

    def test_timeout_stops_scheduler_without_replaying_launch(self):
        r = self.r
        self.offline()
        self.instance.launch.side_effect = subprocess.TimeoutExpired('launch', 10)
        self.poll()
        r.mumu_start_deadline = -1
        self.poll()
        self.assertFalse(r.automation.scheduler)
        self.assertFalse(r.settings.section('Scheduler')['Enable'])
        self.instance.launch.assert_called_once_with()

    def test_capture_fault_releases_script_and_discards_pending_swipe(self):
        r = self.r
        r._select(TARGET)
        c = r.automation
        c.vm, c.touch = Mock(), {'start': (1, 2)}
        c.result.update(task='reward', status='running')
        r.capture = Mock(side_effect=RuntimeError('offline'))

        def wait(_):
            if r.mumu_start_deadline or r.wake.wait.call_count >= 5:
                r.stop_event.set()

        r.wake.wait = Mock(side_effect=wait)
        try:
            r._loop()
        finally:
            r.stop_event.clear()
        self.assertEqual(r.capture.call_count, 3)
        self.assertFalse(c.busy)
        self.assertIsNone(c.touch)
        self.assertEqual(c.result['status'], 'fault')
        self.assertIn('reward', c.due)
        self.instance.launch.assert_called_once_with()

    def test_device_settings_persist_and_older_clients_keep_switch(self):
        r = self.r
        client = TestClient(create_app(r, 'secret', Mock()), headers={'Authorization': 'Bearer secret'})
        body = dict(screenshot_method='ADB', control_method='ADB', mumu_path='')
        self.assertTrue(r.device_state()['auto_restart_emulator'])
        response = client.post('/api/device-config', json=body | {'auto_restart_emulator': False})
        self.assertFalse(response.json()['auto_restart_emulator'])
        self.assertFalse(client.post('/api/device-config', json=body).json()['auto_restart_emulator'])
        self.assertFalse(r.settings.section('Device')['auto_restart_emulator'])
        self.assertEqual(client.post('/api/device-config', json=body | {'auto_restart_emulator': 'false'}).status_code, 400)
        self.offline()
        self.poll()
        self.bind.assert_not_called()
        self.instance.launch.assert_not_called()
