"""ADB recovery tests. No commands are sent to a real emulator."""
from pathlib import Path
import threading
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, call, patch

from starlette.testclient import TestClient

from module.api.app import create_app
from module.device.adb_client import Adb, mumu12_alias_port
from module.runtime.runtime import Runtime


TARGET = '127.0.0.1:16416'


class AdbRestartTest(unittest.TestCase):
    def test_restart_sequence(self):
        adb = Adb('adb.exe')
        with patch.object(adb, 'run') as run:
            adb.restart_service()
        self.assertEqual(run.call_args_list, [call('kill-server', timeout=20), call('start-server', timeout=20)])

    def test_reconnect_only_touches_target_port(self):
        adb = Adb('adb.exe')
        with patch.object(adb, 'run', return_value=b'') as run:
            adb.reconnect(TARGET)
        self.assertEqual(run.call_args_list, [call('disconnect', TARGET), call('connect', TARGET)])

    def test_device_state_is_exact_and_does_not_query_other_devices(self):
        adb = Adb('adb.exe')
        output = f'List of devices attached\n127.0.0.1:5555 device\n{TARGET} offline\n'.encode()
        with patch.object(adb, 'run', return_value=output) as run:
            self.assertEqual(adb.device_state(TARGET), 'offline')
        run.assert_called_once_with('devices', '-l')


class RuntimeRecoveryTest(unittest.TestCase):
    def setUp(self):
        self.runtime = r = Runtime.__new__(Runtime)
        r.adb = Mock(spec=Adb)
        r.lock, r.io_lock = threading.RLock(), threading.Lock()
        r.config = {'serial': TARGET, 'screenshot_method': 'ADB', 'control_method': 'ADB'}
        r.benchmark = {'running': False}
        r.automation = SimpleNamespace(busy=False, update_pending=False, scheduler=False)
        r.mumu_instance = None
        r.next_emulator_restart = r.mumu_start_deadline = 0
        r.auto_connect_enabled = True
        r.next_connect = r.next_adb_restart = 0
        r.status, r.serial, r.connect_error = 'idle', '', ''
        r.setup_error = r.emulator_error = ''
        r.store = Mock()
        r.recent_frames = {}
        r.wake = threading.Event()
        r.close_emulator = Mock()
        r.open_emulator = Mock()
        r.adb.profile.return_value = {'version': '5.6.0'}
        r.save_config = Mock()

    def test_automatic_restart_when_target_stays_offline(self):
        r = self.runtime
        r.adb.device_state.side_effect = ['offline', 'offline', 'device']
        r._auto_connect_if_due()
        self.assertEqual(r.adb.method_calls, [
            call.connect(TARGET), call.device_state(TARGET), call.reconnect(TARGET),
            call.device_state(TARGET), call.close(), call.restart_service(),
            call.connect(TARGET), call.device_state(TARGET), call.profile(TARGET),
        ])
        self.assertEqual((r.serial, r.status, r.connect_error), (TARGET, 'live', ''))
        r.save_config.assert_not_called()

    def test_offline_target_can_recover_without_server_restart(self):
        r = self.runtime
        r.adb.device_state.side_effect = ['offline', 'device']
        r._auto_connect_if_due()
        r.adb.reconnect.assert_called_once_with(TARGET)
        r.adb.restart_service.assert_not_called()
        self.assertEqual(r.status, 'live')

    def test_persistent_failure_respects_restart_cooldown(self):
        r = self.runtime
        r.adb.device_state.return_value = 'offline'
        r._auto_connect_if_due()
        r.next_connect = 0
        r._auto_connect_if_due()
        r.adb.restart_service.assert_called_once_with()
        self.assertIn('未在线', r.connect_error)

    def test_unavailable_server_is_restarted(self):
        r = self.runtime
        r.adb.device_state.side_effect = [RuntimeError('ADB unavailable'), 'device']
        r._auto_connect_if_due()
        r.adb.restart_service.assert_called_once_with()
        self.assertEqual(r.serial, TARGET)

    def test_closed_port_does_not_restart_shared_server(self):
        r = self.runtime
        r.adb.device_state.return_value = ''
        with patch.object(r, '_target_listening', return_value=False):
            r._auto_connect_if_due()
        r.adb.restart_service.assert_not_called()
        self.assertIn('未在线', r.connect_error)

    def test_listening_target_missing_from_adb_triggers_restart(self):
        r = self.runtime
        r.adb.device_state.side_effect = ['', 'device']
        with patch.object(r, '_target_listening', return_value=True):
            r._auto_connect_if_due()
        r.adb.restart_service.assert_called_once_with()
        self.assertEqual(r.serial, TARGET)

    def test_connecting_another_address_preserves_live_device(self):
        r = self.runtime
        r.serial, r.status = TARGET, 'live'
        r.adb.device_state.return_value = 'offline'
        with self.assertRaisesRegex(RuntimeError, '未在线'):
            r.connect_adb('127.0.0.1:16448')
        r.adb.restart_service.assert_not_called()
        self.assertEqual((r.serial, r.status), (TARGET, 'live'))

    def test_unauthorized_target_does_not_restart_shared_server(self):
        r = self.runtime
        r.adb.device_state.return_value = 'unauthorized'
        r._auto_connect_if_due()
        r.adb.restart_service.assert_not_called()
        self.assertIn('未授权', r.connect_error)

    def test_missing_game_does_not_restart_shared_server(self):
        r = self.runtime
        r.adb.device_state.return_value = 'device'
        r.adb.profile.side_effect = ValueError('没有安装战舰少女R')
        r._auto_connect_if_due()
        r.adb.restart_service.assert_not_called()
        self.assertIn('没有安装', r.connect_error)

    def test_manual_restart_refuses_busy_task(self):
        r = self.runtime
        r.automation.busy = True
        with self.assertRaises(ValueError):
            r.restart_adb()
        r.adb.restart_service.assert_not_called()

    def test_http_restart_uses_saved_target_and_requires_auth(self):
        r = self.runtime
        r.adb.device_state.return_value = 'device'
        r.resources = Path(__file__).resolve().parents[1]
        r.updater = None
        client = TestClient(create_app(r, 'secret', Mock()))
        self.assertEqual(client.post('/api/restart-adb', json={}).status_code, 401)
        r.adb.restart_service.assert_not_called()
        response = client.post('/api/restart-adb', json={'serial': '127.0.0.1:5555'},
                               headers={'Authorization': 'Bearer secret'})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()['serial'], TARGET)
        r.adb.restart_service.assert_called_once_with()
        r.adb.connect.assert_called_once_with(TARGET)
        self.assertEqual((r.serial, r.status), (TARGET, 'live'))

    def test_manual_restart_reports_failure_and_keeps_target_for_retry(self):
        r = self.runtime
        r.serial, r.status = TARGET, 'live'
        r.adb.device_state.return_value = 'offline'
        with self.assertRaisesRegex(RuntimeError, '未在线'):
            r.restart_adb()
        self.assertEqual((r.serial, r.status, r.config['serial']), ('', 'idle', TARGET))
        self.assertIn('未在线', r.connect_error)


