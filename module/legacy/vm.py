"""Execute the recovered original Lua functions through a desktop SDK adapter.

Task branches, coordinates, touch sequences and delays remain in main.lua52.luac.
The adapter implements the old engine's platform operations; it has no task routes.
"""
from datetime import datetime
import json
from pathlib import Path
import random
import re
import time

import cv2
import numpy as np
from lupa.lua52 import LuaRuntime

from module.event.adapter import EventAdapter, QUIZ_CANCEL_BTN, to_legacy_canvas
from module.ui.assets import EXERCISE_TITLE_561
from module.vision.color import _scan_order


def identifier(name):
    return ('id' + name.encode().hex()).encode()


def text(value):
    return value.decode('utf-8', errors='replace') if isinstance(value, bytes) else str(value)


# Desktop task -> original global function used as the entry point.
ENTRIES = {'sortie_a': '出征战斗', 'sortie_b': '出征战斗', 'sortie': '出征战斗',
           'campaign': '打战役', 'exercise': '打演习', 'reward': '收任务', 'decisive': '决战'}
SORTIE_PLANS = {
    'sortie_a': {'code': '', 'switch': '前方案A', 'pants_switch': '胖次方案A', 'battles': '战斗次数', 'repairs': '快修次数',
                 'swaps': '换船次数', 'plan_id': 'legacy-A'},
    'sortie_b': {'code': 'B', 'switch': '前方案B', 'pants_switch': '胖次方案B', 'battles': '战斗次数B', 'repairs': '快修次数B',
                 'swaps': '换船次数B', 'plan_id': 'legacy-B'},
    'sortie': {'code': 'C', 'switch': '前方案C', 'pants_switch': '胖次方案C', 'battles': '战斗次数C', 'repairs': '快修次数C',
               'swaps': '换船次数C', 'plan_id': 'legacy-C'},
}
PHYSICAL = (720, 1280)  # portrait size of the 1280x720 game frame (old GetScreen)
CANVAS = (540, 960)     # the script's default canvas
# 决战 returns without a status value; its log line before each return says why.
DECISIVE_ENDS = {'今天的决战次数打完了': 'limit', '票用完了,结束决战': 'tickets',
                 '仓满了,停止决战,转远征': 'dock_full', '仓库满了,停止决战,转远征': 'dock_full'}
RECORD_FILE = '记录文件.txt'  # original /sdcard/记录文件.txt: 日期 and 决战BOSS次数


class LegacyHalt(RuntimeError):
    """The original deliberately stops the whole script (it loops forever)."""


