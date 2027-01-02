"""Scheduler: priority, first run, due times persisted across restarts."""
from datetime import datetime, timedelta, timezone
import json
import tempfile
import threading
from pathlib import Path
import unittest

from module.runtime.controller import TaskController, next_run
from module.config.task_settings import TaskDraft, save_task
from module.config.config import Config


class Store:
    def __init__(self, root):
        self.root = root
        self.events = []

    def event(self, message, level='info'):
        self.events.append(message)


class Runtime:
    def __init__(self, root):
        self.store = Store(root)
        self.lock = threading.RLock()
        self.serial, self.status = '127.0.0.1:16416', 'live'
        self.auto_connect_enabled, self.next_connect = True, 0
        self.wake = threading.Event()


class Recording(TaskController):
    def __init__(self, runtime):
        super().__init__(runtime)
        self.started = []

    def start(self, task):
        self.started.append(task)


def configure(root, task, **values):
    save_task(root, task, TaskDraft(**values))


class SchedulerTest(unittest.TestCase):
    def setUp(self):
        self.root = Path(tempfile.mkdtemp())
        self.runtime = Runtime(self.root)

    def test_off_by_default_and_runs_highest_priority_first(self):
        configure(self.root, 'expedition', enabled=True, priority=2)
        configure(self.root, 'sortie', enabled=True, priority=1)
        c = Recording(self.runtime)
        c.schedule()
        self.assertEqual(c.started, [])
        c.scheduler = True
        c.schedule()
        self.assertEqual(c.started, ['sortie'])

    def test_disabled_and_not_due_tasks_wait(self):
        configure(self.root, 'expedition', enabled=True)
        c = Recording(self.runtime)
        c.scheduler = True
        c.due['expedition'] = (datetime.now(timezone.utc) + timedelta(minutes=5)).isoformat()
        c.schedule()
        self.assertEqual(c.started, [])
        c.due['expedition'] = (datetime.now(timezone.utc) - timedelta(seconds=1)).isoformat()
        c.schedule()
        self.assertEqual(c.started, ['expedition'])

    def test_due_times_survive_restart(self):
        c = Recording(self.runtime)
        c.due['expedition'] = '2030-01-01T00:00:00+00:00'
        c.save_due()
        again = Recording(self.runtime)
        self.assertEqual(again.due, {'expedition': '2030-01-01T00:00:00+00:00'})

    def test_pending_update_preserves_scheduler_and_defers_next_task(self):
        configure(self.root, 'expedition', enabled=True)
        c = Recording(self.runtime)
        c.scheduler = True
        c.update_pending = True
        c.save_due()
        c.schedule()
        self.assertEqual(c.started, [])
        self.assertTrue(Recording(self.runtime).scheduler)

    def test_corrupt_schedule_file_is_ignored(self):
        Config(self.root).save_section('Scheduler', {'NextRun': {'expedition': 'bad date'}})
        self.assertEqual(Recording(self.runtime).due, {})


class PersistenceTest(unittest.TestCase):
    def setUp(self):
        self.root = Path(tempfile.mkdtemp())
        self.runtime = Runtime(self.root)
        configure(self.root, 'expedition', enabled=True)

    def test_scheduler_switch_survives_restart(self):
        c = Recording(self.runtime)
        c.control('scheduler-start')
        self.assertTrue(Recording(self.runtime).scheduler)
        c.control('scheduler-stop')
        self.assertFalse(Recording(self.runtime).scheduler)

    def test_scheduler_start_checks_expedition_despite_saved_due_time(self):
        configure(self.root, 'expedition', enabled=True, start_time='23:59')
        configure(self.root, 'exercise', enabled=True)
        c = Recording(self.runtime)
        c.due = {'expedition': '2099-01-01T00:00:00+00:00', 'exercise': '2099-01-01T00:00:00+00:00'}
        c.save_due()
        c.control('scheduler-start')
        c.schedule()
        self.assertEqual(c.started, ['expedition'])
        self.assertEqual(c.due['exercise'], '2099-01-01T00:00:00+00:00')

    def test_waits_for_device_instead_of_failing(self):
        c = Recording(self.runtime)
        c.scheduler = True
        self.runtime.serial, self.runtime.status = '', 'idle'
        c.schedule()
        self.assertEqual(c.started, [])
        self.assertTrue(c.scheduler)

    def test_failure_retries_then_stops_after_three(self):
        c = Recording(self.runtime)
        c.scheduler = True
        c.task_failed('expedition', 'boom')
        self.assertTrue(c.scheduler)
        self.assertGreater(datetime.fromisoformat(c.due['expedition']), datetime.now(timezone.utc))
        c.task_failed('expedition', 'boom')
        c.task_failed('expedition', 'boom')
        self.assertFalse(c.scheduler)

    def test_cancel_task_clears_schedule_stops_active_run_and_stops_empty_scheduler(self):
        configure(self.root, 'sortie', enabled=True)
        c = Recording(self.runtime)
        c.scheduler = True
        c.due = {'expedition': '2030-01-01T00:00:00+00:00', 'sortie': '2030-01-01T01:00:00+00:00'}
        c.failures['sortie'] = 2
        c.save_due()
        c.vm = object()
        c.result.update(task='sortie', status='running')

        save_task(self.root, 'sortie', TaskDraft(enabled=False))
        c.cancel_task('sortie')
        self.assertIsNone(c.vm)
        self.assertEqual(c.result['status'], 'stopped')
        self.assertNotIn('sortie', c.due)
        self.assertNotIn('sortie', c.failures)
        self.assertEqual(Config(self.root).section('Tasks')['sortie']['Scheduler']['NextRun'], '')
        self.assertTrue(c.scheduler)

        stopped = []
        c.native = type('Run', (), {'stop': lambda self, msg: stopped.append(msg), 'paused': threading.Event()})()
        c.result.update(task='expedition', status='running')
        save_task(self.root, 'expedition', TaskDraft(enabled=False))
        c.cancel_task('expedition')
        self.assertEqual(len(stopped), 1)
        self.assertEqual(c.due, {})
        self.assertFalse(c.scheduler)
        self.assertFalse(Config(self.root).section('Scheduler')['Enable'])

    def test_disabling_task_while_finishing_prevents_rescheduling(self):
        configure(self.root, 'expedition', enabled=True)
        c = Recording(self.runtime)
        c.result.update(task='expedition', settings={'enabled': True, 'interval_minutes': 30})
        save_task(self.root, 'expedition', TaskDraft(enabled=False))
        fake_run = type('FakeRun', (), {
            'result': None, 'worker': None, 'page': '港区', 'inputs': 0, 'last_action': ''
        })()
        c.native = fake_run
        c.native_done(fake_run, 'completed')
        self.assertNotIn('expedition', c.due)


