"""Single input owner: native Python tasks in a worker thread, original Lua tasks
inside the acquisition thread (sortie, until it is rewritten natively)."""
from collections import deque
from copy import deepcopy
from datetime import datetime, timezone, timedelta
import re
import subprocess
import time
import uuid

from module.legacy.vm import LegacyHalt, LegacyVM, SORTIE_PLANS, identifier, text
from module.runtime.native import NATIVE_TASKS, NativeRun
from module.runtime.task_log import NAMES, failure_details, task_details, task_end, task_failure, wait_message
from module.logger import atomic_json, attr, hr, now
from module.config.task_settings import read_tasks
from module.config.config import Config

SUPPORTED = ('expedition', 'sortie_a', 'sortie_b', 'sortie', 'campaign', 'exercise', 'reward', 'decisive')
SOURCES = {'expedition': 'native', 'sortie_a': 'original_lua_functions', 'sortie_b': 'original_lua_functions',
           'sortie': 'original_lua_functions', 'campaign': 'original_lua_functions',
           'exercise': 'original_lua_functions', 'reward': 'original_lua_functions',
           'decisive': 'original_lua_functions', 'restart': 'native'}
MAX_TASK_FAILURES = 3
MAX_GAME_RESTARTS = 2
DECISIVE_REASONS = {'limit': '今日决战次数已打完', 'tickets': '决战票已用完'}
BURST = 0.4  # seconds: the original taps a button 5 times with 100 ms waits
CAMPAIGN_BATH = timedelta(milliseconds=900000)  # original: 战役泡澡时间戳 + 900000
EXPEDITION_MARGIN = timedelta(seconds=30)  # let the game flag the expedition finished
EXPEDITION_MIN = timedelta(minutes=1)


MODES = {'full': '全部章节重新读取', 'partial': '只补读本轮收取的章节，其余沿用记录',
         'memory': '没有远征完成，沿用记录'}


def _is_transport_error(error) -> bool:
    """判断异常或报错信息是否属于 ADB 传输断开或设备离线。"""
    if isinstance(error, subprocess.TimeoutExpired):
        return True
    msg = str(error).strip().lower()
    if msg == 'closed':
        return True
    if any(token in msg for token in (
        'error: closed',
        'device offline',
        'no devices/emulators found',
        'cannot connect',
        'protocol fault',
        'adb 执行失败',
    )):
        return True
    return bool(re.search(r'device\s+.*\s+not found', msg))


def _is_non_restartable_error(error) -> bool:
    """判断异常是否属于不可通过重启游戏恢复的故障（分辨率、人工接管或环境占用）。"""
    msg = str(error)
    return any(token in msg for token in (
        'ScreenSizeError',
        '分辨率设为 1280×720',
        '仅支持1280×720',
        '画布',
        '坐标越界',
        'EmulatorNotRunningError',
        'RequestHumanTakeover',
        '旧脚本或提取工具仍在运行',
        '没有安装战舰少女R',
        '设备上没有安装',
    ))


def clock(seconds):
    return f'{seconds // 3600}:{seconds // 60 % 60:02d}:{seconds % 60:02d}'


def chapter_summary(chapters):
    """'1 - · 2 0:30:12 · 3 0:35:53, ?1' for the chapters walked, first to last."""
    parts = []
    for index, (seconds, unreadable) in enumerate(chapters, 1):
        values = [clock(s) for s in seconds] + (['?%d' % unreadable] if unreadable else [])
        parts.append(f'{index} ' + (', '.join(values) or '-'))
    return ' · '.join(parts)


def _parse_limit(value, default):
    """Parse original numeric text controls safely, falling back to default."""
    try:
        return int(float(str(value).strip()))
    except (TypeError, ValueError):
        return default


def next_daily(current, start_time):
    """The next local start_time (HH:MM) strictly after `current`."""
    local = current.astimezone()
    hour, minute = (int(v) for v in start_time.split(':'))
    candidate = local.replace(hour=hour, minute=minute, second=0, microsecond=0)
    if candidate <= local:
        candidate += timedelta(days=1)
    return candidate.astimezone(timezone.utc)


