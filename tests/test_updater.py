"""Git updates tested against a real local bare remote, without GitHub."""
import json
import os
from pathlib import Path
import subprocess
import tempfile
import threading
import time
import unittest
from unittest.mock import Mock, patch

from deploy.git import Git, is_hot_reloadable_paths
from module.api.alas.service import WarshipService
from module.config.config import Config
from module.config.task_settings import TaskDraft, save_task
from module.runtime.native import NativeRun
from module.runtime.runtime import Runtime
from module.api.update_service import Updater, frontend_fingerprint


def git(root,*args):
    return subprocess.check_output(['git','-C',str(root),*args],stderr=subprocess.STDOUT,text=True,encoding='utf-8').strip()


class UpdateTest(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.base=Path(self.tmp.name)
        self.remote=self.base/'remote.git'
        subprocess.run(['git','init','--bare',str(self.remote)],check=True,capture_output=True)
        self.author=self.base/'author'
        subprocess.run(['git','clone',str(self.remote),str(self.author)],check=True,capture_output=True)
        git(self.author,'config','user.email','test@example.invalid')
        git(self.author,'config','user.name','Test')
        git(self.author,'switch','-c','main')
        (self.author/'.gitignore').write_text('config/deploy.yaml\nconfig/warship.json\nlog/\n',encoding='utf-8')
        self.push('initial')
        self.live=self.base/'live'
        subprocess.run(['git','clone','-b','main',str(self.remote),str(self.live)],check=True,capture_output=True)
        Config(self.live).ensure()
        self.stop=threading.Event()
        self.addCleanup(self.stop.set)
        self.busy=True
        self.quiesced=[]
        self.u=Updater(self.live,{},lambda:self.busy,lambda:None,lambda *a:None,
                       self.quiesced.append,self.stop)

    def push(self,message):
        (self.author/'code.txt').write_text(message,encoding='utf-8')
        git(self.author,'add','.')
        git(self.author,'commit','-m',message)
        git(self.author,'push','origin','main')

    def test_lists_and_applies_commit_without_touching_config(self):
        before=Config(self.live).deploy_file.read_bytes()
        self.push('new behavior')
        state=self.u.check()
        self.assertEqual(state['state'],'available')
        self.assertEqual(state['latest']['commits'][0]['subject'],'new behavior')
        Git(self.live).apply(state['latest']['version'])
        self.assertEqual((self.live/'code.txt').read_text(),'new behavior')
        self.assertEqual(Config(self.live).deploy_file.read_bytes(),before)
        self.assertEqual(self.u.check()['state'],'current')

    def test_dirty_files_block_reset(self):
        self.push('new')
        (self.live/'code.txt').write_text('local edit')
        with self.assertRaisesRegex(ValueError,'未提交'):
            Git(self.live).apply()
        self.assertEqual((self.live/'code.txt').read_text(),'local edit')

    def test_untracked_program_file_blocks_reset(self):
        (self.live/'user-script.py').write_text('mine')
        with self.assertRaises(ValueError):
            Git(self.live).apply()

    def test_divergence_is_not_overwritten(self):
        git(self.live,'config','user.email','test@example.invalid')
        git(self.live,'config','user.name','Test')
        (self.live/'code.txt').write_text('local commit')
        git(self.live,'commit','-am','local commit')
        self.push('remote commit')
        self.assertEqual(self.u.check()['state'],'error')
        self.assertIn('分叉',self.u.state()['error'])

    def test_waits_for_task_and_hands_over_once(self):
        self.push('new')
        self.u.check()
        done=threading.Event()
        with patch.object(self.u,'_handover',side_effect=done.set) as handover:
            self.u.install()
            self.assertEqual(self.quiesced,[True])
            self.assertFalse(done.wait(.35))
            self.busy=False
            self.assertTrue(done.wait(3))
            handover.assert_called_once()

    def test_changed_target_requires_recheck(self):
        self.push('one')
        target=self.u.check()['latest']['version']
        self.push('two')
        with self.assertRaisesRegex(ValueError,'改变'):
            Git(self.live).apply(target)
        self.assertEqual((self.live/'code.txt').read_text(),'initial')

    def test_mirror_fetch(self):
        deployment=Config(self.live).deploy()
        deployment['Git']['Repository']=str(self.remote)
        Config(self.live).save_deploy(deployment)
        git(self.live,'remote','set-url','origin',str(self.base/'unreachable.git'))
        self.push('mirror works')
        self.assertEqual(self.u.check()['state'],'available')

    def test_failed_dependencies_restore_previous_commit(self):
        from deploy.installer import install
        previous = git(self.live, 'rev-parse', 'HEAD')
        self.push('requires new dependencies')
        with patch('deploy.installer.pip.sync', side_effect=[RuntimeError('dependency failed'), True]):
            with self.assertRaisesRegex(RuntimeError, 'dependency failed'):
                install(self.live)
        self.assertEqual(git(self.live, 'rev-parse', 'HEAD'), previous)
        self.assertEqual((self.live/'code.txt').read_text(), 'initial')

    def test_handover_failure_releases_task_gate(self):
        self.push('new')
        self.u.check()
        self.u.quiesce=lambda value:self.quiesced.append(value)
        self.busy=False
        with patch.object(self.u,'_handover',side_effect=OSError('test failure')):
            self.u.status['state']='waiting'
            self.u._wait_and_restart()
        self.assertEqual(self.quiesced,[False])
        self.assertEqual(self.u.state()['state'],'error')

    def test_auto_update_installs_new_version_when_idle(self):
        self.busy=False
        self.push('new')
        with patch.object(self.u,'install') as install:
            self.u.auto_update()
        install.assert_called_once_with(interrupt=False)

    def test_manual_install_stops_running_task_and_hands_over(self):
        self.push_file('module/sample.py', 'x = 1', 'backend change')
        stopped = []
        updater = Updater(
            self.live, {}, lambda: self.busy, lambda: None, lambda *a: None,
            self.quiesced.append, self.stop,
            stop_task=lambda: (stopped.append(True), setattr(self, 'busy', False)),
        )
        updater.check()
        done = threading.Event()
        with patch.object(updater, '_handover', side_effect=done.set) as handover:
            updater.install()
            self.assertEqual(self.quiesced, [True])
            self.assertEqual(stopped, [True])
            self.assertTrue(done.wait(3))
            handover.assert_called_once()

    def test_manual_install_pauses_real_lua_and_native_tasks_preserving_scheduler(self):
        self.push_file('module/sample.py', 'x = 1', 'backend change')
        with patch.object(Runtime, '_loop', return_value=None):
            r = Runtime(self.live, Path(__file__).resolve().parents[1])
            r.thread.join()
        self.addCleanup(r.close)
        save_task(self.live, 'sortie_a', TaskDraft(enabled=True, priority=1))
        r.automation.control('scheduler-start')
        r.automation.due['sortie_a'] = '2026-01-01T00:00:00+00:00'
        r.automation.save_due()

        def quiesce(value):
            with r.lock:
                r.automation.update_pending = value
                r.automation.save_due()
            r.wake.set()

        def stop_task(reason='正在应用更新，已暂停当前任务，更新完成后自动恢复调度'):
            with r.lock:
                if r.automation.busy:
                    r.automation.stop(reason)
            r.wake.set()

        updater = Updater(
            self.live, {}, lambda: r.automation.busy or r.benchmark['running'],
            lambda: None, r.store.webui_event, quiesce, r.stop_event, stop_task=stop_task,
        )
        r.updater = updater
        updater.check()
        service = WarshipService(r)

        # Case 1: Lua task active -> immediately released, scheduler flag preserved
        r.automation.vm = object()
        r.automation.result.update(task='sortie_a', status='running')
        done = threading.Event()
        with patch.object(updater, '_handover', side_effect=done.set) as handover:
            res = updater.install()
            self.assertIn(res['state'], ('waiting', 'restarting'))
            self.assertTrue(done.wait(3))
            handover.assert_called_once()
        self.assertFalse(r.automation.busy)
        self.assertTrue(r.automation.scheduler)
        self.assertTrue(Config(self.live).section('Scheduler')['Enable'])

        # Reset updater state for Case 2: Native task active -> wait/cancel & finish
        updater.status['state'] = 'available'
        r.automation.update_pending = False
        run = NativeRun(r, 'expedition', {}, r.automation.native_done)
        r.automation.native = run
        r.automation.result.update(task='expedition', status='running')
        done2 = threading.Event()
        with patch.object(updater, '_handover', side_effect=done2.set):
            updater.install()
            self.assertTrue(run.stopped.is_set())
            self.assertTrue(service.update_status()['canCancel'])
            r.automation.native_done(run, 'stopped')
            self.assertTrue(done2.wait(3))
        self.assertTrue(Config(self.live).section('Scheduler')['Enable'])

    def test_cancel_waiting_update_releases_gate_and_blocks_handover(self):
        self.push_file('module/sample.py', 'x = 1', 'backend change')
        self.u.check()
        done = threading.Event()
        with patch.object(self.u, '_handover', side_effect=done.set) as handover:
            self.u.install()
            self.assertEqual(self.u.state()['state'], 'waiting')
            res = self.u.cancel()
            self.assertEqual(res['state'], 'available')
            self.assertEqual(self.quiesced, [True, False])
            self.busy = False
            self.assertFalse(done.wait(0.25))
            handover.assert_not_called()
        with self.assertRaisesRegex(ValueError, '没有可取消'):
            self.u.cancel()

    def test_auto_update_defers_while_busy_then_runs_when_idle_and_allows_hot_reload(self):
        # Backend change while busy -> defer without calling install/stop_task
        self.push_file('module/sample.py', 'x = 1', 'backend change')
        stopped = []
        self.u.stop_task = lambda: stopped.append(True)
        self.busy = True
        self.u.auto_update()
        self.assertEqual(self.u.state()['state'], 'available')
        self.assertTrue(self.u._auto_pending)
        self.assertEqual(stopped, [])

        # Still busy -> deferred check stays idle
        self.u.try_deferred_auto_update()
        self.assertEqual(self.u.state()['state'], 'available')

        # Becomes idle -> deferred update starts with interrupt=False
        self.busy = False
        done = threading.Event()
        with patch.object(self.u, '_handover', side_effect=done.set) as handover:
            self.u.try_deferred_auto_update()
            self.assertTrue(done.wait(3))
            handover.assert_called_once()
        self.assertEqual(stopped, [])

        # Race guard: install(interrupt=False) rolls back if busy flips True
        self.push_file('module/sample2.py', 'x = 2', 'backend change 2')
        race_quiesced = []
        race_busy = [False]

        def race_quiesce(v):
            race_quiesced.append(v)
            if v:
                race_busy[0] = True

        race_u = Updater(self.live, {}, lambda: race_busy[0], lambda: None, lambda *a: None,
                         race_quiesce, self.stop)
        race_u.check()
        res = race_u.install(interrupt=False)
        self.assertEqual(res['state'], 'available')
        self.assertEqual(race_quiesced, [True, False])
        self.assertTrue(race_u._auto_pending)

        # Hot reload while busy -> applies directly without interrupting task
        Git(self.live).apply()
        self.push_file('frontend/dist/index.html', '<html>v1</html>', 'frontend only')
        hot_u = Updater(self.live, {}, lambda: True, lambda: None, lambda *a: None,
                        self.quiesced.append, self.stop, stop_task=lambda: stopped.append('hot'))
        hot_u.auto_update()
        deadline = time.monotonic() + 5
        while hot_u.state()['state'] == 'applying' and time.monotonic() < deadline:
            time.sleep(0.02)
        self.assertEqual(hot_u.state()['state'], 'current')
        self.assertEqual(stopped, [])

    def test_auto_update_respects_switches_and_current_version(self):
        with patch.object(self.u,'install') as install:
            self.u.auto_update()  # already current
            self.push('new')
            for section,key in (('Git','AutoUpdate'),('Update','AutoCheck')):
                deployment=Config(self.live).deploy()
                deployment[section][key]=False
                Config(self.live).save_deploy(deployment)
                self.u.auto_update()
        install.assert_not_called()

    def push_file(self, rel_path, content, message):
        target = self.author / rel_path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(content, encoding='utf-8')
        git(self.author, 'add', '.')
        git(self.author, 'commit', '-m', message)
        git(self.author, 'push', 'origin', 'main')

    def test_hot_reload_path_whitelist(self):
        self.assertTrue(is_hot_reloadable_paths(['frontend/dist/index.html', 'README.md', 'docs/note.md']))
        self.assertFalse(is_hot_reloadable_paths([]))
        self.assertFalse(is_hot_reloadable_paths(['frontend/dist/index.html', 'module/api/app.py']))
        self.assertFalse(is_hot_reloadable_paths(['uv.lock']))

    def test_hot_update_applies_frontend_only_without_restart(self):
        self.push_file('frontend/dist/index.html', '<html>v1</html>', 'build v1')
        Git(self.live).apply()
        before_hash = frontend_fingerprint(self.live)
        self.push_file('frontend/dist/index.html', '<html>v2</html>', 'build v2')
        self.push_file('README.md', 'docs v2', 'docs v2')

        updated_commits = []
        updater = Updater(
            self.live, {}, lambda: True, lambda: None, lambda *a: None,
            self.quiesced.append, self.stop, on_commit_updated=updated_commits.append,
        )
        state = updater.check()
        self.assertEqual(state['state'], 'available')
        self.assertTrue(state['latest']['hot_reloadable'])

        with patch.dict(os.environ, {'AP_LAUNCHER_PID': '123', 'WARSHIP_WEBUI_SUPERVISED': ''}), \
                patch.object(updater, '_handover') as handover:
            res = updater.install()
            self.assertEqual(res['state'], 'applying')
            deadline = time.monotonic() + 5
            while updater.state()['state'] == 'applying' and time.monotonic() < deadline:
                time.sleep(0.02)

        handover.assert_not_called()
        self.assertEqual(self.quiesced, [])
        self.assertEqual(updater.state()['state'], 'current')
        self.assertEqual((self.live / 'frontend' / 'dist' / 'index.html').read_text(encoding='utf-8'), '<html>v2</html>')
        self.assertNotEqual(frontend_fingerprint(self.live), before_hash)
        self.assertEqual(updated_commits, [state['latest']['version']])
        result = json.loads((self.live / 'log' / 'update-result.json').read_text(encoding='utf-8'))
        self.assertTrue(result['ok'])
        self.assertEqual(result['mode'], 'hot')

    def test_backend_change_requires_worker_restart(self):
        self.push_file('module/sample.py', 'x = 1', 'backend change')
        state = self.u.check()
        self.assertFalse(state['latest']['hot_reloadable'])
        done = threading.Event()
        with patch.object(self.u, '_handover', side_effect=done.set) as handover:
            self.u.install()
            self.assertEqual(self.quiesced, [True])
            self.busy = False
            self.assertTrue(done.wait(3))
            handover.assert_called_once()

    def test_hot_update_rejects_when_remote_adds_backend_change(self):
        self.push_file('frontend/dist/index.html', '<html>v1</html>', 'build v1')
        Git(self.live).apply()
        self.push_file('frontend/dist/index.html', '<html>v2</html>', 'build v2')
        checked = self.u.check()
        target = checked['latest']['version']
        # Before applying, remote receives a backend commit
        self.push_file('module/new_api.py', 'y = 2', 'backend change')
        self.u.status['state'] = 'applying'
        self.u._apply_hot_update(target)
        self.assertEqual(self.u.state()['state'], 'error')
        self.assertIn('改变', self.u.state()['error'])
        self.assertEqual((self.live / 'frontend' / 'dist' / 'index.html').read_text(encoding='utf-8'), '<html>v1</html>')

if __name__=='__main__':
    unittest.main()
