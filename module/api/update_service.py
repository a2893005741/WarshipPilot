"""Web-triggered source updates after the current task completes."""
from copy import deepcopy
import hashlib
import os
from pathlib import Path
import subprocess
import sys
import threading
import time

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
                 on_commit_updated=None, stop_task=None):
        self.root, self.launch = Path(root), launch
        self.launcher = None
        self.exit_code = 0
        self.busy, self.shutdown, self.event = busy, shutdown, event
        self.quiesce = quiesce
        self.stop_task = stop_task
        self.stop_event = stop_event or threading.Event()
        self.on_commit_updated = on_commit_updated or (lambda sha: None)
        self.config = Config(root)
        self.status = {'state': 'idle', 'progress': '', 'error': '', 'latest': None, 'checked': ''}
        self._cancel_wait = threading.Event()
        self._auto_pending = False
        self._auto_notice_version = ''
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

    def install(self, *, interrupt=True):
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
                self._auto_pending = False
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
            self._auto_pending = False
            self._cancel_wait.clear()
            self.status.update(
                state='waiting',
                error='',
                progress='正在暂停当前任务并准备更新' if interrupt else '等待当前任务结束',
            )
        try:
            self.quiesce(True)
            if interrupt:
                if self.stop_task is not None:
                    self.stop_task()
            elif self.busy():
                self.quiesce(False)
                with self.lock:
                    if self.status['state'] == 'waiting':
                        self.status.update(state='available', progress='')
                    self._auto_pending = True
                return self.state()
        except Exception:
            try:
                self.quiesce(False)
            except Exception:
                pass
            with self.lock:
                if self.status['state'] == 'waiting':
                    self.status.update(state='available', progress='')
            raise
        if interrupt:
            self.event('已请求源码更新，正在暂停当前任务并重启' if self.busy() else '已请求源码更新，准备重启')
        else:
            self.event('空闲时段触发自动更新，准备重启')
        threading.Thread(target=self._wait_and_restart, name='source-update', daemon=True).start()
        return self.state()

    def cancel(self):
        with self.lock:
            if self.status['state'] != 'waiting':
                raise ValueError('当前没有可取消的等待更新')
            self._cancel_wait.set()
            self.status.update(state='available', progress='', error='')
        self.quiesce(False)
        self.event('已取消等待更新，恢复正常调度')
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
            while not self.stop_event.is_set() and not self._cancel_wait.is_set():
                if not self.busy():
                    with self.lock:
                        if self.status['state'] != 'waiting' or self._cancel_wait.is_set():
                            return
                        self.status.update(state='restarting', progress='正在准备安装更新并重启服务')
                    self._handover()
                    return
                self.stop_event.wait(0.1)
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
        """One unattended round: check, then install if idle (or immediately for hot reload)."""
        if not self.config.deploy()['Update']['AutoCheck']:
            return
        state = self.check()
        if state['state'] != 'available' or not self.config.deploy()['Git']['AutoUpdate']:
            self._auto_pending = False
            return
        latest = state.get('latest') or {}
        hot = bool(latest.get('hot_reloadable', False))
        if not hot and self.busy():
            self._auto_pending = True
            version = str(latest.get('version') or '')
            if version != self._auto_notice_version:
                self._auto_notice_version = version
                self.event('发现新版本，当前有任务运行，将在空闲时自动更新（也可在「软件更新」手动立即更新）')
            return
        try:
            self.install(interrupt=False)
        except ValueError as exc:
            with self.lock:
                self.status.update(error=str(exc)[:700])
            self.event(f'发现新版本，但无法自动安装：{exc}', 'warning')
        except Exception as exc:  # A failed install must not stop later checks.
            self.event(f'自动更新失败：{exc}', 'warning')

    def try_deferred_auto_update(self):
        """Trigger a previously deferred backend auto-update once tasks become idle."""
        if not self._auto_pending or self.busy():
            return
        deployment = self.config.deploy()
        if not deployment['Update']['AutoCheck'] or not deployment['Git']['AutoUpdate']:
            self._auto_pending = False
            return
        with self.lock:
            if self.status['state'] != 'available':
                self._auto_pending = False
                return
        try:
            self.install(interrupt=False)
        except ValueError as exc:
            with self.lock:
                self.status.update(error=str(exc)[:700])
            self.event(f'发现新版本，但无法自动安装：{exc}', 'warning')
        except Exception as exc:
            self.event(f'自动更新失败：{exc}', 'warning')

    def start_auto_check(self, stop_event, interval=3600):
        def loop():
            next_check = time.monotonic() + (min(15, interval) if not self.status['checked'] else interval)
            while not stop_event.is_set():
                if time.monotonic() >= next_check:
                    self.auto_update()
                    next_check = time.monotonic() + interval
                elif self._auto_pending:
                    self.try_deferred_auto_update()
                wait = min(10, interval) if self._auto_pending else max(0.1, next_check - time.monotonic())
                stop_event.wait(wait)
        threading.Thread(target=loop, name='update-check', daemon=True).start()
