"""Daily files, log routing and fault records, without a live device."""
import base64
from datetime import datetime, timedelta
import logging
from pathlib import Path
from tempfile import TemporaryDirectory
import threading
import unittest
from unittest.mock import Mock, patch

from deploy import pip
from module.api.alas.service import INSTANCE, WarshipService
from module.file_log import DailyLogs, worker_logging
from module.logger import Store, hr
from module.runtime.runtime import Runtime


class FileLogTest(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.folder = self.root / 'log'
        self.store = Store(self.root)
        self.addCleanup(self.store.close)

    def read(self, name):
        return next(self.folder.glob(f'*_{name}.txt')).read_text(encoding='utf-8')

    def test_files_split_without_changing_stream(self):
        self.store.event(hr('远征', 0))
        self.store.event('[远征] tap 123,456', 'debug')
        self.store.webui_event('正在检查更新')
        self.store.event('远征未完成', 'warning')
        task = self.read('warship')
        self.assertRegex(task, r'^\d{4}-\d\d-\d\d \d\d:\d\d:\d\d\.\d{3} \| INFO \| ═+')
        self.assertIn('WARNING | 远征未完成', task)
        self.assertNotIn('tap', task)
        self.assertNotIn('更新', task)
        self.assertIn('DEBUG | [远征] tap 123,456', self.read('warship-debug'))
        self.assertIn('正在检查更新', self.read('webui'))
        self.assertEqual([e['level'] for e in self.store.events_after(0)[0]],
                         ['info', 'debug', 'info', 'warning'])

    def test_rollover_append_and_archive_only_own_files(self):
        start = datetime(2026, 1, 1, 23, 59, 59)
        logs = self.store.files
        logs.write('warship', '初始记录', moment=start)
        DailyLogs(self.root).write('warship', '重启后追加', moment=start)
        logs.write('webui', '网页服务', moment=start)
        for index in range(7):
            logs.write('warship', str(index), moment=start + timedelta(days=index, seconds=1))
        self.assertEqual(len(list(self.folder.glob('*_warship.txt'))), 7)
        backup = self.folder / 'bak' / '2026-01-01_warship.txt'
        self.assertIn('初始记录', backup.read_text(encoding='utf-8'))
        self.assertIn('重启后追加', backup.read_text(encoding='utf-8'))
        self.assertIn('网页服务', self.read('webui'))
        self.assertIn('00:00:00.000', (self.folder / '2026-01-02_warship.txt').read_text(encoding='utf-8'))

    def test_file_access_failure_keeps_event_stream(self):
        with patch.object(Path, 'open', side_effect=PermissionError('locked')), \
                self.assertLogs('warship.file_log', 'WARNING'):
            self.store.event('第一条')
        self.store.event('第二条')
        self.assertEqual([e['message'] for e in self.store.events_after(0)[0]], ['第一条', '第二条'])
        self.assertIn('第二条', self.read('warship'))

    def test_worker_routes_python_logs_and_redacts_sensitive_values(self):
        logger = logging.getLogger('warship')
        handlers, level = list(logger.handlers), logger.level
        with worker_logging(self.store.files):
            logging.getLogger('warship.ui').debug('click 123,456')
            logging.getLogger('warship.webui').error('请求失败 /#key=sample-value')
            logging.getLogger('uvicorn.error').info('服务已启动')
            self.store.webui_event('Authorization: Bearer sample-value')
            self.store.event('{"AccessCode": "sample-value"} https://user:sample-value@host/')
        self.assertEqual(handlers, logger.handlers)
        self.assertEqual(level, logger.level)
        self.assertIn('click 123,456', self.read('warship-debug'))
        self.assertIn('服务已启动', self.read('webui'))
        self.assertIn('请求失败', self.read('webui'))
        self.assertNotIn('sample-value', self.read('webui') + self.read('warship') + str(self.store.events()))

    def test_fault_text_uses_current_task_across_midnight_and_legacy_fallback(self):
        runtime = Mock(store=self.store, frame=None, lock=threading.RLock())
        runtime.state.return_value = {}
        before = datetime(2026, 1, 1, 23, 59, 59).astimezone()
        self.store.event('上一项任务')
        with patch('module.logger.datetime') as clock:
            clock.now.side_effect = [before, before + timedelta(seconds=2)]
            self.store.event(hr('出征方案 A', 0))
            self.store.event('操作详情', 'debug')
        fid = Runtime.save_fault(runtime, '画面无变化')
        path = self.folder / 'error' / fid / 'log.txt'
        text = path.read_text(encoding='utf-8')
        self.assertNotIn('上一项任务', text)
        self.assertIn('出征方案 A', text)
        self.assertIn('2026-01-02 00:00:01.000 | DEBUG | 操作详情', text)
        self.assertTrue(text.endswith('ERROR | 画面无变化\n'))
        service = WarshipService(runtime)
        self.assertEqual(service.error_detail(INSTANCE, fid)['log'], text)
        download = service.error_file(INSTANCE, fid, 'log.txt')
        self.assertEqual(base64.b64decode(download['content']), path.read_bytes())
        path.unlink()
        legacy = service.error_detail(INSTANCE, fid)['log']
        self.assertIn('原因：画面无变化', legacy)
        download = service.error_file(INSTANCE, fid, 'log.txt')
        self.assertEqual(base64.b64decode(download['content']).decode(), legacy)
        self.assertFalse(path.exists())

    def test_dependency_sync_failure_has_its_own_log(self):
        with patch('deploy.pip._sync', side_effect=RuntimeError('同步受阻')):
            with self.assertRaisesRegex(RuntimeError, '同步受阻'):
                pip.sync(self.root)
        self.assertIn('ERROR | 依赖同步失败：同步受阻', self.read('dependency-sync'))
        self.assertFalse(list(self.folder.glob('*_warship.txt')))

    def test_failed_worker_writes_launcher_marker_and_separate_diagnostics(self):
        import gui
        argv = ['gui.py', '--webui-worker', '--root', str(self.root), '--no-browser']
        with patch('sys.argv', argv), patch('gui.run_worker', side_effect=RuntimeError('端口已占用 token=sample-value')):
            with self.assertRaisesRegex(RuntimeError, '端口已占用'):
                gui.main()
        self.assertIn('[GUI] AzurPilot Web服务启动失败：端口已占用', self.read('gui'))
        detail = (self.folder / 'startup-error.txt').read_text(encoding='utf-8')
        self.assertIn('Traceback', detail)
        self.assertIn('RuntimeError: 端口已占用', self.read('webui'))
        self.assertNotIn('sample-value', detail + self.read('gui') + self.read('webui'))
