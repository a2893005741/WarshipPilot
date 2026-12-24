"""Exercise both task runners against a temporary log store, without a device."""
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock

from module.expedition.expedition import ExpeditionResult
from module.legacy.vm import identifier
from module.logger import Store
from module.runtime.controller import TaskController
from module.runtime.native import GatedDevice, NativeRun
from tests.test_scheduler import Runtime, configure


class TaskLogTest(unittest.TestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.runtime = Runtime(self.root)
        self.runtime.store = Store(self.root)
        self.addCleanup(self.runtime.store.close)
        self.runtime.resources = Path(__file__).resolve().parents[1]
        self.runtime.adb = Mock()
        self.runtime.emulator = Mock()
        self.runtime.frame = None
        self.runtime.io_lock = self.runtime.lock
        self.runtime.save_fault = Mock()
        self.controller = TaskController(self.runtime)

    def messages(self, level='info'):
        return [e['message'] for e in self.runtime.store.events_after(0)[0] if e['level'] == level]

    def test_sortie_progress_and_completion(self):
        configure(self.root, 'sortie', enabled=True, legacy={'章C': 5, '图C': 0, '出征舰队C': 1})
        c = self.controller
        c.scheduler = True
        c.start('sortie')
        c.page('出征准备')
        c.input('tap', (123, 456))
        c.input('swipe', (123, 456, 234, 567, 500))
        c.page('战斗中')
        c.vm.globals[identifier('战斗次数C')] = 1
        c.tick(None)
        c.tick(None)
        c.vm.sdk(10, '旧引擎变速接口使用游戏原速'.encode())
        for seconds in (10, 9):
            c.vm.sdk(10, f'有船在慢修，等待{seconds}秒'.encode())
        c.page('港区')
        c.vm.globals[identifier('战斗次数C')] = 3
        c.vm.globals[identifier('挂远征原因')] = ',今天500条捞完了,转远征,凌晨0点恢复'.encode()
        c.complete()
        lines = self.messages()
        self.assertEqual(len(lines), 9)
        self.assertRegex(lines[0], r'^═+\n +出征方案 C +\n═+$')
        self.assertEqual(lines[1:3], ['[关卡] 6-1', '[舰队] 第二舰队'])
        self.assertRegex(lines[3], '^─+ 第 1 战 ─+$')
        self.assertIn('等待修理完成', lines[4])
        self.assertRegex(lines[5], '^═+ 战斗结算 ═+$')
        self.assertIn('[统计] 战斗 3 次', lines[6])
        self.assertEqual(lines[7], '[结果] 今日已获得 500 艘舰船')
        self.assertIn('[调度器] 结束任务「出征方案 C」，下次检查', lines[8])
        self.assertNotRegex(''.join(lines), '原脚本|原生任务|Lua|旧引擎|123,456|当前页面|500条')
        self.assertIn('[出征方案 C] tap 123,456', self.messages('debug'))
        self.assertEqual(c.result['inputs'], 2)

    def test_expedition_manual_summary_and_rewards(self):
        c = self.controller
        run = NativeRun(self.runtime, 'expedition', {}, c.native_done)
        c.native = run
        c.result.update(task='expedition', settings={'enabled': False, 'interval_minutes': 30})
        GatedDevice(self.runtime, run).click(123, 456)
        run.result = ExpeditionResult(collected=1, redeployed=1, remaining=[100], chapters=[([100], 0)],
                                      rewards=[dict(fuel=20, ammo=0, steel=0, bauxite=0, greatSuccess=True)])
        c.native_done(run, 'completed')
        summary, rewards, countdown, end = self.messages()
        self.assertIn('已收取 1 次远征，继续派遣 1 次', summary)
        self.assertIn('[远征] 1 支舰队远征中', countdown)
        self.assertEqual(end, '[任务] 「远征」已结束')
        self.assertNotIn('下次检查', ''.join(self.messages()))
        self.assertIn('油 +20、大成功 1 次', rewards)
        self.assertNotIn('弹 +0', rewards)
        self.assertIn('[远征] tap 123,456', self.messages('debug'))
        self.assertNotIn('123,456', run.last_action)

    def test_scheduler_lists_ready_tasks_then_opens_first_task(self):
        configure(self.root, 'exercise', enabled=True, priority=1, legacy={'演习舰队': 1, '演习阵型': 0})
        configure(self.root, 'expedition', enabled=True, priority=2)
        self.controller.control('scheduler-start')
        self.controller.schedule()
        self.controller.schedule()
        lines = self.messages()
        self.assertEqual(lines[:3], ['[调度器] 已启动', '[待处理] 演习、远征', '[调度器] 开始任务「演习」'])
        self.assertIn('演习', lines[3])
        self.assertEqual(lines[4:], ['[舰队] 第二舰队', '[阵型] 单纵'])

    def test_failure_has_one_actionable_warning_per_attempt(self):
        c = self.controller
        c.scheduler = True
        c.result.update(task='campaign', name='战役')
        for _ in range(3):
            c.legacy_fault('原函数输入坐标越界：600,900')
        self.assertEqual(len(self.messages('warning')), 2)
        self.assertIn('10 分钟后重试', self.messages('warning')[0])
        self.assertEqual(len(self.messages('error')), 1)
        self.assertEqual(self.messages('error')[0].splitlines(), [
            '[错误] 「战役」执行失败（连续 3 次）', '原因：操作位置超出画面',
            '影响：调度器已停止', '建议：检查游戏是否为 1280×720 横屏',
        ])
        self.assertNotIn('600,900', self.messages('error')[0])
        self.assertIn('600,900', self.messages('debug')[0])
        self.assertEqual(self.runtime.save_fault.call_count, 3)
