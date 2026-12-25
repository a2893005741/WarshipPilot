"""AzurPilot WebUI protocol served by WarshipPilot (module/api/alas)."""
from pathlib import Path
import tempfile
import threading
import unittest

from starlette.applications import Starlette
from starlette.routing import WebSocketRoute
from starlette.testclient import TestClient

from module.api.alas.config_adapter import alas_schema, convert_field
from module.api.alas.router import Router
from module.api.alas.service import INSTANCE
from module.api.alas.socket import Gateway
from module.config.task_settings import TaskDraft, save_task
from module.logger import Store


class Automation:
    def __init__(self):
        self.scheduler, self.busy, self.result, self.due = False, False, {'status': 'idle'}, {}
        self.started = []
        self.cancelled = []

    def control(self, action, task=''):
        self.scheduler = action == 'scheduler-start'

    def start(self, task):
        self.started.append(task)

    def cancel_task(self, task):
        self.cancelled.append(task)
        self.due.pop(task, None)


class Runtime:
    def __init__(self, root):
        self.store = Store(root)
        self.automation = Automation()
        self.lock = threading.RLock()
        self.wake = threading.Event()
        self.updater = None
        self.serial, self.status, self.frame = '127.0.0.1:16416', 'live', None

    def device_state(self):
        return {'screenshot_method': 'nemu_ipc', 'control_method': 'ADB'}


class ProtocolTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.runtime = Runtime(self.root)
        self.addCleanup(self.runtime.store.close)
        save_task(self.root, 'expedition', TaskDraft(enabled=True))
        gateway = Gateway(Router(self.runtime), 'secret')
        self.client = TestClient(Starlette(routes=[WebSocketRoute('/api/v1/ws', gateway.endpoint)]))
        self.sequence = 0

    def call(self, ws, method, params=None):
        self.sequence += 1
        ws.send_json({'v': 1, 'type': 'request', 'id': f'r{self.sequence}', 'method': method, 'params': params or {}})
        while True:
            message = ws.receive_json()
            if message.get('type') == 'response' and message['id'] == f'r{self.sequence}':
                return message

    def login(self, ws):
        session = ws.receive_json()
        self.assertEqual((session['topic'], session['data']['authRequired']), ('session', True))
        self.assertIn('serverCommit', session['data'])
        self.assertIn('frontendHash', session['data'])
        self.assertTrue(self.call(ws, 'auth.login', {'password': 'secret'})['ok'])

    def test_login_schema_config_and_overview(self):
        with self.client.websocket_connect('/api/v1/ws') as ws:
            self.login(ws)
            schema = self.call(ws, 'schema.get', {'language': 'zh-CN'})['result']
            self.assertIn('expedition', schema['menu']['DailyMission']['tasks'])
            self.assertEqual(schema['translations']['Task']['expedition']['name'], '远征')
            self.assertEqual(schema['args']['campaign']['Campaign']['战役章节']['option'], [0, 1, 2, 3, 4])
            self.assertEqual(schema['translations']['Campaign']['战役章节']['2'], '战列')
            # one group, task-specific wording
            self.assertEqual(schema['translations']['TaskArgs']['reward']['Scheduler']['IntervalMinutes']['name'], '检查间隔（分钟）')

            self.assertEqual([i['name'] for i in self.call(ws, 'instances.list')['result']], [INSTANCE])
            config = self.call(ws, 'config.get', {'instance': INSTANCE})['result']
            self.assertTrue(config['values']['expedition']['Scheduler']['Enable'])
            patched = self.call(ws, 'config.patch', {'instance': INSTANCE, 'revision': config['revision'], 'changes': [
                {'path': 'campaign.Campaign.战役章节', 'value': 3},
                {'path': 'campaign.Scheduler.NextRun', 'value': '2030-01-02 03:04:05'}]})['result']
            self.assertEqual(patched['values']['campaign']['Campaign']['战役章节'], 3)
            self.assertEqual(patched['values']['campaign']['Scheduler']['NextRun'], '2030-01-02 03:04:05')
            self.assertNotEqual(patched['revision'], config['revision'])
            refused = self.call(ws, 'config.patch', {'instance': INSTANCE, 'changes': [
                {'path': 'campaign.Campaign.战役SL', 'value': True}]})
            self.assertEqual(refused['error']['code'], 'READ_ONLY')

            overview = self.call(ws, 'overview.get', {'instance': INSTANCE})['result']
            self.assertEqual((overview['status'], overview['tasks'][0]['name']), ('stopped', 'expedition'))
            started = self.call(ws, 'scheduler.start', {'instance': INSTANCE})['result']
            self.assertEqual(started['status'], 'running')
            self.call(ws, 'tasks.run', {'instance': INSTANCE, 'task': 'reward'})
            self.assertEqual(self.runtime.automation.started, ['reward'])

    def test_exercise_can_be_configured_queued_and_run_through_webui(self):
        with self.client.websocket_connect('/api/v1/ws') as ws:
            self.login(ws)
            patched = self.call(ws, 'config.patch', {'instance': INSTANCE, 'changes': [
                {'path': 'exercise.Scheduler.Enable', 'value': True},
                {'path': 'exercise.Exercise.演习舰队', 'value': 3},
                {'path': 'exercise.Exercise.演习阵型', 'value': 4}]})
            self.assertTrue(patched['ok'])
            overview = self.call(ws, 'overview.get', {'instance': INSTANCE})['result']
            self.assertIn('exercise', [row['name'] for row in overview['tasks']])
            self.assertTrue(self.call(ws, 'tasks.runNow', {'instance': INSTANCE, 'task': 'exercise'})['ok'])
            self.assertIn('exercise', self.runtime.automation.due)
            self.assertTrue(self.call(ws, 'tasks.run', {'instance': INSTANCE, 'task': 'exercise'})['ok'])
            self.assertEqual(self.runtime.automation.started, ['exercise'])

    def test_sortie_plans_can_be_configured_queued_and_run_through_webui(self):
        with self.client.websocket_connect('/api/v1/ws') as ws:
            self.login(ws)
            patched = self.call(ws, 'config.patch', {'instance': INSTANCE, 'changes': [
                {'path': 'sortie_a.Scheduler.Enable', 'value': True},
                {'path': 'sortie_a.Fleet.出征舰队', 'value': 1},
                {'path': 'sortie_b.Scheduler.Enable', 'value': True},
                {'path': 'sortie_b.Map.章B', 'value': 5}]})
            self.assertTrue(patched['ok'])
            refused = self.call(ws, 'config.patch', {'instance': INSTANCE, 'changes': [
                {'path': 'sortie_a.Sortie.大破出征', 'value': True}]})
            self.assertEqual(refused['error']['code'], 'READ_ONLY')
            overview = self.call(ws, 'overview.get', {'instance': INSTANCE})['result']
            names = [row['name'] for row in overview['tasks']]
            self.assertIn('sortie_a', names)
            self.assertIn('sortie_b', names)
            self.assertTrue(self.call(ws, 'tasks.runNow', {'instance': INSTANCE, 'task': 'sortie_a'})['ok'])
            self.assertIn('sortie_a', self.runtime.automation.due)
            self.assertTrue(self.call(ws, 'tasks.run', {'instance': INSTANCE, 'task': 'sortie_a'})['ok'])
            self.assertTrue(self.call(ws, 'tasks.run', {'instance': INSTANCE, 'task': 'sortie_b'})['ok'])
            self.assertEqual(self.runtime.automation.started, ['sortie_a', 'sortie_b'])

    def test_sortie_preset_patch_overrides_and_custom_restores_via_webui(self):
        with self.client.websocket_connect('/api/v1/ws') as ws:
            self.login(ws)
            self.assertTrue(self.call(ws, 'config.patch', {'instance': INSTANCE, 'changes': [
                {'path': 'sortie_a.Map.章', 'value': 7},
                {'path': 'sortie_a.Map.图', 'value': 3},
                {'path': 'sortie_a.Battle.一战夜战', 'value': False},
            ]})['ok'])
            preset_res = self.call(ws, 'config.patch', {'instance': INSTANCE, 'changes': [
                {'path': 'sortie_a.Map.6-1炸鱼', 'value': True},
            ]})['result']
            a_vals = preset_res['values']['sortie_a']
            self.assertFalse(a_vals['Map']['自定义'])
            self.assertTrue(a_vals['Map']['6-1炸鱼'])
            self.assertEqual((a_vals['Map']['章'], a_vals['Map']['图']), (5, 0))
            self.assertEqual((a_vals['Battle']['一战罗盘'], a_vals['Battle']['第一点阵型'], a_vals['Battle']['一战夜战']), (3, 4, True))

            restored_res = self.call(ws, 'config.patch', {'instance': INSTANCE, 'changes': [
                {'path': 'sortie_a.Map.自定义', 'value': True},
            ]})['result']
            a_restored = restored_res['values']['sortie_a']
            self.assertTrue(a_restored['Map']['自定义'])
            self.assertFalse(a_restored['Map']['6-1炸鱼'])
            self.assertEqual((a_restored['Map']['章'], a_restored['Map']['图']), (7, 3))
            self.assertFalse(a_restored['Battle']['一战夜战'])

    def test_disabling_task_via_config_patch_cancels_schedule_and_removes_from_overview(self):
        with self.client.websocket_connect('/api/v1/ws') as ws:
            self.login(ws)
            self.assertTrue(self.call(ws, 'config.patch', {'instance': INSTANCE, 'changes': [
                {'path': 'sortie_b.Scheduler.Enable', 'value': True},
                {'path': 'sortie_b.Scheduler.NextRun', 'value': '2030-01-02 03:04:05'}]})['ok'])
            overview = self.call(ws, 'overview.get', {'instance': INSTANCE})['result']
            self.assertIn('sortie_b', [row['name'] for row in overview['tasks']])
            self.assertTrue(self.call(ws, 'config.patch', {'instance': INSTANCE, 'changes': [
                {'path': 'sortie_b.Scheduler.Enable', 'value': False}]})['ok'])
            self.assertEqual(self.runtime.automation.cancelled, ['sortie_b'])
            self.assertNotIn('sortie_b', self.runtime.automation.due)
            overview2 = self.call(ws, 'overview.get', {'instance': INSTANCE})['result']
            self.assertNotIn('sortie_b', [row['name'] for row in overview2['tasks']])

    def test_wrong_password_is_refused_and_rate_limited(self):
        with self.client.websocket_connect('/api/v1/ws') as ws:
            ws.receive_json()
            self.assertEqual(self.call(ws, 'instances.list')['error']['code'], 'UNAUTHORIZED')
            self.assertEqual(self.call(ws, 'auth.login', {'password': 'nope'})['error']['code'], 'UNAUTHORIZED')
            self.assertEqual(self.call(ws, 'auth.login', {'password': 'secret'})['error']['code'], 'RATE_LIMITED')

    def test_changed_access_code_applies_without_restart(self):
        self.runtime.access_code = 'secret'
        with self.client.websocket_connect('/api/v1/ws') as ws:
            self.login(ws)
            short = self.call(ws, 'settings.patch', {'values': {'WebUI.AccessCode': 'abc'}})
            self.assertEqual(short['error']['code'], 'INVALID_PARAMS')
            saved = self.call(ws, 'settings.patch', {'values': {'WebUI.AccessCode': 'new-secret'}})['result']
            self.assertEqual(saved['updated'], ['WebUI.AccessCode'])
            # The session that changed it stays logged in and gets the new HTTP key.
            self.assertEqual(self.call(ws, 'warship.httpKey')['result']['key'], 'new-secret')
        from module.config.config import Config
        self.assertEqual(Config(self.root).deploy()['WebUI']['AccessCode'], 'new-secret')
        with self.client.websocket_connect('/api/v1/ws') as ws:
            ws.receive_json()
            self.assertEqual(self.call(ws, 'auth.login', {'password': 'new-secret'})['ok'], True)
        with self.client.websocket_connect('/api/v1/ws') as ws:
            ws.receive_json()
            self.assertEqual(self.call(ws, 'auth.login', {'password': 'secret'})['error']['code'], 'UNAUTHORIZED')

    def test_azur_lane_only_methods_answer_not_found(self):
        with self.client.websocket_connect('/api/v1/ws') as ws:
            self.login(ws)
            self.assertEqual(self.call(ws, 'dock.report', {'instance': INSTANCE})['error']['code'], 'NOT_FOUND')
            self.assertEqual(self.call(ws, 'instances.create', {'name': 'x'})['error']['code'], 'UNSUPPORTED')
            self.assertEqual(self.call(ws, 'plugins.list')['result'], [])

    def test_logs_subscription_on_data_channel(self):
        self.runtime.store.event('原脚本 · tap 42,108')
        self.runtime.store.event('原生任务 · tap 42,108')
        self.runtime.store.event('原脚本 · 停止：需要人工处理')
        self.runtime.store.event('第一条')
        with self.client.websocket_connect('/api/v1/ws?channel=data') as ws:
            self.login(ws)
            reply = self.call(ws, 'events.subscribe', {'instance': INSTANCE, 'topics': ['logs']})
            self.assertTrue(reply['ok'])
            batch = ws.receive_json()
            self.assertEqual((batch['topic'], batch['data']['reset']), ('logs', True))
            self.assertEqual([row['level'] for row in batch['data']['entries'][-4:]],
                             ['DEBUG', 'DEBUG', 'WARNING', 'INFO'])
            self.assertRegex(batch['data']['entries'][-1]['text'], r'^INFO \d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2} │ 第一条$')
            self.runtime.store.event('第二条', 'warning')
            live = ws.receive_json()
            self.assertEqual((live['data']['reset'], live['data']['entries'][0]['level']), (False, 'WARNING'))
            wrong = self.call(ws, 'config.patch', {'instance': INSTANCE, 'changes': [
                {'path': 'campaign.Campaign.战役章节', 'value': 1}]})
            self.assertEqual(wrong['error']['code'], 'WRONG_CHANNEL')

    def test_overview_pushed_on_control_channel(self):
        with self.client.websocket_connect('/api/v1/ws?channel=control') as ws:
            self.login(ws)
            self.call(ws, 'events.subscribe', {'instance': INSTANCE, 'topics': ['instances', 'overview']})
            topics = {ws.receive_json()['topic'] for _ in range(2)}
            self.assertEqual(topics, {'instances', 'overview'})

    def test_warship_stats_rpc_endpoints_and_overview_resources(self):
        from module.stats.store import StatsStore
        stats = StatsStore(self.root)
        self.addCleanup(stats.close)
        self.runtime.stats = stats
        stats.record_snapshot(3200000, 3700000, 3400000, 3900000, 'approx', raw_texts=['3.2M', '3.7M', '3.4M', '3.9M'])
        stats.record_expedition(2, 1, 264, 309, 35, 35, great_success=True, item_id='ship_blueprint', item_count=1)

        with self.client.websocket_connect('/api/v1/ws?channel=data') as ws:
            self.login(ws)
            ov = self.call(ws, 'warship.stats.overview', {'instance': INSTANCE, 'days': 30})
            self.assertTrue(ov['ok'])
            self.assertEqual(ov['result']['latest']['fuel'], 3200000)
            self.assertEqual(ov['result']['today']['total'], 643)
            self.assertEqual(ov['result']['today']['items'], {'ship_blueprint': 1})

            ex = self.call(ws, 'warship.stats.expeditions', {'instance': INSTANCE, 'days': 30, 'limit': 10})
            self.assertTrue(ex['ok'])
            self.assertEqual(ex['result']['totalRecords'], 1)
            self.assertEqual(ex['result']['records'][0]['expeditionId'], '2-1')
            self.assertEqual(ex['result']['records'][0]['itemId'], 'ship_blueprint')
            self.assertEqual(ex['result']['records'][0]['itemCount'], 1)

            h24 = self.call(ws, 'warship.stats.expedition24h', {'instance': INSTANCE, 'mode': 'great', 'extra_bonus': 1})
            self.assertTrue(h24['ok'])
            self.assertEqual(h24['result']['actual24hSummary']['total'], 643)
            self.assertEqual(h24['result']['actual24hSummary']['items'], {'ship_blueprint': 1})
            self.assertEqual(len(h24['result']['hourly24']), 24)
            self.assertIn('activeExpeditions', h24['result'])
            self.assertGreaterEqual(len(h24['result']['theory24h']), 37)

        with self.client.websocket_connect('/api/v1/ws') as ws:
            self.login(ws)
            overview = self.call(ws, 'overview.get', {'instance': INSTANCE})['result']
            self.assertEqual([r['name'] for r in overview['resources']], ['Fuel', 'Ammo', 'Steel', 'Bauxite'])
            self.assertEqual(overview['resources'][0]['display'], '~3.2M')

            self.runtime.sample_exact_resources = lambda: {
                'fuel': 3306389, 'ammo': 3770196, 'steel': 3539236, 'bauxite': 3992941,
                'precision': 'exact', 'source': 'resource_detail',
            }
            refreshed = self.call(ws, 'warship.stats.refreshExact', {'instance': INSTANCE})
            self.assertTrue(refreshed['ok'])
            self.assertEqual(refreshed['result']['reading']['fuel'], 3306389)

            status = self.call(ws, 'updater.status')
            self.assertTrue(status['ok'])
            self.assertIn('frontendHash', status['result'])
            self.assertIn('hotReloadable', status['result'])

    def test_origin_normalization_and_forwarded_header_blocks_local_bypass(self):
        # IPv6 uppercase + default HTTP port matches Host header
        with self.client.websocket_connect(
            '/api/v1/ws',
            headers={'host': '[240E::1]:80', 'origin': 'http://[240e::1]'},
        ) as ws:
            session = ws.receive_json()
            self.assertEqual((session['topic'], session['data']['authRequired']), ('session', True))

        # Loopback with X-Forwarded-For must still require authentication
        with self.client.websocket_connect(
            '/api/v1/ws',
            headers={'host': '127.0.0.1:22680', 'origin': 'http://127.0.0.1:22680', 'x-forwarded-for': '203.0.113.5'},
        ) as ws:
            session = ws.receive_json()
            self.assertTrue(session['data']['authRequired'])


class SchemaShapeTest(unittest.TestCase):
    def test_every_field_has_a_frontend_type_and_text(self):
        data = alas_schema()
        for task, groups in data['args'].items():
            for group, fields in groups.items():
                self.assertIn('_info', data['translations'][group])
                for arg, field in fields.items():
                    self.assertIn(field['type'], ('checkbox', 'select', 'input', 'datetime', 'textarea'))
                    self.assertIn(arg, data['translations'][group])

    def test_field_conversion(self):
        self.assertEqual(convert_field({'type': 'number', 'value': 60, 'min': 1, 'max': 10080}),
                         {'type': 'input', 'valuetype': 'int', 'value': 60, 'validate': [1, 10080]})
        self.assertEqual(convert_field({'type': 'checkbox', 'value': False, 'display': 'readonly'})['display'], 'disabled')


if __name__ == '__main__':
    unittest.main()