def legacy_next_run(task, current, settings, state, elapsed_ms):
    """(next run, reason) after an original Lua task returned at 港区.

    打战役 leaves its own state: 打战役时间戳 set = the day's attempts are used
    up ("凌晨0点后将再次检查"); 战役泡澡时间戳 set = ships are bathing and the
    original retries 900000 ms after that stamp. Both stamps are on the VM's
    millisecond clock, `elapsed_ms` is that clock now.
    """
    interval = timedelta(minutes=settings['interval_minutes'])
    if task == 'exercise' and state.get('演习完成'):
        local = current.astimezone()
        refreshes = [local.replace(hour=hour, minute=0, second=0, microsecond=0)
                     + timedelta(days=day) for day in (0, 1) for hour in (0, 12, 18)]
        due = min(moment for moment in refreshes if moment > local)
        return due.astimezone(timezone.utc), '本轮演习已完成，等待对手刷新'
    if task == 'decisive':
        end = state.get('决战结束')
        if end in DECISIVE_REASONS:
            return next_daily(current, settings['start_time']), DECISIVE_REASONS[end]
        if end == 'dock_full':
            return current + interval, '船坞已满，请清理船坞'
        return current + interval, '本轮提前结束'
    if task in SORTIE_PLANS:
        end = state.get('出征结束')
        if end == 'ship_limit_500':
            return next_daily(current, settings['start_time']), '今日已获得 500 艘舰船'
        if end == 'pants_full':
            return next_daily(current, settings['start_time']), '战利品已捞满或当前没有活动'
        if end == 'new_ship':
            return next_daily(current, settings['start_time']), '获得新船，已回港'
        if end == 'dock_full':
            return current + interval, '船坞已满，请清理船坞'
        if end == 'ship_ready_stop':
            return current + interval, '舰船已满级或正在修理，已回港'
        if end == 'battle_limit':
            return current + interval, '已达通用战斗次数限制'
        if end == 'repair_limit':
            return current + interval, '快修用量已达上限'
        return current + interval, f'间隔 {settings["interval_minutes"]} 分钟'
    if task == 'campaign':
        if state.get('打战役时间戳'):
            return next_daily(current, settings['start_time']), '今日战役次数已用完'
        if state.get('战役泡澡时间戳'):
            wait = timedelta(milliseconds=state['战役泡澡时间戳']) + CAMPAIGN_BATH - timedelta(milliseconds=elapsed_ms)
            return current + max(wait, timedelta(minutes=1)), '等待舰船修理完成'
        return current + interval, '本轮提前结束'
    return current + interval, '奖励检查完成' if task == 'reward' else f'间隔 {settings["interval_minutes"]} 分钟'


def next_run(current, interval_minutes, result):
    """(next run time, reason). Expeditions come back when the earliest fleet
    away returns, as read from the game's own countdowns; the configured
    interval is only a fallback when nothing was read."""
    fallback = current + timedelta(minutes=interval_minutes)
    remaining = getattr(result, 'remaining', None)
    unreadable = getattr(result, 'unreadable', 0)
    if remaining is None:
        return fallback, '未读取到远征倒计时'
    if not remaining:
        if unreadable:
            return fallback, f'{unreadable} 个远征倒计时无法识别'
        return fallback, '没有进行中的远征'
    earliest = min(remaining)
    due = current + max(timedelta(seconds=earliest) + EXPEDITION_MARGIN, EXPEDITION_MIN)
    reason = (f'{len(remaining)} 支舰队远征中，最早 '
              f'{earliest // 3600}:{earliest // 60 % 60:02d}:{earliest % 60:02d} 后结束')
    if unreadable and fallback < due:
        return fallback, reason + f'，另有 {unreadable} 个倒计时无法识别'
    return due, reason