class MuMu12AliasTest(unittest.TestCase):
    """emulator-55xx is MuMu12's ADB-scan alias; nemu_ipc needs 127.0.0.1:16xxx."""

    def test_alias_ports(self):
        self.assertEqual(mumu12_alias_port('emulator-5556'), 5557)
        self.assertEqual(mumu12_alias_port('127.0.0.1:5555'), 5555)
        self.assertEqual(mumu12_alias_port('127.0.0.1:7555'), 7555)
        for serial in (TARGET, '127.0.0.1:62001', 'R5CT123ABC'):
            self.assertIsNone(mumu12_alias_port(serial))

    def _adb(self, boot_ids):
        adb = Adb('adb.exe')
        adb.connect = Mock(return_value='connected')
        adb.device_state = Mock(return_value='device')
        adb.boot_id = Mock(side_effect=lambda s: boot_ids[s])
        return adb

    def test_alias_maps_to_instance_with_same_boot_id(self):
        adb = self._adb({'emulator-5556': 'b', '127.0.0.1:16384': 'a', TARGET: 'b'})
        with patch('module.device.adb_client._listening', side_effect=lambda p: p in (16384, 16416)):
            self.assertEqual(adb.mumu12_serial('emulator-5556'), TARGET)
        # emulator-5556 is guessed as instance 1 first, so instance 0 is never connected.
        adb.connect.assert_called_once_with(TARGET)

    def test_other_emulator_is_not_redirected(self):
        adb = self._adb({'emulator-5556': 'ld', '127.0.0.1:16384': 'a'})
        with patch('module.device.adb_client._listening', side_effect=lambda p: p == 16384):
            self.assertIsNone(adb.mumu12_serial('emulator-5556'))
        adb.boot_id = Mock()
        with patch('module.device.adb_client._listening', return_value=False):
            self.assertIsNone(adb.mumu12_serial('emulator-5556'))
        adb.boot_id.assert_not_called()

    def test_runtime_selects_and_saves_redirected_serial(self):
        r = Runtime.__new__(Runtime)
        r.adb = Mock(spec=Adb)
        r.adb.mumu12_serial.return_value = TARGET
        r.adb.profile.return_value = {'version': '5.6.1'}
        r.lock = threading.RLock()
        r.config = {'serial': 'emulator-5556', 'screenshot_method': 'nemu_ipc', 'control_method': 'ADB'}
        r.recent_frames, r.emulator_error = {}, ''
        r.store, r.open_emulator, r.save_config = Mock(), Mock(), Mock()
        r.wake = threading.Event()
        r._select('emulator-5556')
        r.adb.profile.assert_called_once_with(TARGET)
        r.open_emulator.assert_called_once_with(TARGET)
        self.assertEqual((r.serial, r.config['serial']), (TARGET, TARGET))
        r.save_config.assert_called_once_with()

    def test_non_mumu12_serial_runs_nemu_ipc_over_adb(self):
        r = Runtime.__new__(Runtime)
        r.adb = Mock(spec=Adb, path='adb.exe')
        r.config = {'screenshot_method': 'nemu_ipc', 'control_method': 'nemu_ipc', 'mumu_path': ''}
        r.emulator, r.store = None, Mock()
        with patch('module.device.device.Device') as device:
            r.open_emulator('emulator-5556')
        config = device.call_args.args[0]
        self.assertEqual((config.Emulator_ScreenshotMethod, config.Emulator_ControlMethod), ('ADB', 'ADB'))
        self.assertEqual(r.config['screenshot_method'], 'nemu_ipc')  # saved setting untouched
        with patch('module.device.device.Device') as device:
            r.open_emulator(TARGET)
        self.assertEqual(device.call_args.args[0].Emulator_ScreenshotMethod, 'nemu_ipc')


