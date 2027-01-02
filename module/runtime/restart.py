"""Native game restart and automated re-entry to 港区."""
from dataclasses import dataclass, field
import logging
import time

from module.base.page import Page
from module.base.timer import Timer
from module.device.device import ScreenSizeError
from module.exception import RequestHumanTakeover
from module.ui.navigation import GameStuckError, PAGES, UI

log = logging.getLogger('warship.restart')


@dataclass
class RestartResult:
    arrived: bool = False
    pages: list[str] = field(default_factory=list)


class GameRestart:
    """Force-stop and relaunch 战舰少女R, then navigate back to 港区."""

    def __init__(
        self,
        device,
        detector=None,
        handlers=None,
        sleep=time.sleep,
        log=None,
        stop_wait=2.0,
        foreground_timeout=30.0,
        foreground_interval=1.5,
        settle_wait=2.0,
        timeout=180.0,
        interval=1.5,
        enter_wait=3.0,
        confirm_frames=2,
        confirm_wait=1.0,
        repeat_limit=10,
        foreground_check_interval=10,
        transient_size_window=10.0,
        transient_size_limit=3,
    ):
        self.device = device
        self.sleep = sleep
        self.log = log or (lambda msg: globals()['log'].info('%s', msg))
        self.stop_wait = stop_wait
        self.foreground_timeout = foreground_timeout
        self.foreground_interval = foreground_interval
        self.settle_wait = settle_wait
        self.timeout = timeout
        self.interval = interval
        self.enter_wait = enter_wait
        self.confirm_frames = confirm_frames
        self.confirm_wait = confirm_wait
        self.repeat_limit = repeat_limit
        self.foreground_check_interval = foreground_check_interval
        self.transient_size_window = transient_size_window
        self.transient_size_limit = transient_size_limit
        self.result = RestartResult()
        self.ui = UI(device, detector=detector, handlers=handlers, interval=interval, sleep=sleep)

    def _record_page(self, page: str | None):
        if page and (not self.result.pages or self.result.pages[-1] != page):
            self.result.pages.append(page)

    def _wait_for_foreground(self):
        deadline = Timer(self.foreground_timeout).start()
        while not self.device.app_is_foreground():
            if deadline.reached():
                raise RuntimeError('重启游戏超时：战舰少女R未进入前台')
            self.sleep(self.foreground_interval)

    def run(self) -> RestartResult:
        self.log('正在强制停止战舰少女R')
        self.device.app_stop()
        if self.stop_wait > 0:
            self.sleep(self.stop_wait)

        self.log('正在重新启动战舰少女R')
        self.device.app_start()
        started_at = time.monotonic()

        self._wait_for_foreground()
        self.log('战舰少女R已进入前台，等待进入港区')
        if self.settle_wait > 0:
            self.sleep(self.settle_wait)

        Page.init_connection(PAGES['港区'])
        deadline = Timer(self.timeout).start()
        home_hits = 0
        unknown_streak = 0
        last_action = None
        repeats = 0
        transient_size_errors = 0

        while True:
            try:
                self.ui.screenshot()
            except ScreenSizeError as exc:
                if (
                    time.monotonic() - started_at <= self.transient_size_window
                    and transient_size_errors < self.transient_size_limit
                ):
                    transient_size_errors += 1
                    self.log(f'启动阶段检测到瞬态画面尺寸变化，稍后重试（{transient_size_errors}/{self.transient_size_limit}）：{exc}')
                    self.sleep(self.interval)
                    continue
                raise

            current = self.ui.get_current_page()
            self._record_page(current)

            if current == '港区':
                home_hits += 1
                unknown_streak = 0
                last_action = None
                repeats = 0
                if home_hits >= self.confirm_frames:
                    self.result.arrived = True
                    self.log('重启完成，已确认进入港区')
                    return self.result
                self.sleep(self.confirm_wait)
                continue

            home_hits = 0
            if deadline.reached():
                raise GameStuckError(
                    f'重启游戏超时（{int(self.timeout)}秒）：未进入港区，当前页面 {current or "未识别"}'
                )

            if current == '账号登录':
                raise RequestHumanTakeover('重启游戏后停在账号登录界面，请手动登录后重新启动调度')

            page = PAGES.get(current)
            if page is not None and page.parent is not None:
                button = page.links[page.parent]
                action = (current, button.name)
                self.ui.click(button, reason=f'{current} -> {page.parent.name}')
                unknown_streak = 0
            elif current is not None and self.ui.handle_default(current):
                action = (current, 'default')
                unknown_streak = 0
            elif (ev := self.ui.handle_event_exit()) is not None:
                action = (ev, 'event_exit')
                unknown_streak = 0
            else:
                action = None
                unknown_streak += 1
                if (
                    self.foreground_check_interval > 0
                    and unknown_streak % self.foreground_check_interval == 0
                    and not self.device.app_is_foreground()
                ):
                    raise RuntimeError('重启后战舰少女R已退到后台或闪退')

            repeats = repeats + 1 if action is not None and action == last_action else 0
            last_action = action
            if repeats >= self.repeat_limit:
                raise GameStuckError(f'重启进港时在{current}重复点击{action[1]} {repeats + 1}次无变化')

            if current == '进入游戏' and action is not None:
                wait = max(self.interval, self.enter_wait) if self.enter_wait else self.interval
            else:
                wait = self.interval
            self.sleep(wait)