class TaskController:
    def __init__(self, runtime):
        self.runtime = runtime
        self.vm = None
        self.native = None
        self.scheduler = False
        self.update_pending = False
        self.failures = {}
        self.game_restarts = 0
        self.pending_restart = None
        self.restarting_task = ''
        self.due = self.load_due()
        self.delay_until = 0.
        self.first_resume = True
        self.needs_frame = True
        self.touch = None
        self.clicks = deque(maxlen=50)
        self.last_wait = ''
        self.page_time = time.monotonic()
        self.result = {'status': 'idle', 'task': '', 'name': '', 'page': '', 'action': '',
                       'inputs': 0, 'collected': 0, 'battles': 0, 'error': '', 'id': '', 'started': ''}

    def state(self):
        task = self.result.get('task', '')
        plan = SORTIE_PLANS[task]['plan_id'] if task in SORTIE_PLANS else task
        return deepcopy(self.result) | {'scheduler': self.scheduler, 'supported': list(SUPPORTED),
                                      'enabled': sum(v['enabled'] for k,v in read_tasks(self.runtime.store.root).items() if k in SUPPORTED),
                                      'due': dict(self.due), 'source': SOURCES.get(task, ''),
                                      'plan': plan,
                                      'running': self.busy}

    @property
    def busy(self):
        return self.vm is not None or self.native is not None

    def event(self, message):
        self.runtime.store.event(attr('调度器', message.removeprefix('调度器')))

    def task_event(self, message, level='info'):
        name = NAMES.get(self.result['task'], '任务')
        self.runtime.store.event(attr(name, message), level)

    def log_start(self, details):
        self.runtime.store.event(hr(self.result['name'], 0))
        for name, value in details.items():
            self.runtime.store.event(attr(name, value))

    def log_end(self, due, disabled):
        scheduled = self.scheduler and self.result['settings'].get('enabled')
        self.runtime.store.event(task_end(self.result['task'], due, disabled, scheduled))

    def vm_log(self, message):
        self.task_event(message, 'debug')
        wait = wait_message(message)
        if wait and wait != self.last_wait:
            self.last_wait = wait
            self.result['action'] = wait
            self.runtime.store.event(attr('等待', wait))
        elif message.startswith('已保存截图：'):
            self.task_event('已保存捞船截图')

    def progress(self):
        # An original wait that stays on one page by design (决战慢修等待).
        self.page_time = time.monotonic()

    def page(self, value):
        if value != self.result['page']:
            self.result['page'] = value
            self.page_time = time.monotonic()
            self.clicks.clear()
            self.last_wait = ''
            self.result['action'] = '正在处理' + value
            self.task_event('当前页面：' + value, 'debug')
            if value == '战斗中' and self.result['task'] not in SORTIE_PLANS:
                self.runtime.store.event(hr('正在战斗', 2))
            elif value == '捞到船':
                self.runtime.store.event(hr('获得舰船'))
            elif value == '决战换票':
                self.runtime.store.event(hr('兑换决战票'))
            if value == '继续远征确认':
                self.result['collected'] += 1
            if self.result.get('settings',{}).get('save_screenshots') and self.runtime.frame:
                folder=self.runtime.store.root/'screenshots'/'runs'/self.result['id']
                folder.mkdir(parents=True,exist_ok=True)
                (folder/f"{int(time.time()*1000)}.png").write_bytes(self.runtime.frame['png'])

    def start(self, task):
        if self.update_pending:
            raise ValueError('正在等待更新，暂不启动新任务')
        if self.busy:
            raise ValueError('已有任务持有当前设备，请先停止或等待完成')
        if task not in SUPPORTED:
            raise ValueError('目前接入远征、战役、演习、任务奖励、决战和方案A/B/C出征，其他任务尚未适配')
        if not self.runtime.serial or self.runtime.status != 'live':
            raise ValueError('请先连接舰R并恢复实时画面')
        self.runtime.adb.ensure_input_ready(self.runtime.serial)
        tasks = read_tasks(self.runtime.store.root)
        settings = tasks[task]
        if task in NATIVE_TASKS:
            return self.start_native(task, settings)
        if task == 'decisive' or task in SORTIE_PLANS:
            settings = settings | {'general_legacy': tasks['general']['legacy']}
        vm = LegacyVM(self.runtime.resources, self.runtime.store.root, task, settings, self.vm_log, self.page,
                      progress=self.progress)
        self.last_wait = ''
        details = task_details(task, vm.config)
        self.result = {'status': 'running', 'task': task, 'name': NAMES[task], 'page': '',
                       'action': '，'.join(details.values()) or '开始执行',
                       'inputs': 0, 'collected': 0, 'battles': 0, 'error': '',
                       'id': uuid.uuid4().hex, 'started': now(), 'settings': settings}
        self.vm = vm
        self.first_resume = True
        self.needs_frame = True
        self.delay_until = 0
        self.touch = None
        self.clicks.clear()
        self.page_time = time.monotonic()
        self.log_start(details)
        self.persist()

    def start_native(self, task, settings):
        if self.runtime.emulator is None:
            raise ValueError('设备的截图/控制方式尚未初始化，请在设备设置中重新连接')
        run = NativeRun(self.runtime, task, settings, self.native_done)
        self.result = {'status': 'running', 'task': task, 'name': NAMES[task], 'page': '', 'action': '检查远征舰队',
                       'inputs': 0, 'collected': 0, 'battles': 0, 'error': '',
                       'id': uuid.uuid4().hex, 'started': now(), 'settings': settings,
                       'methods': {'screenshot': self.runtime.emulator.config.Emulator_ScreenshotMethod,
                                   'control': self.runtime.emulator.config.Emulator_ControlMethod}}
        self.native = run
        self.log_start({'检查': '远征舰队'})
        self.task_event(f'截图 {self.result["methods"]["screenshot"]} · 控制 {self.result["methods"]["control"]}', 'debug')
        run.start()
        self.persist()

    def native_done(self, run, status):
        # Called from the worker thread.
        if status == 'fault' and not _is_transport_error(run.error) and hasattr(self.runtime, 'refresh_fault_frame'):
            self.runtime.refresh_fault_frame()
        restart_info = None
        task = ''
        with self.runtime.lock:
            if run is not self.native:
                return
            self.native = None
            self.mirror(run)
            task = self.result.get('task', '')
            if task == 'restart':
                origin = self.restarting_task
                self.restarting_task = ''
                if status == 'completed':
                    if origin:
                        self.failures.pop(origin, None)
                        self.due[origin] = datetime.now(timezone.utc).isoformat()
                        self.save_due()
                    self.result.update(status='completed', action='重启完成，已回到港区，恢复调度', ended=now())
                    msg = (
                        f'已回到港区（连续第 {self.game_restarts}/{MAX_GAME_RESTARTS} 次），恢复调度并立即重试「{NAMES.get(origin, origin)}」'
                        if origin else f'已回到港区（连续第 {self.game_restarts}/{MAX_GAME_RESTARTS} 次），恢复调度'
                    )
                    self.runtime.store.event(attr('重启游戏', msg))
                elif status == 'stopped':
                    self.result.update(status='stopped', action=run.error or '重启游戏已停止', ended=now())
                else:
                    self.pending_restart = None
                    self.scheduler = False
                    self.save_due()
                    self.result.update(status='fault', error=run.error, action='重启游戏失败，已停止调度', ended=now())
                    self.task_event(run.error[:700], 'debug')
                    if _is_transport_error(run.error):
                        self._mark_device_fault(run.error)
                    self.runtime.store.event(task_failure('restart', run.error, '调度器已停止'), 'error')
                    launcher = getattr(self.runtime, 'launcher', None)
                    if launcher:
                        reason, action = failure_details(run.error)
                        launcher.publish({'instance': '舰R', 'title': '自动重启游戏失败，调度器已停止',
                                          'content': f'重启游戏恢复失败，{reason}。{action}'})
                self.persist()
            else:
                result = run.result
                if status == 'completed':
                    self.failures.pop(task, None)
                    self.game_restarts = 0
                    self.result['collected'] = getattr(result, 'collected', 0)
                    self.result.update(status='completed', action='远征检查完成，已回港', ended=now())
                    due, reason = next_run(datetime.now(timezone.utc), self.result['settings']['interval_minutes'], result)
                    disabled_while_running = (
                        self.result.get('status') == 'stopping'
                        or (self.result.get('settings', {}).get('enabled')
                            and not read_tasks(self.runtime.store.root).get(task, {}).get('enabled', False))
                    )
                    if disabled_while_running:
                        self.due.pop(task, None)
                    else:
                        self.due[task] = due.isoformat()
                    self.save_due()
                    collected = self.result['collected']
                    outcome = f'已收取 {collected} 次远征' if collected else '本轮没有收取远征'
                    if getattr(result, 'redeployed', 0):
                        outcome += f'，继续派遣 {result.redeployed} 次'
                    self.runtime.store.event(attr('收取', outcome))
                    if getattr(result, 'chapters', None):
                        mode = MODES.get(getattr(result, 'mode', ''), '')
                        self.task_event(f'逐章倒计时（{mode}）：' + chapter_summary(result.chapters), 'debug')
                    rewards = getattr(result, 'rewards', None) or []
                    if rewards:
                        from module.stats.catalog import ITEM_ORDER, get_item_name
                        sf = sum(r['fuel'] for r in rewards)
                        sa = sum(r['ammo'] for r in rewards)
                        ss = sum(r['steel'] for r in rewards)
                        sb = sum(r['bauxite'] for r in rewards)
                        sg = sum(1 for r in rewards if r.get('greatSuccess'))
                        item_totals: dict[str, tuple[str, int]] = {}
                        for r in rewards:
                            iid = r.get('itemId') or ''
                            icnt = int(r.get('itemCount') or 0)
                            if iid and icnt > 0:
                                iname = r.get('itemName') or get_item_name(iid) or iid
                                prev = item_totals.get(iid, (iname, 0))
                                item_totals[iid] = (prev[0] or iname, prev[1] + icnt)
                        ordered_ids = [k for k in ITEM_ORDER if k in item_totals] + [k for k in item_totals if k not in ITEM_ORDER]
                        item_summary = '、'.join(f'{item_totals[k][0]}×{item_totals[k][1]}' for k in ordered_ids)
                        gains = [f'{name} +{count}' for name, count in zip('油弹钢铝', (sf, sa, ss, sb)) if count]
                        if item_summary:
                            gains.append(item_summary)
                        if sg:
                            gains.append(f'大成功 {sg} 次')
                        if gains:
                            self.runtime.store.event(attr('收益', '、'.join(gains) + f'（已记录 {len(rewards)} 次）'))
                    self.runtime.store.event(attr('远征', reason))
                    self.log_end(due, disabled_while_running)
                elif status == 'stopped':
                    self.result.update(status='stopped', action=run.error or '任务已停止', ended=now())
                else:
                    self.result.update(status='fault', error=run.error, action='已停止输入', ended=now())
                    if _is_transport_error(run.error):
                        self._mark_device_fault(run.error)
                    restart_info = self.report_fault(run.error)
                self.persist()
        if status == 'fault':
            if task == 'restart':
                self.runtime.save_fault('重启游戏失败：' + run.error[:300])
            else:
                label = '远征' if task == 'expedition' else NAMES.get(task, '任务')
                fid = self.runtime.save_fault(f'{label}停止：' + run.error[:300])
                if restart_info:
                    with self.runtime.lock:
                        if self.scheduler and not self.busy and not self.update_pending:
                            self.pending_restart = restart_info | {'fault_id': fid}
                            self.result['action'] = '已保存故障现场，准备重启游戏'
                            self.persist()
        self.runtime.wake.set()

    def mirror(self, run):
        self.result.update(page=run.page or self.result['page'], inputs=run.inputs,
                           action=run.last_action or self.result['action'])
        worker_result = getattr(run.worker, 'result', None) if run.worker is not None else None
        collected = getattr(worker_result, 'collected', None)
        if isinstance(collected, int) and not isinstance(collected, bool):
            self.result['collected'] = collected

    def control(self, action, task=''):
        if self.update_pending and action in ('start', 'scheduler-start'):
            raise ValueError('正在等待更新，暂不启动新任务')
        if action == 'start':
            self.start(task)
        elif action == 'scheduler-start':
            if not any(c['enabled'] for k,c in read_tasks(self.runtime.store.root).items() if k in SUPPORTED):
                raise ValueError('请先在任务参数页启用至少一项任务')
            self.scheduler = True
            self.failures.clear()
            self.game_restarts = 0
            self.pending_restart = None
            self.restarting_task = ''
            if 'expedition' in self.due:
                # The saved time may be a retry delay, the fallback interval or
                # a countdown the player has since changed by hand: look at
                # 港区 now. Moved to now, not removed, so StartTime (which only
                # gates a task without a due time) cannot postpone the check.
                self.due['expedition'] = datetime.now(timezone.utc).isoformat()
            self.runtime.auto_connect_enabled = True
            self.runtime.next_connect = 0
            self.save_due()
            self.event('已启动' + ('' if self.runtime.serial else '，正在连接模拟器'))
        elif action == 'scheduler-stop':
            self.scheduler = False
            self.save_due()
            self.stop('调度器已停止')
        elif action == 'pause':
            if not self.busy:raise ValueError('当前没有运行任务')
            if self.native:self.native.paused.set()
            self.result['status'] = 'paused'
            self.event('已暂停，停止后续输入')
        elif action == 'resume':
            if not self.busy:raise ValueError('当前没有可恢复任务')
            if self.runtime.status != 'live':raise ValueError('请先恢复实时画面')
            if self.native:self.native.paused.clear()
            self.result['status'] = 'running'
            self.needs_frame = True
            self.clicks.clear()
            self.page_time = time.monotonic()
            self.event('已恢复，重新读取当前画面')
        elif action == 'stop':
            self.scheduler = False
            self.stop('任务已停止')
        else:
            raise ValueError('未知任务控制操作')
        self.persist()
        self.runtime.wake.set()
        return self.state()

    def stop(self, message):
        self.pending_restart = None
        self.restarting_task = ''
        if self.native:
            # The worker stops at its next device call; it may finish an
            # in-flight screenshot/click but sends nothing afterwards.
            self.native.stop(message)
            self.native.paused.clear()
            self.result.update(status='stopping', action=message)
            self.event(message)
            self.persist()
            return
        self.vm = None
        self.touch = None
        self.result.update(status='stopped', action=message)
        self.event(message)
        self.persist()

    def cancel_task(self, task):
        """Clear schedule and stop the active run when a task is disabled."""
        if task not in SUPPORTED:
            return
        self.due.pop(task, None)
        self.failures.pop(task, None)
        if self.pending_restart and self.pending_restart.get('task') == task:
            self.pending_restart = None
        if self.busy and self.result.get('task') == task:
            self.stop(f'{NAMES.get(task, task)}已关闭，任务已取消')
        enabled_any = any(c['enabled'] for k, c in read_tasks(self.runtime.store.root).items() if k in SUPPORTED)
        if not enabled_any and self.busy and self.result.get('task') == 'restart':
            self.stop('所有任务已关闭，已取消重启游戏')
        if self.scheduler and not enabled_any:
            self.scheduler = False
            self.event('所有任务已关闭，调度器已停止')
        self.save_due()
        self.persist()

    def load_due(self):
        """Next run times and the scheduler switch survive a restart or an
        update (data/scheduler.json), like AzurPilot resuming its task loop."""
        import json
        config = Config(self.runtime.store.root)
        try:
            data = config.section('Scheduler')
            self.scheduler = bool(data.get('Enable', False))
            return {k: v for k, v in data.get('NextRun', {}).items() if k in SUPPORTED and datetime.fromisoformat(v)}
        except (OSError, ValueError, AttributeError):
            return {}

    def save_due(self):
        Config(self.runtime.store.root).save_section('Scheduler', {'NextRun': self.due, 'Enable': self.scheduler})

    def _can_auto_restart_game(self, task, message) -> bool:
        config = getattr(self.runtime, 'config', {})
        return (
            self.scheduler
            and task != 'restart'
            and not self.update_pending
            and config.get('auto_restart_game', True) is True
            and bool(self.runtime.serial)
            and self.runtime.status == 'live'
            and getattr(self.runtime, 'emulator', None) is not None
            and not _is_transport_error(message)
            and not _is_non_restartable_error(message)
            and self.game_restarts < MAX_GAME_RESTARTS
        )

    def report_fault(self, message):
        task = self.result.get('task')
        self.task_event(message[:700], 'debug')
        if self.scheduler and task:
            return self.task_failed(task, message)
        self.runtime.store.event(task_failure(task, message, '本轮任务已停止'), 'error')
        return None

    def task_failed(self, task, message):
        """A failed task is retried later instead of stopping the scheduler;
        three failures in a row trigger an automatic game restart (if enabled)
        or stop the scheduler."""
        self.failures[task] = self.failures.get(task, 0) + 1
        if self.failures[task] >= MAX_TASK_FAILURES:
            if self._can_auto_restart_game(task, message):
                impact = (
                    f'连续失败已达 {self.failures[task]} 次，完成截图与故障日志保存后将自动重启游戏'
                    f'（第 {self.game_restarts + 1}/{MAX_GAME_RESTARTS} 次）'
                )
                self.runtime.store.event(task_failure(task, message, impact, self.failures[task]), 'warning')
                self.save_due()
                return {'task': task, 'reason': message}
            self.scheduler = False
            launcher = getattr(self.runtime, 'launcher', None)
            if launcher:
                reason, action = failure_details(message)
                if self.game_restarts >= MAX_GAME_RESTARTS:
                    content = f'{NAMES.get(task, task)} 在连续重启游戏 {self.game_restarts} 次后仍连续失败 {self.failures[task]} 次，{reason}。{action}'
                else:
                    content = f'{NAMES.get(task, task)} 连续失败 {self.failures[task]} 次，{reason}。{action}'
                launcher.publish({'instance': '舰R', 'title': '调度器已停止', 'content': content})
            impact, level = '调度器已停止', 'error'
        else:
            retry = read_tasks(self.runtime.store.root)[task]['interval_minutes'] if task in ('exercise', 'decisive') else 10
            self.due[task] = (datetime.now(timezone.utc) + timedelta(minutes=retry)).isoformat()
            impact, level = f'本轮任务已停止，{retry} 分钟后重试', 'warning'
        self.runtime.store.event(task_failure(task, message, impact, self.failures[task]), level)
        self.save_due()
        return None

    def persist(self):
        atomic_json(self.runtime.store.root/'log'/'automation-last-run.json', self.state())

    def _mark_device_fault(self, message):
        """传输断线时立刻将设备置为故障态，驱动主循环重连恢复。"""
        self.runtime.status = 'fault'
        self.runtime.error = str(message)[:500]
        self.runtime.next_connect = 0
        self.runtime.wake.set()

    def start_game_restart(self, origin_task, reason, fault_id=''):
        if getattr(self.runtime, 'emulator', None) is None or self.game_restarts >= MAX_GAME_RESTARTS:
            self.scheduler = False
            self.restarting_task = ''
            self.save_due()
            msg = (
                '设备的截图/控制方式尚未初始化'
                if getattr(self.runtime, 'emulator', None) is None
                else f'连续重启游戏已达上限（{MAX_GAME_RESTARTS} 次）'
            )
            self.result.update(status='fault', task='restart', name=NAMES['restart'],
                               action='调度器已停止', error=msg, ended=now())
            self.runtime.store.event(task_failure('restart', msg, '调度器已停止'), 'error')
            launcher = getattr(self.runtime, 'launcher', None)
            if launcher:
                launcher.publish({'instance': '舰R', 'title': '调度器已停止',
                                  'content': f'{NAMES.get(origin_task, origin_task)} 触发自动重启失败：{msg}。'})
            self.persist()
            return
        self.game_restarts += 1
        self.restarting_task = origin_task
        settings = {'origin_task': origin_task, 'reason': reason, 'fault_id': fault_id}
        run = NativeRun(self.runtime, 'restart', settings, self.native_done)
        self.result = {
            'status': 'running', 'task': 'restart', 'name': NAMES['restart'], 'page': '',
            'action': '准备重启游戏', 'inputs': 0, 'collected': 0, 'battles': 0,
            'error': '', 'id': uuid.uuid4().hex, 'started': now(), 'settings': settings,
        }
        self.native = run
        details = {
            '触发任务': NAMES.get(origin_task, origin_task),
            '连续重启': f'第 {self.game_restarts}/{MAX_GAME_RESTARTS} 次',
        }
        if fault_id:
            details['故障记录'] = fault_id
        self.log_start(details)
        run.start()
        self.persist()

    def schedule(self):
        if not self.scheduler or self.busy or self.update_pending:return
        if not self.runtime.serial or self.runtime.status != 'live':return  # wait for the device
        if self.pending_restart is not None:
            info = self.pending_restart
            self.pending_restart = None
            self.start_game_restart(info['task'], info['reason'], fault_id=info.get('fault_id', ''))
            return
        tasks=read_tasks(self.runtime.store.root)
        current=datetime.now(timezone.utc)
        local=datetime.now().strftime('%H:%M')
        ready=[(c['priority'],k) for k,c in tasks.items() if k in SUPPORTED and c['enabled'] and
               ((k not in self.due and local>=c['start_time']) or
                (k in self.due and datetime.fromisoformat(self.due[k]) <= current))]
        if ready:
            ready.sort()
            if len(ready) > 1:
                self.runtime.store.event(attr('待处理', '、'.join(NAMES[k] for _, k in ready)))
            task = ready[0][1]
            self.event(f'开始任务「{NAMES[task]}」')
            try:
                self.start(task)
            except Exception as exc:
                message = str(exc)
                if _is_transport_error(exc):
                    self.runtime.store.event(f'启动「{NAMES[task]}」前检测到设备断线，等待重新连接：{message[:200]}', 'warning')
                    self._mark_device_fault(message)
                    return
                self.result = {
                    'status': 'fault', 'task': task, 'name': NAMES[task], 'page': '',
                    'action': '已停止输入', 'inputs': 0, 'collected': 0, 'battles': 0,
                    'error': message[:700], 'id': uuid.uuid4().hex, 'started': now(), 'ended': now(),
                }
                restart_info = self.report_fault(message)
                self.persist()
                fid = ''
                if hasattr(self.runtime, 'save_fault'):
                    fid = self.runtime.save_fault(self.result['name'] + '停止：' + message[:300])
                if restart_info and self.scheduler and not self.busy and not self.update_pending:
                    self.pending_restart = restart_info | {'fault_id': fid}
                    self.result['action'] = '已保存故障现场，准备重启游戏'
                    self.persist()
                    self.runtime.wake.set()

    @staticmethod
    def screen_point(x, y):
        x,y=float(x),float(y)
        if not (0<=x<540 and 0<=y<960):raise ValueError(f'原函数输入坐标越界：{x},{y}')
        return round(y*1279/959), round((539-x)*719/539)

    def input(self, name, coordinates):
        # Recheck package ownership for each input, and bound repeated actions.
        self.runtime.adb.ensure_input_ready(self.runtime.serial)
        stamp=time.monotonic()
        key=(name, tuple(v//20 for v in coordinates))
        if self.clicks and self.clicks[-1][1]==key and stamp-self.clicks[-1][0]<BURST:
            # One original burst (e.g. 教官用技能: five taps 100 ms apart) is one action.
            self.clicks[-1]=(stamp,key)
        else:
            if sum(k==key and stamp-t<60 for t,k in self.clicks)>=10:
                page_name = self.result.get('page') or '未知'
                raise RuntimeError(f'同一页面一分钟重复十次同一操作（{page_name}），已停止并保存现场')
            self.clicks.append((stamp,key))
        if name=='tap':self.runtime.adb.click(self.runtime.serial,*coordinates)
        else:self.runtime.adb.swipe(self.runtime.serial,*coordinates)
        self.result['inputs']+=1
        self.task_event(name + ' ' + ','.join(map(str, coordinates)), 'debug')

    def step(self, raw):
        if not self.vm or self.result['status'] != 'running':return
        if time.monotonic()<self.delay_until:return
        if self.needs_frame:
            if raw is None:return
            self.vm.feed(raw)
            self.needs_frame=False
        inputs = 0
        for _ in range(30):
            result=self.vm.resume() if self.first_resume else self.vm.resume(0)
            self.first_resume=False
            if not isinstance(result,tuple):result=(result,)
            status,*values=result
            if status==b'dead':
                self.complete();return
            command,*args=values;command=int(command)
            if command==15:
                self.delay_until=time.monotonic()+max(0,float(args[0]))/1000
                return
            if command==13:
                self.needs_frame=True
                return
            if command==65:
                self.input('tap',self.screen_point(*args[:2]))
                inputs += 1
                if inputs>=4:return
                continue
            if command==219:
                phase=int(args[0])
                if phase==0:self.touch={'start':self.screen_point(args[1],args[2])}
                elif phase==1:
                    if not self.touch:raise RuntimeError('原滑动缺少按下事件')
                    self.touch.update(end=self.screen_point(args[1],args[2]),duration=max(50,min(3000,int(args[4]))))
                elif phase==2:
                    if not self.touch or 'end' not in self.touch:raise RuntimeError('原滑动缺少移动事件')
                    self.input('swipe',(*self.touch['start'],*self.touch['end'],self.touch['duration']))
                    self.touch=None
                continue
            raise RuntimeError('未知原函数异步事件：'+str(command))
        # Yield the device lock so pause/stop can run between SDK bursts.

    def complete(self):
        task = self.result['task']
        settings = self.result['settings']
        if task in SORTIE_PLANS:
            self.result['battles'] = int(self.vm.globals[identifier(SORTIE_PLANS[task]['battles'])] or 0)
        else:
            self.result['battles'] = 0
        if self.result['page'] != '港区':
            raise RuntimeError('原任务未回到母港，不能标记完成')
        if task == 'exercise' and not self.vm.exercise_completed:
            raise RuntimeError('原演习提前返回，尚未确认两页对手已打完，保留现场供核对')
        extra = ''
        state = {name: self.vm.globals[identifier(name)] or 0 for name in ('打战役时间戳', '战役泡澡时间戳')}
        if task in SORTIE_PLANS:
            plan = SORTIE_PLANS[task]
            battles = self.result['battles']
            repairs = int(self.vm.globals[identifier(plan['repairs'])] or 0)
            swaps = int(self.vm.globals[identifier(plan['swaps'])] or 0)
            dock_full = int(self.vm.globals[identifier('是否仓满转远征')] or 0)
            reason_text = text(self.vm.globals[identifier('挂远征原因')] or b'').strip('，, \n')
            if reason_text:
                self.task_event(reason_text, 'debug')
            if '快修次数大于10' in reason_text:
                raise LegacyHalt('快修用量过高，已回港，请检查出征与修理设置')
            if dock_full == 1 or self.vm.sortie_end == 'dock_full':
                sortie_end = 'dock_full'
            elif '500条捞完了' in reason_text:
                sortie_end = 'ship_limit_500'
            elif '捞到新船' in reason_text:
                sortie_end = 'new_ship'
            elif '满级或泡澡' in reason_text:
                sortie_end = 'ship_ready_stop'
            elif self.vm.config.get(plan['pants_switch']) and '脚本设置不战斗,转远征' in reason_text:
                sortie_end = 'pants_full'
            elif '战斗次数或者快修次数超出了限制' in reason_text:
                battle_limit = _parse_limit(self.vm.config.get('战斗次数限制', '10000'), 10000)
                repair_limit = _parse_limit(self.vm.config.get('快修用量限制', '99999'), 99999)
                if repairs > repair_limit:
                    sortie_end = 'repair_limit'
                elif battles > battle_limit:
                    sortie_end = 'battle_limit'
                else:
                    sortie_end = 'repair_limit'
            else:
                raise RuntimeError(f'原函数已返回，但未命中已知结束条件（战斗 {battles} 次），保留现场供核对')
            state['出征结束'] = sortie_end
            extra = f'战斗 {battles} 次，快修 {repairs} 次，换船 {swaps} 次'
        if task == 'decisive':
            record = self.vm.globals[identifier('TABLE')]
            bosses = int(record['决战BOSS次数'.encode()] or 0)
            self.result['battles'] = bosses
            extra = f'今日已打 {bosses} 次 BOSS'
            reason_text = text(self.vm.globals[identifier('挂远征原因')] or b'')
            if reason_text:
                self.task_event(reason_text, 'debug')
        self.result.update(status='completed', action='本轮完成，已回港', ended=now())
        if task == 'exercise':
            state['演习完成'] = self.vm.exercise_completed
        if task == 'decisive':
            state['决战结束'] = self.vm.decisive_end
        elapsed = self.vm.sdk(84)  # the VM's millisecond clock (old GetTickCount)
        due, reason = legacy_next_run(task, datetime.now(timezone.utc), settings, state, elapsed)
        disabled_while_running = (
            self.result.get('status') == 'stopping'
            or (settings.get('enabled') and not read_tasks(self.runtime.store.root).get(task, {}).get('enabled', False))
        )
        if disabled_while_running:
            self.due.pop(task, None)
        else:
            self.due[task] = due.isoformat()
        self.save_due()
        self.failures.pop(task, None)
        self.game_restarts = 0
        if extra:
            self.runtime.store.event(hr('战斗结算', 1))
            self.runtime.store.event(attr('统计', extra))
        self.runtime.store.event(attr('结果', reason))
        self.log_end(due, disabled_while_running)
        self.vm = None
        self.persist()

    def tick(self, raw):
        try:
            self.schedule()
            if self.native:
                self.mirror(self.native)
                return
            self.step(raw)
            if self.vm and self.result['status'] == 'running':
                if self.result['task'] in SORTIE_PLANS:
                    plan = SORTIE_PLANS[self.result['task']]
                    battles = int(self.vm.globals[identifier(plan['battles'])] or 0)
                    if battles > self.result['battles']:
                        self.runtime.store.event(hr(f'第 {battles} 战', 2))
                    self.result['battles'] = battles
                elif self.result['task'] == 'decisive':
                    self.result['battles'] = int(self.vm.globals[identifier('TABLE')]['决战BOSS次数'.encode()] or 0)
                limit = 360 if '战斗' in self.result['page'] else 150
                if time.monotonic() - self.page_time > limit:
                    raise RuntimeError('原任务页面长期没有进展：' + self.result['page'])
        except LegacyHalt as exc:
            # The original stops the whole script here; so does the scheduler.
            task = self.result.get('task', '')
            self.vm = None
            self.touch = None
            self.scheduler = False
            self.save_due()
            self.result.update(status='stopped', action=str(exc)[:300], ended=now())
            self.task_event('调度器已停止。' + str(exc)[:300], 'warning')
            launcher = getattr(self.runtime, 'launcher', None)
            if launcher:
                title = '决战已停止' if task == 'decisive' else f'{NAMES.get(task, "任务")}已停止'
                launcher.publish({'instance': '舰R', 'title': title, 'content': str(exc)[:200]})
            self.persist()
        except Exception as exc:
            self.legacy_fault(str(exc))

    def legacy_fault(self, message):
        # Capture can fail outside tick(). Never retain a suspended Lua VM or
        # a half-finished swipe across a device disconnect.
        self.vm = self.touch = None
        if _is_transport_error(message):
            self._mark_device_fault(message)
        restart_info = self.report_fault(message)
        self.result.update(status='fault', error=message[:700], action='已停止输入', ended=now())
        self.persist()
        fid = self.runtime.save_fault(self.result['name'] + '停止：' + message[:300])
        if restart_info and self.scheduler and not self.busy and not self.update_pending:
            self.pending_restart = restart_info | {'fault_id': fid}
            self.result['action'] = '已保存故障现场，准备重启游戏'
            self.persist()
        self.runtime.wake.set()