class SerialAutoDetectTest(unittest.TestCase):
    """Blank Serial: connect only the single online instance with the game."""

    def _adb(self, items, boot_ids):
        adb = Adb('adb.exe')
        adb.connect = Mock(return_value='connected')
        adb.discover = Mock(return_value=[{'serial': s, 'state': st, 'game_installed': g} for s, st, g in items])
        adb.boot_id = Mock(side_effect=lambda s: boot_ids[s])
        return adb

    def test_aliases_of_one_instance_collapse_to_16xxx(self):
        adb = self._adb([('emulator-5554', 'device', False), ('emulator-5556', 'device', True),
                         (TARGET, 'device', True)], {'emulator-5556': 'b', TARGET: 'b'})
        with patch('module.device.adb_client._listening', side_effect=lambda p: p == 16416):
            self.assertEqual(adb.game_instances(), [TARGET])
        adb.connect.assert_called_once_with(TARGET)
        adb.boot_id.assert_has_calls([call('emulator-5556'), call(TARGET)])

    def test_runtime_picks_only_single_instance(self):
        r = Runtime.__new__(Runtime)
        r.adb, r.store = Mock(spec=Adb), Mock()
        r.config = {'serial': ''}
        r.adb.game_instances.return_value = [TARGET]
        self.assertEqual(r._configured_serial(), TARGET)
        r.adb.game_instances.return_value = []
        with self.assertRaisesRegex(ValueError, '没有找到'):
            r._configured_serial()
        r.adb.game_instances.return_value = [TARGET, '127.0.0.1:16384']
        with self.assertRaisesRegex(ValueError, '多个'):
            r._configured_serial()
        r.config['serial'] = '127.0.0.1:16384'
        r.adb.game_instances.reset_mock()
        self.assertEqual(r._configured_serial(), '127.0.0.1:16384')
        r.adb.game_instances.assert_not_called()