class LegacyVM:
    def __init__(self, resources: Path, data: Path, task: str, settings: dict, log, page_changed,
                 progress=None):
        if task not in ENTRIES:
            raise ValueError(f'原脚本没有对应的任务入口：{task}')
        self.task = task
        self.resources, self.data = resources, data
        self.log, self.page_changed = log, page_changed
        self.progress = progress or (lambda: None)
        self.started = time.monotonic()
        self.image = None
        self.patterns = {}
        self.search_images = {}
        self.speed_notice = False
        self.exercise_completed = False
        self.decisive_end = None
        self.sortie_end = None
        self.snapshots = []
        self.canvas = CANVAS
        self.physical = False  # GetScreen answers the physical size (战役剩余次数 only)
        self._pending_halt = None
        self.event_adapter = None
        self._event_exit_adapter = None
        self._event_page = None
        self._event_detail_stage = None
        self._event_entry_attempts = 0
        self._event_target_map = None
        self._event_raw_entry = 0
        def template(name):
            return cv2.imdecode(np.frombuffer((resources/'assets/game'/name).read_bytes(),np.uint8),cv2.IMREAD_COLOR)
        self.continue_templates = [(390,190,template('expedition-continue-title.png')),
                                   (515,315,template('expedition-continue-question.png'))]
        self.clear_templates = [(276,254,template('decisive-clear-title.png')),
                                (766,254,template('decisive-abandon-title.png'))]
        self.config = json.loads((resources / 'assets/legacy/task-defaults.json').read_text(encoding='utf-8'))
        # 出征与决战共用通用设置中的修理、泡澡、拆船强化、捞船锁定与截图选项；任务本身的参数优先。
        self.config.update(settings.get('general_legacy', {}))
        self.config.update(settings.get('legacy', {}))
        pants_mode = bool(self.config.get(SORTIE_PLANS[task]['pants_switch'], False)) if task in SORTIE_PLANS else False
        self.config.update({'前方案A': False, '前方案B': False, '前方案C': False,
                            '后方案A': False, '后方案B': False, '后方案C': False,
                            '前远征': False, '后远征': False,
                            '胖次方案A': False, '胖次方案B': False, '胖次方案C': False,
                            '网络日志': False, '允许网络日志': False, '保持加速': False,
                            '定时重启': False, '顶号开关': False, '休息模式': False,
                            '大破出征': False, '大破进击': False,
                            '大破出征B': False, '大破进击B': False,
                            '大破出征C': False, '大破进击C': False,
                            '战役开关': False, '演习开关': False, '决战开关': False})
        if task in SORTIE_PLANS:
            plan = SORTIE_PLANS[task]
            self.config['后远征'] = True
            if pants_mode:
                self.config[plan['pants_switch']] = True
                self.config['前远征'] = True
            else:
                self.config[plan['switch']] = True
            suffix = plan['code']
            if int(self.config.get('章' + suffix, 0)) == 10:
                self.event_adapter = EventAdapter(resources)
                self._event_target_map = int(self.config.get('图' + suffix, 0)) + 1
                self._event_raw_entry = int(self.config.get('入口' + suffix, 0))
        if self.event_adapter is not None:
            self._event_exit_adapter = self.event_adapter
        elif (resources / 'assets' / 'game' / 'event' / 'config.json').is_file():
            try:
                self._event_exit_adapter = EventAdapter(resources)
            except (OSError, ValueError, KeyError):
                self._event_exit_adapter = None
        if task == 'campaign':
            # 打战役 runs only with its switch on. Its SL kills and restarts the
            # game (KillApp/RunApp), which the desktop build does not do.
            self.config.update({'战役开关': True, '战役SL': False})
        if task == 'exercise':
            # The desktop scheduler owns the switch; a manual run also runs
            # when scheduling is disabled. Fleet/formation remain original enums.
            self.config['演习开关'] = True
        if task == 'decisive':
            # Same ownership rule as 演习开关.
            self.config['决战开关'] = True
        self.lua = LuaRuntime(encoding=None, unpack_returned_tuples=True, register_eval=False,
                              register_builtins=False, max_memory=64_000_000)
        self.lua.execute((resources / 'assets/legacy/main.lua52.luac').read_bytes())
        self.globals = self.lua.globals()
        for key, value in json.loads((resources / 'assets/legacy/global-defaults.json').read_text()).items():
            self.globals[key.encode()] = value.encode() if isinstance(value, str) else value
        plan_code = SORTIE_PLANS[task]['code'] if task in SORTIE_PLANS else 'C'
        for name, value in {'现在方案': plan_code, '回港': 0, '试用': 0, '心跳时间戳': 0, '渠道服': '',
                            '点击时间点': -10000, 'X暂存': -1, 'Y暂存': -1,
                            '有用': 1, '上次养成记录': 0,
                            '战斗次数': 0, '战斗次数B': 0, '战斗次数C': 0,
                            '快修次数': 0, '快修次数B': 0, '快修次数C': 0,
                            '换船次数': 0, '换船次数B': 0, '换船次数C': 0,
                            '是否仓满转远征': 0, '挂远征原因': ''}.items():
            self.globals[identifier(name)] = value.encode() if isinstance(value, str) else value
        # 屏蔽原脚本离线不使用的卡密校验函数，避免 KEEPCAPTUREPRO 5 分钟后触网或弹窗。
        noop_fn = self.lua.eval(b'function() end')
        for disabled_fn in ('检查剩余时间', '注册码登录', '获取注册码备注'):
            self.globals[identifier(disabled_fn)] = noop_fn
        # 日期 uses the format of the original 当前日期(): MMDD.
        record = {'养成记录': 0, '日期': datetime.now().strftime('%m%d'), '决战BOSS次数': 0}
        if task == 'decisive' or task in SORTIE_PLANS:
            # 决战与出征共用记录文件.txt（决战BOSS次数与养成记录），启动时合并保留已有字段。
            record |= self.read_record()
        self.globals[identifier('TABLE')] = self.to_lua(record)
        self.globals[b'host_sdk'] = self.sdk
        self.globals[b'host_page'] = lambda value: self.page_changed(text(value)) if value is not None else None
        self.globals[b'host_continue'] = self.expedition_continue
        self.globals[b'host_decisive_clear'] = self.decisive_clear
        self.globals[b'host_exercise_page'] = self.exercise_page
        self.globals[b'host_jinglei_state'] = self.event_state
        self.globals[b'host_jinglei_stage'] = self.event_stage
        self.globals[b'host_jinglei_tap'] = self.event_tap
        self.globals[b'host_split'] = lambda value,separator: self.lua.table_from(value.split(separator))
        # Old TableSize also measures strings: 当前日期() pads "5" to "05" with it.
        self.lua.execute(b'''
            LuaAuxLib = {TableSize=function(t)
                             if type(t) == 'string' then return #t end
                             local n=0 for _ in pairs(t) do n=n+1 end return n
                         end,
                         StringSplit=host_split}
            LuaAuxLib.LuaAuxLid = function(cmd, ...)
                if cmd == 13 or cmd == 15 or cmd == 65 or cmd == 219 then
                    return coroutine.yield(cmd, ...)
                end
                return host_sdk(cmd, ...)
            end
        ''')
        # DateTime and file access are platform services, not game navigation.
        dates = {b'Year': '%Y', b'Month': '%m', b'Day': '%d', b'Hour': '%H', b'Minute': '%M', b'Second': '%S'}
        for key, fmt in dates.items():
            self.globals[b'DateTime'][key] = lambda fmt=fmt: int(datetime.now().strftime(fmt))
        self.globals[b'ShanHai'][b'RndEx'] = lambda low,high: random.randint(int(low),int(high))
        self.globals[b'File'][b'Read'] = self.read_file
        self.globals[b'File'][b'Write'] = self.write_file
        self.globals[b'Cjson'][b'Encode'] = lambda value: json.dumps(self.from_lua(value), ensure_ascii=False).encode()
        self.globals[b'Cjson'][b'Decode'] = lambda value: self.to_lua(json.loads(text(value)))
        # Preserve original recognition; handle only the newer expedition dialog
        # and the active event pages when 章 == 10.
        ev_adapter = self.event_adapter or self._event_exit_adapter
        if ev_adapter is not None:
            ev_cfg = ev_adapter.config
            ov_bx, ov_by = to_legacy_canvas(*ev_cfg.overview_back_btn)
            dt_cx, dt_cy = to_legacy_canvas(*ev_cfg.detail_close_btn)
            ea_x, ea_y = to_legacy_canvas(*ev_cfg.entry_btns['alpha'])
            eb_x, eb_y = to_legacy_canvas(*ev_cfg.entry_btns['beta'])
        else:
            ov_bx, ov_by = to_legacy_canvas(48, 42)
            dt_cx, dt_cy = to_legacy_canvas(1232, 74)
            ea_x, ea_y = to_legacy_canvas(1105, 430)
            eb_x, eb_y = to_legacy_canvas(1106, 498)
        qz_x, qz_y = to_legacy_canvas(*QUIZ_CANCEL_BTN)
        page_source = b'''
            local original = ''' + identifier('现在画面') + b'''
            ''' + identifier('现在画面') + b''' = function(...)
                for _ = 1, 4 do
                    if host_continue() then
                        host_page('EXPEDITION_CONTINUE')
                        ''' + identifier('固定延时点击') + b'''(198, 368, 700)
                        LuaAuxLib.LuaAuxLid(13, true)
                    end
                    if host_decisive_clear() then
                        host_page('DECISIVE_CLEAR')
                        ''' + identifier('固定延时点击') + b'''(284, 300, 700)
                        ''' + identifier('固定延时点击') + b'''(82, 484, 1500)
                        LuaAuxLib.LuaAuxLid(13, true)
                    end
                    local ev = host_jinglei_state(''' + identifier('有用') + b''')
                    if ev == 'dismiss_quiz' then
                        host_page('EVENT_QUIZ')
                        ''' + identifier('固定延时点击') + b'''(''' + f'{qz_x}, {qz_y}, 800'.encode() + b''')
                        LuaAuxLib.LuaAuxLid(13, true)
                    elseif ev == 'close_detail' then
                        host_page('EVENT_DETAIL')
                        ''' + identifier('固定延时点击') + b'''(''' + f'{dt_cx}, {dt_cy}, 1000'.encode() + b''')
                        LuaAuxLib.LuaAuxLid(13, true)
                    elseif ev == 'close_overview' then
                        host_page('EVENT_OVERVIEW')
                        ''' + identifier('固定延时点击') + b'''(''' + f'{ov_bx}, {ov_by}, 1000'.encode() + b''')
                        LuaAuxLib.LuaAuxLid(13, true)
                    elseif ev == 'switch_alpha' then
                        host_page('EVENT_DETAIL')
                        ''' + identifier('固定延时点击') + b'''(''' + f'{ea_x}, {ea_y}, 800'.encode() + b''')
                        LuaAuxLib.LuaAuxLid(13, true)
                    elseif ev == 'switch_beta' then
                        host_page('EVENT_DETAIL')
                        ''' + identifier('固定延时点击') + b'''(''' + f'{eb_x}, {eb_y}, 800'.encode() + b''')
                        LuaAuxLib.LuaAuxLid(13, true)
                    elseif ev == 'stage_ready' then
                        host_page('EVENT_DETAIL')
                        return 'EVENT_DETAIL'
                    elseif ev == 'overview' then
                        host_page('EVENT_OVERVIEW')
                        return 'EVENT_OVERVIEW'
                    else
                        local value = original(...)
                        if value == nil and ''' + identifier('返回键') + b'''() == 1 and ''' + identifier('选项卡位置') + b'''() == 2 and host_exercise_page() then
                            value = 'EXERCISE_PAGE'
                            if ''' + identifier('有用') + b''' == 0 then
                                ''' + identifier('点击按钮') + b'''('RETURN_BTN')
                            end
                        end
                        host_page(value)
                        return value
                    end
                end
                local value = original(...)
                host_page(value)
                return value
            end
        '''
        for marker,value in {'EXPEDITION_CONTINUE':'继续远征确认','DECISIVE_CLEAR':'决战确认通关',
                             'EXERCISE_PAGE':'出征-演习','RETURN_BTN':'点击返回',
                             'EVENT_QUIZ':'活动确认答题',
                             'EVENT_OVERVIEW':'最强之舟选图','EVENT_DETAIL':'最强之舟出击准备'}.items():
            page_source=page_source.replace(marker.encode(),value.encode())
        self.lua.execute(page_source)
        if self.event_adapter is not None:
            self.lua.execute(b'''
                ''' + identifier('最强之舟第几图') + b''' = function()
                    return host_jinglei_stage()
                end
                local orig_tap = ''' + identifier('随机点击') + b'''
                ''' + identifier('随机点击') + b''' = function(x, y)
                    local nx, ny = host_jinglei_tap(x, y)
                    if nx ~= nil and ny ~= nil then
                        return orig_tap(nx, ny)
                    end
                    return orig_tap(x, y)
                end
            ''')
        # 战役剩余次数与判断导驱防驱依赖物理画布（720x1280）；执行后恢复 540x960 画布。
        self.globals[b'host_physical'] = self.set_physical
        for wrapped in ('战役剩余次数', '判断导驱防驱'):
            self.lua.execute(b'''
                local original = ''' + identifier(wrapped) + b'''
                ''' + identifier(wrapped) + b''' = function(...)
                    host_physical(true)
                    local result = table.pack(pcall(original, ...))
                    host_physical(false)
                    if not result[1] then error(result[2], 0) end
                    return table.unpack(result, 2, result.n)
                end
            ''')
        # The original sortie returns when expedition rewards are ready or the
        # configured battle limit changes its plan to expedition-only mode.
        # Run the original collection function to return home, then finish.
        entry = self.globals[identifier(ENTRIES[task])]
        if task == 'exercise':
            # 打演习时间戳 is set on ENTRY, not on completion. Only the normal
            # two-pages-exhausted/home return clears 演习关闭加速. An ineligible
            # early return must not be mistaken for a completed run.
            self.globals[b'host_exercise_done'] = lambda: setattr(self, 'exercise_completed', True)
            entry = self.lua.eval(b'''function(exercise)
                return function()
                    local eligible = ''' + identifier('打演习时间戳') + b''' == 0
                        and LuaAuxLib.LuaAuxLid(193, ''' + repr('演习开关').encode() + b''') == true
                    exercise()
                    if eligible and ''' + identifier('演习关闭加速') + b''' == 0 then
                        host_exercise_done()
                    end
                end
            end''')(entry)
        if task == 'decisive':
            # Original main order: 决战换票 (own switch) then 决战. 决战 returns
            # wherever it stops (usually 决战选关); 收远征 then walks home and
            # collects, as the sortie wrapper does.
            # 泡澡(…, "决战") waits up to 15 minutes when the bath is full and
            # calls 出征战斗 meanwhile. The desktop scheduler runs 方案C as its
            # own task with its own settings, so the wait only keeps time.
            self.globals[b'host_decisive_wait'] = self.decisive_wait
            self.globals[identifier('出征战斗')] = self.lua.eval(b'function() host_decisive_wait() end')
            entry = self.lua.eval(b'''function(exchange, decisive, collect)
                return function()
                    if LuaAuxLib.LuaAuxLid(193, ''' + repr('决战换票开关').encode() + b''') == true then
                        exchange()
                    end
                    decisive()
                    collect()
                end
            end''')(self.globals[identifier('决战换票')], entry, self.globals[identifier('收远征')])
        if task in SORTIE_PLANS:
            entry_source = b'''function(collect, sortie)
                return function()
                    while true do
                        sortie()
                        local done = ''' + identifier('现在方案') + b''' == 'WAIT_PLAN'
                            or ''' + identifier('是否仓满转远征') + b''' == 1
                        collect()
                        if done then return end
                    end
                end
            end'''
            entry = self.lua.eval(entry_source.replace(b'WAIT_PLAN', '挂远征'.encode()))(
                self.globals[identifier('收远征')], self.globals[identifier('出征战斗')])
        raw_resume = self.lua.eval(b'''
            function(f)
                local t = coroutine.create(f)
                local function budget() error('Original task exceeded instruction budget') end
                return function(...)
                    debug.sethook(t, budget, '', 1000000)
                    local result = table.pack(coroutine.resume(t, ...))
                    if not result[1] then error(result[2]) end
                    return coroutine.status(t), table.unpack(result, 2, result.n)
                end
            end
        ''')(entry)

        def _resume(*args):
            self._pending_halt = None
            try:
                return raw_resume(*args)
            except Exception as exc:
                if self._pending_halt is not None:
                    halt = self._pending_halt
                    self._pending_halt = None
                    raise halt from exc
                raise

        self.resume = _resume
        for name in [b'execute', b'exit', b'remove', b'rename', b'getenv', b'tmpname']:
            self.globals[b'os'][name] = None
        for name in [b'io', b'package', b'require', b'dofile', b'loadfile']:
            self.globals[name] = None

    def feed(self, raw):
        bgr = cv2.imdecode(np.frombuffer(raw, np.uint8), cv2.IMREAD_COLOR)
        if bgr is None or bgr.shape[:2] != (720, 1280):
            raise ValueError('原脚本适配当前仅支持1280×720舰R画面')
        self.image = cv2.cvtColor(bgr, cv2.COLOR_BGR2RGB)
        self.search_images.clear()

    def expedition_continue(self):
        # This confirmation was added after the recovered script version. Match
        # both its unique title and question, then use the original click helper.
        for x,y,template in self.continue_templates:
            if template is None:return False
            h,w=template.shape[:2]
            patch=cv2.cvtColor(self.image[y:y+h,x:x+w], cv2.COLOR_RGB2BGR)
            if float(cv2.matchTemplate(patch,template,cv2.TM_CCOEFF_NORMED)[0,0])<.96:return False
        return bool(np.all(np.abs(self.image[445,450].astype(int)-[231,194,32])<35))

    def decisive_clear(self):
        # The 确认通关/放弃 choice after a stage BOSS is also newer than the
        # recovered script, which sees no page there and asks for a restart.
        # Take 确认通关 (keep the rewards, go to the next stage), then 确认.
        if self.task != 'decisive':
            return False
        for x,y,template in self.clear_templates:
            if template is None:return False
            h,w=template.shape[:2]
            patch=cv2.cvtColor(self.image[y:y+h,x:x+w], cv2.COLOR_RGB2BGR)
            if float(cv2.matchTemplate(patch,template,cv2.TM_CCOEFF_NORMED)[0,0])<.96:return False
        return bool(np.all(np.abs(self.image[610,645].astype(int)-[34,143,246])<35))

    def exercise_page(self):
        return self.points(EXERCISE_TITLE_561, 0.9)

    def _halt_from_lua(self, message):
        halt = LegacyHalt(message)
        self._pending_halt = halt
        raise halt

    def event_state(self, useful):
        adapter = self.event_adapter or self._event_exit_adapter
        if adapter is None or self.image is None:
            return None
        if adapter.is_quiz_dialog(self.image):
            self._event_page = None
            self._event_entry_attempts = 0
            self.log('检测到活动确认答题弹窗，点击取消关闭')
            return b'dismiss_quiz'
        if self.event_adapter is None:
            # 非活动出征任务遇到遗留的新版活动页时，直接关闭并返回港区。
            self._event_page = None
            self._event_entry_attempts = 0
            if adapter.is_stage_detail_page(self.image):
                return b'close_detail'
            if adapter.detect_overview(self.image) is not None:
                return b'close_overview'
            return None
        cfg = self.event_adapter.config
        ev_name = cfg.name
        useful_flag = bool(useful)
        stage = self.event_adapter.detect_stage_detail(self.image)
        if stage is not None:
            self._event_page = '最强之舟出击准备'
            self._event_detail_stage = stage
            if not useful_flag:
                return b'close_detail'
            if self._event_target_map not in range(7, 13):
                self._halt_from_lua(f'《{ev_name}》当前仅适配困难模式（请将“图”设为“七”至“十二”，对应 Ex-7 至 Ex-12）')
            if stage != self._event_target_map:
                self._event_entry_attempts = 0
                return b'stage_ready'
            if self._event_raw_entry not in (0, 1):
                self._halt_from_lua(f'《{ev_name}》仅支持 α 或 β 入口，请修改出征“入口”设置')
            target_entry = 'beta' if self._event_raw_entry == 1 else 'alpha'
            stage_label = cfg.stage_names.get(stage, f'Ex-{stage}')
            if target_entry == 'beta' and stage not in cfg.dual_entry_stages:
                self._halt_from_lua(f'{stage_label} 仅有 α 入口，请将出征“入口”设为 α')
            alpha_state, beta_state = self.event_adapter.detect_entry_states(self.image)
            cur_state = beta_state if target_entry == 'beta' else alpha_state
            entry_label = 'β入口' if target_entry == 'beta' else 'α入口'
            if cur_state == 'locked':
                self._halt_from_lua(f'{stage_label} 的 {entry_label} 尚未解锁，请先在游戏内通关前置点后再出征')
            if cur_state == 'off':
                self._event_entry_attempts += 1
                if self._event_entry_attempts > 3:
                    self._halt_from_lua(f'切换 {stage_label} 为 {entry_label} 失败，请检查游戏画面')
                self.log(f'切换 {stage_label} 入口为 {entry_label}')
                return f'switch_{target_entry}'.encode()
            self._event_entry_attempts = 0
            return b'stage_ready'

        overview = self.event_adapter.detect_overview(self.image)
        if overview is not None:
            self._event_page = '最强之舟选图'
            self._event_entry_attempts = 0
            if not useful_flag:
                return b'close_overview'
            if self._event_target_map not in range(7, 13):
                self._halt_from_lua(f'《{ev_name}》当前仅适配困难模式（请将“图”设为“七”至“十二”，对应 Ex-7 至 Ex-12）')
            return b'overview'

        self._event_page = '港区' if self.points('83|934|2D59FF', 0.9) else None
        self._event_entry_attempts = 0
        return None

    def event_stage(self):
        if self._event_detail_stage is None:
            return -99
        return int(self._event_detail_stage - 6)

    def event_tap(self, lx, ly):
        if self.event_adapter is None or self._event_page is None:
            return None, None
        mapped = self.event_adapter.map_legacy_tap(self._event_page, float(lx), float(ly))
        if mapped is None:
            return None, None
        return mapped[0], mapped[1]

    def set_physical(self, value):
        self.physical = bool(value)

    def pixel(self, x, y):
        x, y = int(round(float(x))), int(round(float(y)))
        w, h = self.canvas
        if not (0 <= x < w and 0 <= y < h):
            raise ValueError(f'原脚本坐标越界：{x},{y}（画布 {w}x{h}）')
        # Same endpoint transform used to verify the original extracted patterns;
        # a 720x1280 canvas maps 1:1 onto the 1280x720 frame.
        return self.image[round((w-1-x)*719/(w-1)), round(y*1279/(h-1))].astype(np.int16)

    @staticmethod
    def colors(value):
        result = []
        for alternative in text(value).split('|'):
            pieces = alternative.split('-')
            if not re.fullmatch('[0-9a-fA-F]{6}', pieces[0]):
                raise ValueError('原脚本颜色表达式需要核对：' + alternative)
            color = np.array([int(pieces[0][i:i+2], 16) for i in (4, 2, 0)], dtype=np.int16)
            tolerance = np.array([int(pieces[1][i:i+2], 16) for i in (4, 2, 0)], dtype=np.int16) if len(pieces)>1 else np.zeros(3, np.int16)
            result.append((color, tolerance))
        return result

    def compare(self, x, y, color, similarity):
        ix, iy = int(round(float(x))), int(round(float(y)))
        w, h = self.canvas
        if not (0 <= ix < w and 0 <= iy < h):
            return False
        actual = self.pixel(ix, iy)
        tolerance = round((1-float(similarity))*255) + 2  # Two RGB levels for scaled-frame quantization.
        return any(np.all(np.abs(actual-expected) <= np.maximum(extra, tolerance)) for expected,extra in self.colors(color))

    def points(self, expression, similarity):
        expression = text(expression)
        if self.task == 'exercise' and expression in ('479|933|BEBCBF', '51|933|BEBCBF'):
            expression = expression.replace('BEBCBF', 'BEBCBF|FFFFFF')
        if expression not in self.patterns:
            parsed=[]
            for point in expression.split(','):
                x,y,color=point.split('|',2)
                parsed.append((float(x),float(y),color))
            self.patterns[expression]=parsed
        return all(self.compare(x,y,color,similarity) for x,y,color in self.patterns[expression])

    def find_colors(self, x1, y1, x2, y2, color, offsets, direction, similarity):
        w, h = self.canvas
        x1,y1,x2,y2=map(lambda v:int(round(float(v))), (x1,y1,x2,y2))
        if (x1,y1,x2,y2) == (0,0,0,0):
            x2,y2=w-1,h-1
        x1,x2=sorted((x1,x2));y1,y2=sorted((y1,y2))
        x1,y1=max(0,x1),max(0,y1);x2,y2=min(w-1,x2),min(h-1,y2)
        if x2<x1 or y2<y1:return -1,-1
        # Use the same endpoint mapping as pixel(), including on the temporary
        # 720x1280 canvas used by 演习是否有潜艇 (its sixth slot is below y=960).
        if self.canvas not in self.search_images:
            columns=np.rint(np.arange(w)*(719/(w-1))).astype(int)
            rows=np.rint(np.arange(h)*(1279/(h-1))).astype(int)
            self.search_images[self.canvas]=self.image[719-columns[None,:],rows[:,None]]
        portrait=self.search_images[self.canvas]
        image=portrait[y1:y2+1,x1:x2+1].astype(np.int16)
        tolerance=round((1-float(similarity))*255) + 2
        mask=np.zeros(image.shape[:2],bool)
        for expected,extra in self.colors(color):
            mask|=np.all(np.abs(image-expected)<=np.maximum(extra,tolerance),axis=2)
        ys,xs=np.where(mask)
        xs=xs+x1;ys=ys+y1
        if offsets and text(offsets) not in ('','nil'):
            for point in text(offsets).split(','):
                dx,dy,c=point.split('|',2);xx=xs+int(float(dx));yy=ys+int(float(dy))
                keep=(xx>=0)&(xx<w)&(yy>=0)&(yy<h)
                xx=np.clip(xx,0,w-1);yy=np.clip(yy,0,h-1)
                actual=portrait[yy,xx].astype(np.int16);passed=np.zeros(len(xs),bool)
                for expected,extra in self.colors(c):passed|=np.all(np.abs(actual-expected)<=np.maximum(extra,tolerance),axis=1)
                keep&=passed;xs,ys=xs[keep],ys[keep]
        if not len(xs):return -1,-1
        # Share the original scan order with native tasks. Exercise uses 2
        # (bottom/right first); only sampling/colour compatibility stays in VM.
        order=_scan_order(xs,ys,int(direction),(x1+x2)/2,(y1+y2)/2)
        index=order[0];return int(xs[index]),int(ys[index])

    def sdk(self, command, *args):
        command=int(command)
        if command==10:
            if args and args[0] is not None:
                message=text(args[0])
                self.log(message[:500])
                if self.task=='decisive':self.decisive_log(message)
                elif self.task in SORTIE_PLANS:self.sortie_log(message)
            return 0
        if command==186:
            # SnapShot(path): 决战 saves the drop screen. Keep the file name,
            # store it under the data folder instead of /sdcard/Pictures.
            return self.snapshot(args[0] if args else b'')
        if command==74:
            self.log(' '.join(text(value) for value in args if value is not None)[:500])
            return 0
        if command==84:return int((time.monotonic()-self.started)*1000)
        if command==29:return 180  # Virtual SDK canvas: 540x960, scaled from the actual frame.
        if command==44:
            # GetScreen(axis). Established answer 540 for every caller except
            # 战役剩余次数, which compares it with the physical width.
            return PHYSICAL[1 if args and int(args[0] or 0) else 0] if self.physical else 540
        if command==191:
            # SetScreenScale(0, width, height): canvas for later colour checks.
            if len(args)>=3 and args[1] is not None and args[2] is not None:
                size=(int(args[1]),int(args[2]))
                if size not in (CANVAS,PHYSICAL):
                    raise RuntimeError(f'原脚本请求的画布 {size[0]}x{size[1]} 与 1280×720 画面不符')
                self.canvas=size
                return 0
            return 960
        if command in (177,222):
            # KillApp / RunApp: the original restarts the game (SL, frozen screen).
            raise RuntimeError('原脚本请求结束并重启游戏（'+text(args[0] if args else '')+'），桌面版不自动重启，已停止并保留现场')
        if command==193:
            key = text(args[0])
            if key == '注册码':
                return b'local'
            value=self.config.get(key, '')
            return value.encode() if isinstance(value,str) else value
        if command==229:
            expr = text(args[0])
            if self.event_adapter is not None and self.image is not None:
                resolved = self.event_adapter.resolve_legacy_points(self.image, expr)
                if resolved is not None:
                    return 1 if resolved else 0
            return 1 if self.points(expr, args[1] if len(args)>1 else .9) else 0
        if command==2:return 0 if self.compare(*args[:4]) else -1
        if command in (1,119):return ''.join(f'{v:02X}' for v in self.pixel(*args[:2])[::-1]).encode()
        if command==160:
            raw_hex=text(args[0] if args else b'000000').strip()
            if not re.fullmatch(r'[0-9a-fA-F]{6}',raw_hex):return 0,0,0
            return int(raw_hex[4:6],16),int(raw_hex[2:4],16),int(raw_hex[0:2],16)
        if command==66:return self.find_colors(*args[:8])
        if command==168:
            x1,y1,x2,y2,color,direction,similarity=args[:7]
            return self.find_colors(x1,y1,x2,y2,color,b'',direction,similarity)
        if command==138:return b'com.huanmeng.zhanjian2'
        if command==207:return text(args[0]).find(text(args[1]))+1
        if command==94:
            # Old CInt conversion used for numeric text controls.
            return int(float(text(args[0])))
        if command==88:
            # SetAppSpeed is an Android engine service. Desktop deliberately runs
            # at the game's normal speed; do not inject the old speed plugin.
            if not self.speed_notice:
                self.log('旧引擎变速接口使用游戏原速；原点击、滑动和延时继续执行')
                self.speed_notice = True
            return 0
        raise RuntimeError(f'原脚本运行接口尚未适配：{command}，参数：{str([text(a) for a in args])[:240]}')

    def decisive_log(self, message):
        for prefix, reason in DECISIVE_ENDS.items():
            if message.startswith(prefix):
                self.decisive_end = reason
        if message.startswith('决战慢修等待'):
            # The bath wait stays on 港区 for up to 15 minutes by design.
            self.progress()
        if message == '新船上锁停止':
            # 图鉴新船 = 新船上锁停止: the original logs this every second forever.
            raise LegacyHalt('决战捞到新船，已按“新船上锁停止”设置上锁并停止，请到船坞查看')

    def sortie_log(self, message):
        if message.startswith(('仓库满了,停止出征', '仓满了,停止出征')):
            self.sortie_end = 'dock_full'
        if message.startswith('有船在慢修') or '晚上11点58到12点3分' in message:
            self.progress()
        if message == '新船上锁停止':
            raise LegacyHalt('出征捞到新船，已按“新船上锁停止”设置上锁并停止，请到船坞查看')
        if message == '索敌失败,等待人工处理':
            raise LegacyHalt('出征索敌失败，已按“停止等人工干预”设置停止，请人工处理后继续')

    def decisive_wait(self):
        self.progress()

    def snapshot(self, filename):
        name=Path(text(filename).replace('\\','/')).name or f'{int(time.time()*1000)}.png'
        if not name.lower().endswith('.png'):name+='.png'
        folder=self.data/'screenshots'/self.task
        folder.mkdir(parents=True,exist_ok=True)
        if self.image is not None:
            ok,data=cv2.imencode('.png',cv2.cvtColor(self.image,cv2.COLOR_RGB2BGR))
            if ok:
                (folder/name).write_bytes(data.tobytes())
                self.snapshots.append(name)
                self.log(f'已保存截图：screenshots/{self.task}/{name}')
        return 1

    def read_record(self):
        try:
            value=json.loads(text(self.read_file(RECORD_FILE.encode()) or b''))
        except ValueError:
            return {}
        if not isinstance(value,dict):return {}
        record={}
        if isinstance(value.get('日期'),str):record['日期']=value['日期']
        for key in ('决战BOSS次数','养成记录'):
            if isinstance(value.get(key),(int,float)) and not isinstance(value.get(key),bool):record[key]=value[key]
        return record

    def to_lua(self, value):
        if isinstance(value,dict):return self.lua.table_from({text(k).encode():self.to_lua(v) for k,v in value.items()})
        if isinstance(value,list):return self.lua.table_from([self.to_lua(v) for v in value])
        return value.encode() if isinstance(value,str) else value

    def from_lua(self, value):
        if hasattr(value,'items'):return {text(k):self.from_lua(v) for k,v in value.items()}
        return text(value) if isinstance(value,bytes) else value

    def read_file(self, filename):
        file=self.file_path(filename)
        return file.read_bytes() if file.is_file() else None

    def write_file(self, filename, content):
        file=self.file_path(filename);file.parent.mkdir(parents=True,exist_ok=True)
        file.write_bytes(content if isinstance(content,bytes) else text(content).encode())
        return True

    def file_path(self, filename):
        name=Path(text(filename).replace('\\','/')).name
        if not name or re.search('账号|注册|密码|token',name,re.I):raise ValueError('不迁移旧平台的账户文件')
        return self.data/'log'/'legacy-files'/name
