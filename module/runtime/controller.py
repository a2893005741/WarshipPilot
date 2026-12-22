"""Single input owner: native Python tasks in a worker thread, original Lua tasks
inside the acquisition thread (sortie, until it is rewritten natively)."""
from collections import deque
from copy import deepcopy
from datetime import datetime, timezone, timedelta
import time
import uuid

from module.legacy.vm import LegacyHalt, LegacyVM, SORTIE_PLANS, identifier, text
from module.runtime.native import NATIVE_TASKS, NativeRun
from module.logger import atomic_json, now
from module.config.task_settings import read_tasks
from module.config.config import Config

SUPPORTED = ('expedition', 'sortie_a', 'sortie_b', 'sortie', 'campaign', 'exercise', 'reward', 'decisive')
NAMES = {'expedition': '远征收取与继续派遣', 'sortie_a': '原方案A', 'sortie_b': '原方案B',
         'sortie': '原方案C', 'campaign': '原脚本打战役',
         'exercise': '原脚本打演习', 'reward': '原脚本收任务', 'decisive': '原脚本决战'}
SOURCES = {'expedition': 'native', 'sortie_a': 'original_lua_functions', 'sortie_b': 'original_lua_functions',
           'sortie': 'original_lua_functions', 'campaign': 'original_lua_functions',
           'exercise': 'original_lua_functions', 'reward': 'original_lua_functions',
           'decisive': 'original_lua_functions'}
DECISIVE_REASONS = {'limit': '今日决战次数已打完', 'tickets': '决战票已用完'}
BURST = 0.4  # seconds: the original taps a button 5 times with 100 ms waits
CAMPAIGN_BATH = timedelta(milliseconds=900000)  # original: 战役泡澡时间戳 + 900000
EXPEDITION_MARGIN = timedelta(seconds=30)  # let the game flag the expedition finished
EXPEDITION_MIN = timedelta(minutes=1)


MODES = {'full': '全部章节重新读取', 'partial': '只补读本轮收取的章节，其余沿用记录',
         'memory': '没有远征完成，沿用记录'}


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
        return due.astimezone(timezone.utc), '本轮演习对手已打完，等待 0、12、18 点刷新'
    if task == 'decisive':
        end = state.get('决战结束')
        if end in DECISIVE_REASONS:
            return next_daily(current, settings['start_time']), DECISIVE_REASONS[end] + '，次日计划时间再检查'
        if end == 'dock_full':
            return current + interval, f'船坞已满，{settings["interval_minutes"]} 分钟后再试'
        return current + interval, f'提前结束，{settings["interval_minutes"]} 分钟后再试'
    if task in SORTIE_PLANS:
        end = state.get('出征结束')
        if end == 'ship_limit_500':
            return next_daily(current, settings['start_time']), '今日 500 船已捞完，次日计划时间再检查'
        if end == 'pants_full':
            return next_daily(current, settings['start_time']), '今日胖次已捞满，次日计划时间再检查'
        if end == 'new_ship':
            return next_daily(current, settings['start_time']), '捞到新船已转远征，次日计划时间再检查'
        if end == 'dock_full':
            return current + interval, f'船坞已满，{settings["interval_minutes"]} 分钟后再试'
        if end == 'ship_ready_stop':
            return current + interval, f'舰船满级或泡澡转远征，{settings["interval_minutes"]} 分钟后再试'
        if end == 'battle_limit':
            return current + interval, f'已达通用战斗次数限制，{settings["interval_minutes"]} 分钟后再试'
        if end == 'repair_limit':
            return current + interval, f'快修用量已达上限，{settings["interval_minutes"]} 分钟后再试'
        return current + interval, f'间隔 {settings["interval_minutes"]} 分钟'
    if task == 'campaign':
        if state.get('打战役时间戳'):
            return next_daily(current, settings['start_time']), '今日战役次数已用完'
        if state.get('战役泡澡时间戳'):
            wait = timedelta(milliseconds=state['战役泡澡时间戳']) + CAMPAIGN_BATH - timedelta(milliseconds=elapsed_ms)
            return current + max(wait, timedelta(minutes=1)), '有船在泡澡，泡完继续'
        return current + interval, f'提前结束，{settings["interval_minutes"]} 分钟后再试'
    return current + interval, f'间隔 {settings["interval_minutes"]} 分钟'


def next_run(current, interval_minutes, result):
    """(next run time, reason). Expeditions come back when the earliest fleet
    away returns, as read from the game's own countdowns; the configured
    interval is only a fallback when nothing was read."""
    fallback = current + timedelta(minutes=interval_minutes)
    remaining = getattr(result, 'remaining', None)
    unreadable = getattr(result, 'unreadable', 0)
    if remaining is None:
        return fallback, f'未读取远征倒计时，按间隔 {interval_minutes} 分钟'
    if not remaining:
        if unreadable:
            return fallback, f'{unreadable} 个远征倒计时无法识别，按间隔 {interval_minutes} 分钟'
        return fallback, f'没有进行中的远征，按间隔 {interval_minutes} 分钟'
    earliest = min(remaining)
    due = current + max(timedelta(seconds=earliest) + EXPEDITION_MARGIN, EXPEDITION_MIN)
    reason = (f'{len(remaining)} 支远征在外，最早的 '
              f'{earliest // 3600}:{earliest // 60 % 60:02d}:{earliest % 60:02d} 后结束')
    if unreadable and fallback < due:
        return fallback, reason + f'，但有 {unreadable} 个倒计时无法识别，按间隔 {interval_minutes} 分钟'
    return due, reason


