"""Web-triggered source updates after the current task completes."""
from copy import deepcopy
import hashlib
import os
from pathlib import Path
import subprocess
import sys
import threading

from deploy.git import Git
from deploy.webui_supervisor import SUPERVISED_ENV, UPDATE_EXIT_CODE
from module.config.config import Config
from module.logger import atomic_json, now
from module.version import VERSION


def frontend_fingerprint(root) -> str:
    """Return a short SHA-256 fingerprint of built frontend/dist/index.html."""
    try:
        data = (Path(root) / 'frontend' / 'dist' / 'index.html').read_bytes()
        return hashlib.sha256(data).hexdigest()[:16]
    except OSError:
        return ''


class Updater:
    def __init__(self, root, launch, busy, shutdown, event, quiesce=lambda value: None, stop_event=None,
                 on_commit_updated=None):
        self.root, self.launch = Path(root), launch
        self.launcher = None
        self.exit_code = 0
        self.busy, self.shutdown, self.event = busy, shutdown, event
        self.quiesce = quiesce
        self.stop_event = stop_event or threading.Event()
        self.on_commit_updated = on_commit_updated or (lambda sha: None)
        self.config = Config(root)
        self.status = {'state': 'idle', 'progress': '', 'error': '', 'latest': None, 'checked': ''}
        result_file = self.root / 'log' / 'update-result.json'
        if result_file.exists():
            import json
            result = json.loads(result_file.read_text(encoding='utf-8'))
            if not result.get('ok', True):
                self.status.update(state='error', error=result.get('error', '上次更新失败'))
        self.lock = threading.RLock()
        self.operation = threading.Lock()

    def save_settings(self, auto_check=None):
        with self.config.lock:
            value = self.config.deploy()
            if auto_check is not None:
                value['Update']['AutoCheck'] = bool(auto_check)
            self.config.save_deploy(value)
        return self.state()

    def state(self):
        with self.lock:
            deployment = self.config.deploy()
            return {'version': VERSION, 'branch': deployment['Git']['Branch'],
                    'auto_check': deployment['Update']['AutoCheck'], **deepcopy(self.status)}

    def check(self):
        if not self.operation.acquire(blocking=False):
            return self.state()
        try:
            with self.lock:
                if self.status['state'] in ('applying', 'waiting', 'restarting'):
                    return self.state()
                self.status.update(state='checking', error='')
            change = Git(self.root).inspect()
            latest = {'tag': change['target'][:10], 'version': change['target'],
                      'current': change['current'], 'commits': change['commits'],
                      'hot_reloadable': bool(change.get('hot_reloadable', False)),
                      'changed_files': list(change.get('changed_files') or []),
                      'notes': '\n'.join(f"{c['sha'][:8]} {c['date']} {c['subject']}" for c in change['commits'])}
            with self.lock:
                self.status.update(state='available' if change['commits'] else 'current',
                                   latest=latest, checked=now(), error='')
        except Exception as exc:
            with self.lock:
                self.status.update(state='error', error=str(exc)[:700], checked=now())
        finally:
            self.operation.release()
        return self.state()

    def install(self):
        with self.lock:
            if self.status['state'] != 'available':
                raise ValueError('请先检查可用更新')
            if not self.config.deploy()['Git']['AutoUpdate']:
                raise ValueError('deploy.yaml 中已关闭自动更新')
            latest = deepcopy(self.status['latest'] or {})
            target = latest.get('version')
            hot = bool(latest.get('hot_reloadable', False))
        if hot:
            Git(self.root).ensure_clean()
            with self.lock:
                if self.status['state'] != 'available':
                    raise ValueError('请先检查可用更新')
                self.status.update(state='applying', error='', progress='正在原地更新界面与文档（无需重启后台）')
            self.event('已请求原地热更新（仅界面/文档，无需重启后台）')
            threading.Thread(target=self._apply_hot_update, args=(target,), name='source-hot-update', daemon=True).start()
            return self.state()
        if (os.environ.get('AP_LAUNCHER_PID') or os.environ.get('ALAS_LAUNCHER_PID')) and os.environ.get(SUPERVISED_ENV) != '1':
            raise ValueError('请先重新启动后台一次，以启用网页直接更新')
        with self.lock:
            if self.status['state'] != 'available':
                raise ValueError('请先检查可用更新')
            Git(self.root).ensure_clean()
            self.status.update(state='waiting', error='', progress='等待当前任务结束')
        try:
            self.quiesce(True)
        except Exception:
            with self.lock:
                self.status['state'] = 'available'
            raise
        self.event('已请求源码更新，等待当前任务结束后重启')
        threading.Thread(target=self._wait_and_restart, name='source-update', daemon=True).start()
        return self.state()

    def _apply_hot_update(self, target):
        result_file = self.root / 'log' / 'update-result.json'
        try:
            with self.operation:
                git = Git(self.root)
                change = git.inspect()
                if change['target'] != target:
                    raise ValueError('远端提交已改变，请重新检查更新')
                if not change.get('hot_reloadable', False):
                    with self.lock:
                        self.status.update(
                            state='available',
                            progress='',
                            error='检测到后端代码变更，请重新点击更新以重启生效',
                            latest={
                                'tag': change['target'][:10],
                                'version': change['target'],
                                'current': change['current'],
                                'commits': change['commits'],
                                'hot_reloadable': False,
                                'changed_files': list(change.get('changed_files') or []),
                                'notes': '\n'.join(f"{c['sha'][:8]} {c['date']} {c['subject']}" for c in change['commits']),
                            },
                        )
                    self.event('检测到后端代码变更，需要重启服务才能生效', 'warning')
                    return
                git.apply(target)
                self.on_commit_updated(target)
                atomic_json(result_file, {'ok': True, 'mode': 'hot', 'target': target, 'time': now()})
                with self.lock:
                    self.status.update(
                        state='current',
                        progress='',
                        error='',
                        checked=now(),
                        latest={
                            'tag': target[:10],
                            'version': target,
                            'current': target,
                            'commits': [],
                            'notes': '',
                            'hot_reloadable': False,
                            'changed_files': [],
                        },
                    )
            self.event(f'已完成前端/文档原地更新 {target[:8]}（无需重启后台）')
        except Exception as exc:
            atomic_json(result_file, {'ok': False, 'mode': 'hot', 'time': now(), 'error': str(exc)})
            with self.lock:
                self.status.update(state='error', progress='', error=str(exc)[:700])
            self.event(f'原地热更新失败：{exc}', 'warning')

    def _wait_and_restart(self):
        try:
            while not self.stop_event.is_set():
                if not self.busy():
                    self._handover()
                    return
                self.stop_event.wait(0.25)
        except Exception as exc:
            self.quiesce(False)
            with self.lock:
                self.status.update(state='error', progress='', error=str(exc)[:700])
            self.event(f'更新启动失败：{exc}', 'warning')

    def _handover(self):
        arguments = self.root / 'log' / 'update-arguments.json'
        if os.environ.get(SUPERVISED_ENV) == '1':
            atomic_json(arguments, ['--webui-worker', *self.launch.get('argv', ['--no-browser'])])
            atomic_json(self.root / 'log' / 'update-request.json', {'target': self.status['latest']['version']})
            with self.lock:
                self.status.update(state='restarting', progress='正在后台安装更新并重启网页服务')
                self.exit_code = UPDATE_EXIT_CODE
            self.shutdown()
            return
        atomic_json(arguments, self.launch.get('argv', ['--no-browser']))
        command = [sys.executable, '-m', 'deploy.installer', '--root', str(self.root),
                   '--wait-pid', str(os.getpid()), '--restart', '--target',
                   self.status['latest']['version'], '--gui-args-file', str(arguments)]
        flags = getattr(subprocess, 'CREATE_NO_WINDOW', 0) | getattr(subprocess, 'CREATE_NEW_PROCESS_GROUP', 0)
        log = self.root / 'log' / 'installer.log'
        with log.open('ab') as stream:
            try:
                subprocess.Popen(command, cwd=self.root, close_fds=True, stdout=stream, stderr=stream,
                                 creationflags=flags | getattr(subprocess, 'CREATE_BREAKAWAY_FROM_JOB', 0))
            except OSError:
                subprocess.Popen(command, cwd=self.root, close_fds=True, stdout=stream, stderr=stream,
                                 creationflags=flags)
        with self.lock:
            self.status.update(state='restarting', progress='')
        self.shutdown()

    def auto_update(self):
        """One unattended round: check, then install once the current task ends (AutoUpdate on)."""
        if not self.config.deploy()['Update']['AutoCheck']:
            return
        state = self.check()
        if state['state'] != 'available' or not self.config.deploy()['Git']['AutoUpdate']:
            return
        try:
            self.install()
        except ValueError as exc:
            with self.lock:
                self.status.update(error=str(exc)[:700])
            self.event(f'发现新版本，但无法自动安装：{exc}', 'warning')
        except Exception as exc:  # A failed install must not stop later checks.
            self.event(f'自动更新失败：{exc}', 'warning')

    def start_auto_check(self, stop_event, interval=3600):
        def loop():
            while not stop_event.wait(15 if not self.status['checked'] else interval):
                self.auto_update()
        threading.Thread(target=loop, name='update-check', daemon=True).start()