class NextRunTest(unittest.TestCase):
    """Expeditions return when the earliest fleet away is back."""
    now = datetime(2026, 11, 17, 0, 0, tzinfo=timezone.utc)

    def result(self, remaining, unreadable=0):
        from module.expedition.expedition import ExpeditionResult
        return ExpeditionResult(remaining=remaining, unreadable=unreadable)

    def test_earliest_countdown_wins_over_interval(self):
        due, reason = next_run(self.now, 60, self.result([3 * 3600 + 5, 2 * 3600]))
        self.assertEqual(due, self.now + timedelta(hours=2, seconds=30))
        self.assertIn('2:00:00', reason)

    def test_short_countdown_has_a_floor(self):
        due, _ = next_run(self.now, 60, self.result([0]))
        self.assertEqual(due, self.now + timedelta(minutes=1))

    def test_interval_when_nothing_was_read(self):
        for result in (self.result(None), self.result([]), self.result([], unreadable=1), object()):
            with self.subTest(result=result):
                self.assertEqual(next_run(self.now, 45, result)[0], self.now + timedelta(minutes=45))

    def test_unreadable_timer_caps_the_wait_at_the_interval(self):
        due, reason = next_run(self.now, 60, self.result([5 * 3600], unreadable=1))
        self.assertEqual(due, self.now + timedelta(minutes=60))
        self.assertIn('无法识别', reason)


class StartFaultHandlingTest(unittest.TestCase):
    def setUp(self):
        self.root = Path(tempfile.mkdtemp())
        self.runtime = Runtime(self.root)
        configure(self.root, 'expedition', enabled=True, priority=1)
        configure(self.root, 'reward', enabled=True, priority=2)

    def test_schedule_start_offline_triggers_device_fault_without_blaming_previous_task(self):
        c = TaskController(self.runtime)
        c.scheduler = True
        c.result.update(task='sortie_a', name='出征方案 A', status='fault')
        c.failures['sortie_a'] = 2
        c.due['expedition'] = (datetime.now(timezone.utc) - timedelta(seconds=1)).isoformat()

        def raise_offline(_task):
            raise RuntimeError('adb.exe: device offline')

        c.start = raise_offline
        c.schedule()
        self.assertEqual(self.runtime.status, 'fault')
        self.assertEqual(self.runtime.next_connect, 0)
        self.assertEqual(c.failures.get('sortie_a'), 2)
        self.assertNotIn('expedition', c.failures)
        self.assertTrue(c.scheduler)

    def test_schedule_start_foreground_error_attributes_to_starting_task(self):
        c = TaskController(self.runtime)
        c.scheduler = True
        c.result.update(task='sortie_a', name='出征方案 A', status='fault')
        c.failures['sortie_a'] = 2
        c.due['reward'] = (datetime.now(timezone.utc) - timedelta(seconds=1)).isoformat()
        c.due['expedition'] = (datetime.now(timezone.utc) + timedelta(minutes=30)).isoformat()

        def raise_fg(_task):
            raise RuntimeError('舰R不在前台，已停止输入')

        c.start = raise_fg
        c.schedule()
        self.assertEqual(c.result['task'], 'reward')
        self.assertEqual(c.failures.get('sortie_a'), 2)
        self.assertEqual(c.failures.get('reward'), 1)
        self.assertTrue(c.scheduler)

    def test_legacy_fault_on_transport_closed_marks_device_fault(self):
        c = TaskController(self.runtime)
        c.scheduler = True
        c.result.update(task='sortie_a', name='出征方案 A', status='running')
        self.runtime.save_fault = lambda _reason: None
        c.legacy_fault('error: closed')
        self.assertEqual(self.runtime.status, 'fault')
        self.assertEqual(self.runtime.next_connect, 0)
        self.assertEqual(c.failures.get('sortie_a'), 1)


if __name__ == '__main__':
    unittest.main()