class TaskController:
    def __init__(self, runtime):
        self.runtime = runtime
        self.vm = None
        self.native = None
        self.scheduler = False
        self.update_pending = False
        self.failures = {}
        self.due = self.load_due()
        self.delay_until = 0.
        self.first_resume = True
        self.needs_frame = True
        self.touch = None
        self.clicks = deque(maxlen=50)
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
        self.runtime.store.event('原脚本 · ' + message)

    def progress(self):
        # An original wait that stays on one page by design (决战慢修等待).
        self.page_time = time.monotonic()

    def page(self, value):
        if value != self.result['page']:
            self.result['page'] = value
            self.page_time = time.monotonic()
            self.clicks.clear()
            self.event('当前页面：' + value)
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
        vm = LegacyVM(self.runtime.resources, self.runtime.store.root, task, settings, self.event, self.page,
                      progress=self.progress)
        self.result = {'status': 'running', 'task': task, 'name': NAMES[task], 'page': '', 'action': '启动原函数',
                       'inputs': 0, 'collected': 0, 'battles': 0, 'error': '',
                       'id': uuid.uuid4().hex, 'started': now(), 'settings': settings}
        self.vm = vm
        self.first_resume = True
        self.needs_frame = True
        self.delay_until = 0
        self.touch = None
        self.clicks.clear()
        self.page_time = time.monotonic()
        self.event('开始：' + NAMES[task] + '；使用恢复的原Lua函数')
        self.persist()

    def start_native(self, task, settings):
        if self.runtime.emulator is None:
            raise ValueError('设备的截图/控制方式尚未初始化，请在设备设置中重新连接')
        run = NativeRun(self.runtime, task, settings, self.native_done)
        self.result = {'status': 'running', 'task': task, 'name': NAMES[task], 'page': '', 'action': '启动原生任务',
                       'inputs': 0, 'collected': 0, 'battles': 0, 'error': '',
                       'id': uuid.uuid4().hex, 'started': now(), 'settings': settings,
                       'methods': {'screenshot': self.runtime.emulator.config.Emulator_ScreenshotMethod,
                                   'control': self.runtime.emulator.config.Emulator_ControlMethod}}
        self.native = run
        self.runtime.store.event(f'原生任务 · 开始：{NAMES[task]}（截图 {self.result["methods"]["screenshot"]} · '
                                 f'控制 {self.result["methods"]["control"]}）')
        run.start()
        self.persist()

    def native_done(self, run, status):
        # Called from the worker thread.
        with self.runtime.lock:
            if run is not self.native:
                return
            self.native = None
            self.mirror(run)
            result = run.result
            if status == 'completed':
                self.failures.pop(self.result['task'], None)
                self.result['collected'] = getattr(result, 'collected', 0)
                self.result.update(status='completed', action='原生任务完成，已回港', ended=now())
                task = self.result['task']
                due, reason = next_run(datetime.now(timezone.utc), self.result['settings']['interval_minutes'], result)
                disabled_while_running = (
                    self.result.get('status') == 'stopping'
                    or (self.result.get('settings', {}).get('enabled')
                        and not read_tasks(self.runtime.store.root).get(task, {}).get('enabled', False))
                )
                if disabled_while_running:
                    self.due.pop(task, None)
                    schedule_note = f'任务已关闭，不安排下次（{reason}）'
                else:
                    self.due[task] = due.isoformat()
                    schedule_note = f'下次 {due.astimezone().strftime("%m-%d %H:%M")}（{reason}）'
                self.save_due()
                self.runtime.store.event(f'原生任务 · 完成：{NAMES[task]}，收取 {self.result["collected"]} 个远征；'
                                         f'{schedule_note}')
                if getattr(result, 'chapters', None):
                    mode = MODES.get(getattr(result, 'mode', ''), '')
                    self.runtime.store.event(f'原生任务 · 远征逐章倒计时（{mode}）：' + chapter_summary(result.chapters))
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
                    item_suffix = f'；道具：{item_summary}' if item_summary else ''
                    self.runtime.store.event(
                        f'原生任务 · 远征收益：油+{sf} 弹+{sa} 钢+{ss} 铝+{sb}（{len(rewards)}次，大成功{sg}次）{item_suffix}'
                    )
            elif status == 'stopped':
                self.result.update(status='stopped', action=run.error or '任务已停止', ended=now())
            else:
                self.result.update(status='fault', error=run.error, action='已停止输入', ended=now())
                if self.scheduler:
                    self.task_failed(self.result['task'], run.error)
                self.runtime.store.event('原生任务 · 停止：' + run.error, 'warning')
            self.persist()
        if status == 'fault':
            self.runtime.save_fault('原生任务停止：' + run.error[:300])
        self.runtime.wake.set()

    def mirror(self, run):
        self.result.update(page=run.page or self.result['page'], inputs=run.inputs,
                           action=run.last_action or self.result['action'])
        if run.worker is not None and getattr(run.worker, 'result', None) is not None:
            self.result['collected'] = run.worker.result.collected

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
            if 'expedition' in self.due:
                # The saved time may be a retry delay, the fallback interval or
                # a countdown the player has since changed by hand: look at
                # 港区 now. Moved to now, not removed, so StartTime (which only
                # gates a task without a due time) cannot postpone the check.
                self.due['expedition'] = datetime.now(timezone.utc).isoformat()
            self.runtime.auto_connect_enabled = True
            self.runtime.next_connect = 0
            self.save_due()
            self.event('调度器已启动' + ('' if self.runtime.serial else '，正在连接模拟器'))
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
        if self.busy and self.result.get('task') == task:
            self.stop(f'{NAMES.get(task, task)}已关闭，任务已取消')
        enabled_any = any(c['enabled'] for k, c in read_tasks(self.runtime.store.root).items() if k in SUPPORTED)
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

    def task_failed(self, task, message):
        """A failed task is retried later instead of stopping the scheduler;
        three failures in a row stop it (the screen likely needs a human)."""
        self.failures[task] = self.failures.get(task, 0) + 1
        if self.failures[task] >= 3:
            self.scheduler = False
            launcher = getattr(self.runtime, 'launcher', None)
            if launcher:
                launcher.publish({'instance': '舰R', 'title': '调度器已停止',
                                  'content': f'{NAMES.get(task, task)} 连续失败 {self.failures[task]} 次：{message[:200]}'})
            self.event(f'{NAMES.get(task, task)} 连续失败 {self.failures[task]} 次，调度器已停止：{message[:200]}')
        else:
            retry = read_tasks(self.runtime.store.root)[task]['interval_minutes'] if task in ('exercise', 'decisive') else 10
            self.due[task] = (datetime.now(timezone.utc) + timedelta(minutes=retry)).isoformat()
            self.event(f'{NAMES.get(task, task)} 失败（第 {self.failures[task]} 次），{retry} 分钟后重试：{message[:200]}')
        self.save_due()

    def persist(self):
        atomic_json(self.runtime.store.root/'log'/'automation-last-run.json', self.state())

    def schedule(self):
        if not self.scheduler or self.busy or self.update_pending:return
        if not self.runtime.serial or self.runtime.status != 'live':return  # wait for the device
        tasks=read_tasks(self.runtime.store.root)
        current=datetime.now(timezone.utc)
        local=datetime.now().strftime('%H:%M')
        ready=[(c['priority'],k) for k,c in tasks.items() if k in SUPPORTED and c['enabled'] and
               ((k not in self.due and local>=c['start_time']) or
                (k in self.due and datetime.fromisoformat(self.due[k]) <= current))]
        if ready:self.start(min(ready)[1])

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
        self.result['action']=name+' '+','.join(map(str,coordinates))
        self.event(self.result['action'])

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
                self.result['action']=f'原函数等待 {int(float(args[0]))} ms'
                return
            if command==13:
                self.needs_frame=True
                self.result['action']='原函数请求新截图'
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
            if '快修次数大于10' in reason_text:
                raise LegacyHalt(f'{NAMES[task]}触发快修防呆已回港停机（{reason_text}），请检查出征与修理设置')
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
            extra = f'；战斗 {battles} 次，快修 {repairs} 次，换船 {swaps} 次'
            if reason_text:
                extra += f'（{reason_text}）'
        if task == 'decisive':
            record = self.vm.globals[identifier('TABLE')]
            bosses = int(record['决战BOSS次数'.encode()] or 0)
            self.result['battles'] = bosses
            extra = f'；今日 BOSS {bosses} 次（3 次 BOSS 算一次决战）'
            if text(self.vm.globals[identifier('挂远征原因')] or b''):
                extra += '；' + text(self.vm.globals[identifier('挂远征原因')]).lstrip('，')
        self.result.update(status='completed', action='原流程已回港，本轮完成', ended=now())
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
            schedule_note = f'任务已关闭，不安排下次（{reason}）'
        else:
            self.due[task] = due.isoformat()
            schedule_note = f'下次 {due.astimezone().strftime("%m-%d %H:%M")}（{reason}）'
        self.save_due()
        self.failures.pop(task, None)
        self.event(f'完成：{NAMES[task]}；{schedule_note}{extra}')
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
                    self.result['battles'] = int(self.vm.globals[identifier(SORTIE_PLANS[self.result['task']]['battles'])] or 0)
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
            self.event('停止：' + str(exc)[:300] + '；调度器已停止')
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
        if self.scheduler and self.result.get('task'):
            self.task_failed(self.result['task'], message)
        self.result.update(status='fault', error=message[:700], action='已停止输入')
        self.event('停止：' + message[:500])
        self.persist()
        self.runtime.save_fault('原任务停止：' + message[:300])
