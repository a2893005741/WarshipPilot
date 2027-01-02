"""Device frames and original-script execution share a single device I/O owner."""
from copy import deepcopy
import hashlib
import io
import json
import re
import socket
import subprocess
from pathlib import Path
import threading
import time
import uuid
import zipfile

import cv2
import numpy as np
from PIL import Image

from module.base.nemu_ipc import NemuIpcImpl
from module.device.adb_client import Adb, find_adb, mumu12_alias_port
from module.device.device import ScreenSizeError
from module.device.mumu import MuMuInstance
from module.exception import EmulatorNotRunningError
from module.version import VERSION
from module.file_log import redact
from module.logger import Store, atomic_json, atomic_text, now
from module.config.config import Config
from module.stats.store import StatsStore
from module.vision.legacy import ColorProfile, LegacyVision
from module.runtime.controller import TaskController

ADB_RESTART_COOLDOWN = 120
EMULATOR_RESTART_COOLDOWN = 180
EMULATOR_START_TIMEOUT = 120
ADB_CONNECTION_ERRORS = (RuntimeError, subprocess.TimeoutExpired)

SCREENSHOT_DEFAULT, CONTROL_DEFAULT = 'nemu_ipc', 'ADB'  # the pair verified live in v0.4


class FrameRecord(dict):
    """Frame metadata; the PNG is encoded from the RGB frame only when someone reads it."""

    def __init__(self, rgb=None, png=None, **meta):
        super().__init__(meta)
        self.rgb, self._png = rgb, png

    def __getitem__(self, key):
        if key == 'png':
            if self._png is None:
                ok, data = cv2.imencode('.png', cv2.cvtColor(self.rgb, cv2.COLOR_RGB2BGR),
                                        [cv2.IMWRITE_PNG_COMPRESSION, 1])
                if not ok:
                    raise RuntimeError('截图编码失败')
                self._png = data.tobytes()
            return self._png
        return super().__getitem__(key)


LABELS = ("母港", "出征选择", "关卡选择", "舰队准备", "地图节点", "索敌", "阵型", "战斗", "夜战", "结算", "远征", "战役", "演习", "修理", "补给", "弹窗", "未分类")


class Runtime:
    def __init__(self, data: Path, resources: Path):
        self.store = Store(data)
        self.stats = StatsStore(data)
        self.resources = resources
        self.lock = threading.RLock()
        self.io_lock = threading.Lock()
        self._sample_lock = threading.Lock()
        self._last_resource_sample = 0.0
        self._home_detector = None
        self.settings = Config(data)
        self.settings.ensure()
        self.config = self.settings.section("Device")
        self.config["adb_path"] = self.settings.executable("Adb")
        self.config.setdefault('screenshot_method', SCREENSHOT_DEFAULT)
        self.config.setdefault('control_method', CONTROL_DEFAULT)
        self.config.setdefault('mumu_path', '')
        self.config.setdefault('auto_restart_emulator', True)
        self.config.setdefault('auto_restart_game', True)
        self.mumu_instance = None
        self.mumu_start_deadline = 0.0
        self.next_emulator_restart = 0.0
        self.emulator = None
        self.emulator_error = ''
        self.updater = None  # set by gui.py (needs the server's shutdown hook)
        # AzurPilot connects to the configured emulator on start; so do we.
        self.auto_connect_enabled = True
        self.next_connect = 0.0
        self.next_adb_restart = 0.0
        self.connect_error = ''
        self.benchmark = {'running': False, 'kind': '', 'progress': '', 'results': {}, 'error': ''}
        self.legacy = LegacyVision(resources / "assets" / "legacy")
        self.color_profile = ColorProfile.model_validate(self.config.get("color_profile", {}))
        self.color_observing = bool(self.config.get("color_observing", False))
        self.legacy_result = None
        try:
            self.adb = Adb(self.config.get("adb_path") or find_adb(resources))
            self.setup_error = ""
        except RuntimeError as exc:
            self.adb = None
            self.setup_error = str(exc)
        self.frame = None
        self.recent_frames = {}
        self.profile = None
        self.serial = ""  # Re-select and recheck the device after every process restart.
        self.status = "idle"
        self.error = self.setup_error
        self.recognition = {"label": "未分类", "score": None}
        self.stop_event = threading.Event()
        self.wake = threading.Event()
        self.sequence = 0
        self.failures = 0
        self._last_size_fault_time = 0.0
        self.session = None
        self.session_last_hash = ""
        self.session_last_time = 0.0
        self.session_count = 0
        self.automation = TaskController(self)
        self.thread = threading.Thread(target=self._loop, name="frame-acquisition", daemon=True)
        self.store.event(f"舰R助手 v{VERSION} 已启动")
        self.thread.start()

    def save_config(self):
        with self.settings.lock:
            device = {k: v for k, v in self.config.items() if k != "adb_path"}
            self.settings.save_section("Device", device)
            deployment = self.settings.deploy()
            deployment["Adb"]["Executable"] = self.config.get("adb_path", deployment["Adb"]["Executable"])
            self.settings.save_deploy(deployment)

    def state(self):
        with self.lock:
            return {"version": VERSION, "status": self.status, "error": self.error, "serial": self.serial,
                    "legacy": {"profile": self.color_profile.model_dump(), "observing": self.color_observing,
                               "result": deepcopy(self.legacy_result), "stats": self.legacy.catalog["stats"]},
                    "last_serial": self.config.get("serial", ""), "adb_path": self.adb.path if self.adb else "",
                    "frame": {k: v for k, v in self.frame.items() if k != "png"} if self.frame else None,
                    "profile": deepcopy(self.profile), "recognition": self.recognition, "session": deepcopy(self.session),
                    "automation": self.automation.state(),
                    "session_count": self.session_count, "labels": LABELS, "read_only": False,
                    "device": self.device_state(), "connect_error": self.connect_error,
                    "update": self.updater.state() if self.updater else None,
                    "samples_count": len(self.store.samples())}

    def discover(self, path=""):
        with self.io_lock:
            if path:
                if self.serial:
                    raise ValueError("先断开当前设备，再切换 ADB")
                if not Path(path).is_file() or Path(path).name.lower() != "adb.exe":
                    raise ValueError("请填写已存在的 adb.exe 完整路径")
                self.adb = Adb(path)
                self.config["adb_path"] = path
                self.save_config()
            if not self.adb:
                raise ValueError(self.setup_error)
            devices = self.adb.discover()
        self.store.event(f"设备发现完成：{len(devices)} 个安卓实例")
        return devices

    def select(self, serial: str):
        with self.io_lock:
            self._check_device_change()
            self._require_online(serial, self.adb.device_state(serial))
            return self._select(serial)

    def _mumu12_redirect(self, serial):
        """Use the 127.0.0.1:16xxx address when `serial` is a MuMu12 alias (AzurPilot redirects 7555 the same way)."""
        if mumu12_alias_port(serial) is None:
            return serial
        try:
            target = self.adb.mumu12_serial(serial)
        except (RuntimeError, subprocess.TimeoutExpired, OSError):
            target = None
        if target and target != serial:
            self.store.event(f'{serial} 是 MuMu12 实例的兼容地址，改用 {target}')
            return target
        return serial

    def _bind_mumu(self, serial):
        self.mumu_instance = None
        if self.config.get('auto_restart_emulator') is True:
            try:
                self.mumu_instance = MuMuInstance.bind(serial, self.config['mumu_path'])
            except (RuntimeError, OSError, subprocess.TimeoutExpired) as exc:
                self.store.event(f'本次连接无法启用模拟器崩溃恢复：{exc}', 'warning')

    def _select(self, serial, *, automatic=False):
        serial = self._mumu12_redirect(serial)
        profile = self.adb.profile(serial)
        if automatic and self.mumu_start_deadline and self.automation.scheduler and not profile['game_foreground']:
            raise RuntimeError(f'{serial} 已上线，等待舰R进入前台')
        self.mumu_start_deadline = 0.0
        self.adb.input_checked = 0.0
        self._bind_mumu(serial)
        self.open_emulator(serial)
        with self.lock:
            self.serial = serial
            self.profile = profile
            self.frame = None
            self.legacy_result = None
            self.recent_frames.clear()
            self.recognition = {"label": "未分类", "score": None}
            self.session = None
            self.error = self.connect_error = ""
            self.failures = 0
            self.status = "live"
            self.auto_connect_enabled = True
            if self.config.get("serial") != serial:
                self.config["serial"] = serial
                self.save_config()
        self.store.event(f"[设备] 已连接舰R，游戏版本 {profile['version']}")
        self.store.event(f"设备 {serial} · 截图 {self.config['screenshot_method']} · 控制 {self.config['control_method']}", 'debug')
        if self.emulator_error:
            self.store.event(f"[设备] 截图或控制方式初始化失败，请检查设备设置。{self.emulator_error}", 'warning')
        self.wake.set()
        return profile

    @staticmethod
    def _parse_serial(serial):
        serial = serial.strip().replace('：', ':').replace(' ', '')
        if re.fullmatch(r'[0-9]+', serial):
            serial = f'127.0.0.1:{serial}'
        if re.fullmatch(r'emulator-[0-9]+', serial):
            return serial
        match = re.fullmatch(r'127\.0\.0\.1:([0-9]{1,5})', serial)
        if match and 1 <= int(match[1]) <= 65535:
            return f'127.0.0.1:{int(match[1])}'
        raise ValueError('Serial 应为有效的本机端口，例如 127.0.0.1:16416')

    def _configured_serial(self):
        serial = self.config.get('serial', '')
        if not serial.strip():
            return self._detect_serial()
        # Devices chosen from discovery may include USB serials. They are
        # passed as a single argument, never parsed as a network address.
        if not serial.startswith('127.0.0.1:'):
            return serial
        return self._parse_serial(serial)

    def _detect_serial(self):
        """Serial left blank: use the only online instance with the game installed."""
        found = self.adb.game_instances()
        if len(found) == 1:
            self.store.event(f'Serial 未填写，自动选择唯一装有舰R的实例 {found[0]}')
            return found[0]
        if not found:
            raise ValueError('没有找到装有战舰少女R的在线实例，请确认模拟器已启动并开启 ADB 调试')
        raise ValueError(f'找到多个装有舰R的实例：{"、".join(found)}，请在「设备设置」选择一个')

    def _check_device_change(self):
        if self.automation.busy or self.benchmark['running'] or self.automation.update_pending:
            raise ValueError('任务、设备测试或更新进行中，请结束后再操作')
        if not self.adb:
            raise ValueError(self.setup_error or '没有找到 ADB')

    @staticmethod
    def _target_listening(serial):
        host, port = serial.split(':')
        try:
            with socket.create_connection((host, int(port)), timeout=1):
                return True
        except OSError:
            return False

    def _connect_transport(self, serial):
        # ADB connect can exit successfully while its output reports failure.
        if serial.startswith('127.0.0.1:'):
            try:
                self.adb.connect(serial)
            except ADB_CONNECTION_ERRORS:
                pass
        return self.adb.device_state(serial)

    @staticmethod
    def _require_online(serial, state):
        if state == 'unauthorized':
            raise ValueError(f'{serial} 未授权，请在模拟器内确认 ADB 调试授权')
        if state != 'device':
            raise RuntimeError(f'{serial} 未在线，请确认模拟器已启动且 ADB 调试已开启')

    def _release_connection(self):
        with self.lock:
            self._check_device_change()
            self.serial, self.status, self.profile, self.frame = '', 'idle', None, None
            self.legacy_result = None
            self.recent_frames.clear()
            self.recognition = {"label": "未分类", "score": None}
            self.session = None
        # Cached forwards and control streams cannot survive a server restart.
        self.close_emulator()
        self.adb.close()
        self.adb.ipc_failed = ''

    def _restart_adb_service(self, serial):
        self._release_connection()
        self.next_adb_restart = time.monotonic() + ADB_RESTART_COOLDOWN
        self.store.event(f'正在重启共享 ADB 服务并重新连接 {serial}', 'warning')
        try:
            self.adb.restart_service()
        except subprocess.TimeoutExpired as exc:
            raise RuntimeError('重启 ADB 服务超时') from exc

    def _restart_exited_mumu(self, serial):
        # Called only by the automatic reconnect loop, under io_lock. A saved
        # port alone is not evidence that this process ever owned the instance.
        instance = self.mumu_instance
        if (not instance or instance.serial != serial or not self.automation.scheduler
                or self.config.get('auto_restart_emulator') is not True
                or time.monotonic() < self.next_emulator_restart
                or self._target_listening(serial)):
            return
        try:
            if not instance.stopped():
                return
        except (RuntimeError, OSError, subprocess.TimeoutExpired) as exc:
            # Losing access to the manager must not block normal ADB recovery.
            self.store.event(f'无法确认 MuMu 是否退出，仅尝试 ADB 恢复：{exc}', 'warning')
            return
        self._release_connection()
        if self.stop_event.is_set() or not self.automation.scheduler or self.automation.update_pending:
            return
        # A timeout can mean the request was accepted. Disarm until the next
        # verified connection rather than submitting another launch every poll.
        self.mumu_instance = None
        self.next_emulator_restart = time.monotonic() + EMULATOR_RESTART_COOLDOWN
        self.mumu_start_deadline = time.monotonic() + EMULATOR_START_TIMEOUT
        self.store.event(f'MuMu 实例 {instance.index}（{serial}）已退出，正在重新启动模拟器和舰R', 'warning')
        instance.launch()

    def _connect_with_recovery(self, serial, *, automatic=False):
        try:
            state = self._connect_transport(serial)
            if state == 'offline':
                try:
                    self.adb.reconnect(serial)
                except ADB_CONNECTION_ERRORS:
                    pass
                state = self.adb.device_state(serial)
        except ADB_CONNECTION_ERRORS as exc:
            state = None  # The ADB server did not return a device list.
            transport_error = exc
        if automatic and state in ('', 'offline'):
            self._restart_exited_mumu(serial)
            if self.mumu_start_deadline:
                raise RuntimeError(f'等待 MuMu 实例 {serial} 启动')
        can_restart = (state is None or state == 'offline' or
                       (state == '' and serial.startswith('127.0.0.1:') and self._target_listening(serial)))
        if (can_restart and time.monotonic() >= self.next_adb_restart
                and (not self.serial or self.status == 'fault' or self.serial == serial)):
            self._restart_adb_service(serial)
            state = self._connect_transport(serial)
        if state is None:
            raise transport_error
        self._require_online(serial, state)

    def connect_adb(self, serial):
        serial = self._parse_serial(serial)
        if not serial.startswith('127.0.0.1:'):
            raise ValueError('请填写本机 ADB 地址，例如 127.0.0.1:16416')
        with self.io_lock:
            self._check_device_change()
            was_selected = self.serial == serial
            self._connect_with_recovery(serial)
            if was_selected and not self.serial:
                self._select(serial)
        return {'message': f'ADB 设备已在线：{serial}'}

    def restart_adb(self):
        with self.io_lock:
            self._check_device_change()
            serial = self._configured_serial()
            self.auto_connect_enabled = True
            try:
                self._restart_adb_service(serial)
                self._require_online(serial, self._connect_transport(serial))
                self._select(serial)
            except Exception as exc:
                self.connect_error = str(exc)[:200]
                raise
            finally:
                self.next_connect = time.monotonic() + 15
                self.wake.set()
        return {'serial': serial, 'message': f'ADB 已重启，舰R已重新连接：{serial}'}

    def _auto_connect_if_due(self):
        def due():
            return (self.auto_connect_enabled and not self.automation.busy
                    and not self.benchmark['running'] and not self.automation.update_pending
                    and time.monotonic() >= self.next_connect and (not self.serial or self.status == 'fault'))

        if not due():
            return
        with self.io_lock:
            if not due():
                return
            try:
                self._check_device_change()
                if self.mumu_start_deadline and time.monotonic() >= self.mumu_start_deadline:
                    self.mumu_start_deadline = 0.0
                    if self.automation.scheduler:
                        self.automation.control('scheduler-stop')
                        self.store.event('模拟器恢复超时，已停止调度，请检查 MuMu 和舰R前台状态', 'warning')
                serial = self._configured_serial()
                self._connect_with_recovery(serial, automatic=True)
                self._select(serial, automatic=True)
            except Exception as exc:
                message = str(exc)[:200]
                if message != self.connect_error:
                    if self.mumu_start_deadline:
                        self.store.event('模拟器恢复中：' + message)
                    else:
                        self.store.event('自动连接模拟器失败，15 秒后重试：' + message, 'warning')
                self.connect_error = message
            finally:
                self.next_connect = time.monotonic() + (3 if self.mumu_start_deadline else 15)

    def set_serial(self, serial):
        """Save the emulator serial and reconnect to it; blank means auto-detect."""
        serial = self._parse_serial(serial) if serial.strip() else ''
        with self.io_lock, self.lock:
            if self.automation.busy:
                raise ValueError('请先停止当前任务')
            if serial != self.config.get('serial'):
                self.mumu_instance = None
                self.mumu_start_deadline = 0.0
            self.config['serial'] = serial
            self.save_config()
            if self.serial and self.serial != serial:
                self.close_emulator()
                self.serial, self.status, self.profile, self.frame = '', 'idle', None, None
            self.auto_connect_enabled = True
            self.next_connect = 0
            self.connect_error = ''
        self.store.event(f'模拟器 Serial 已设为 {serial}，正在连接' if serial else
                         '模拟器 Serial 已清空，正在自动查找装有舰R的实例')
        self.wake.set()
        return {'serial': serial}

    def control(self, action: str):
        with self.io_lock, self.lock:
            if action == "pause":
                if not self.serial:
                    raise ValueError("请先连接舰R实例")
                self.status = "paused"
                if self.automation.native:
                    self.automation.native.paused.set()
                if self.automation.busy:
                    self.automation.result['status'] = 'paused'
            elif action == "resume":
                if not self.serial:
                    raise ValueError("请先连接舰R实例")
                self.status = "live"
                self.failures = 0
                self.error = ""
            elif action == "disconnect":
                self.auto_connect_enabled = False
                self.mumu_instance = None
                self.mumu_start_deadline = 0.0
                self.automation.scheduler = False
                self.automation.stop('已断开设备并停止任务')
                self.close_emulator()
                self.status = "idle"
                self.serial = ""
                self.profile = None
                self.frame = None
                self.legacy_result = None
                self.recent_frames.clear()
                self.recognition = {"label": "未分类", "score": None}
                self.session = None
            elif action == "refresh":
                if self.status != "live":
                    raise ValueError("请先恢复采集")
            else:
                raise ValueError("未知操作")
        self.store.event({"pause": "已暂停画面采集", "resume": "已恢复画面采集", "disconnect": "已断开设备", "refresh": "请求新截图"}[action])
        self.wake.set()

    def _loop(self):
        while not self.stop_event.is_set():
            self.wake.clear()
            self._auto_connect_if_due()
            if self.automation.native:
                # The native task takes its own screenshots and publishes them.
                with self.lock:
                    self.automation.tick(None)
                self.wake.wait(.2)
                continue
            active = self.automation.vm and self.automation.result['status']=='running'
            if self.status=='live' and active and not self.automation.needs_frame:
                # KeepCapture holds the original frame until the script requests
                # another one. A delay or tap must not force a new ADB screenshot.
                with self.io_lock, self.lock:
                    self.automation.tick(None)
                self.wake.wait(.02)
                continue
            if self.status == "live":
                try:
                    with self.io_lock:
                        if self.status != "live":
                            continue
                        raw, meta = self.capture()
                        with self.lock:
                            if not self.frame or self.frame.get('backend')!=meta.get('backend'):
                                self.store.event('截图方式：'+meta.get('backend','adb_png')+
                                                 (' · '+meta['ipc_error'] if meta.get('ipc_error') else ''), 'debug')
                                if meta.get('ipc_error'):
                                    self.store.event('[设备] 模拟器截图失败，已切换到备用截图方式', 'warning')
                            self.sequence += 1
                            self.frame = FrameRecord(png=raw, id=self.sequence, time=now(), serial=self.serial, **meta)
                            self.recent_frames[self.sequence] = self.frame
                            if len(self.recent_frames) > 8:
                                del self.recent_frames[next(iter(self.recent_frames))]
                            self.error = ""
                            self.failures = 0
                            self._last_size_fault_time = 0.0
                            self.recognition = self.recognize(raw)
                            if self.color_observing:
                                self.legacy_result = self.scan_colors(raw)
                                self.legacy_result.update(frame_id=self.sequence, time=self.frame["time"])
                            self.automation.tick(raw)
                            if self.session and time.monotonic() - self.session_last_time >= 5:
                                digest = hashlib.sha256(raw).hexdigest()
                                if digest != self.session_last_hash:
                                    if self.session_count >= 600:
                                        self.store.event("本批已达 600 张，已停止连续留档", "warning")
                                        self.session = None
                                    else:
                                        folder = self.store.root / "screenshots" / "sessions" / self.session["id"]
                                        stem = f"{self.sequence:07}"
                                        (folder / f"{stem}.png").write_bytes(raw)
                                        atomic_json(folder / f"{stem}.json", {k: v for k, v in self.frame.items() if k != "png"})
                                        self.session_last_hash = digest
                                        self.session_count += 1
                                self.session_last_time = time.monotonic()
                except Exception as exc:
                    with self.lock:
                        self.failures += 1
                        self.error = str(exc)[:500]
                        # Method-level retries are already exhausted for this exception.
                        limit = 1 if isinstance(exc, EmulatorNotRunningError) else 3
                        self.store.event(f"截图失败 ({self.failures}/{limit})：{self.error}", "warning")
                        if self.failures >= limit:
                            self.status = "fault"
                            self.session = None
                            if isinstance(exc, ScreenSizeError):
                                self.next_connect = time.monotonic() + 15
                                if self.automation.vm is not None:
                                    self.automation.legacy_fault(self.error)
                                else:
                                    now_mono = time.monotonic()
                                    if now_mono - self._last_size_fault_time >= 300:
                                        self._last_size_fault_time = now_mono
                                        self.save_fault("截图中断，准备重新连接：" + self.error[:300])
                            else:
                                self.next_connect = 0
                                if self.automation.vm is not None:
                                    self.automation.legacy_fault(self.error)
                                else:
                                    self.save_fault("截图中断，准备重新连接：" + self.error[:300])
            if self.status == "live" and self.frame and time.monotonic() - self._last_resource_sample >= 15:
                self._maybe_sample_home_resources(
                    raw=self.frame.get('png') if getattr(self.frame, 'rgb', None) is None else None,
                    rgb=getattr(self.frame, 'rgb', None),
                )
            active = self.automation.vm and self.automation.result['status']=='running'
            self.wake.wait(.02 if active else self.config.get("interval", 3))

    def start_session(self):
        with self.lock:
            if self.status != "live":
                raise ValueError("请先恢复实时采集")
            self.current_frame()
            if self.session:
                raise ValueError("已有采集批次正在留档")
            self.session = {"id": uuid.uuid4().hex, "time": now(), "serial": self.serial}
            self.session_count = 0
            self.session_last_hash = ""
            self.session_last_time = 0
            folder = self.store.root / "screenshots" / "sessions" / self.session["id"]
            folder.mkdir()
            atomic_json(folder / "session.json", self.session)
        self.store.event("已开始连续留档：每 5 秒最多保存一帧，最多 600 帧")
        self.wake.set()

    def stop_session(self):
        with self.lock:
            self.session = None
        self.store.event("已结束连续留档")

    def current_frame(self, frame_id=None):
        with self.lock:
            if not self.frame:
                raise ValueError("尚未取得截图")
            selected = self.recent_frames.get(frame_id) if frame_id is not None else self.frame
            if not selected:
                raise ValueError("这张画面已过期，请锁定新画面后重新框选")
            return selected

    def save_sample(self, label: str, roi: list[int] | None, frame_id: int, note: str):
        if label not in LABELS:
            raise ValueError("未知页面标签")
        frame = self.current_frame(frame_id)
        if len(self.store.samples()) >= 1000:
            raise ValueError("已达 1000 个页面样本，请先归档数据目录")
        sid = uuid.uuid4().hex
        image = Image.open(io.BytesIO(frame["png"]))
        if roi:
            x, y, width, height = roi
            if min(x, y) < 0 or min(width, height) < 12 or x + width > image.width or y + height > image.height:
                raise ValueError("特征区域必须在截图内，且至少 12×12 像素")
        metadata = {"id": sid, "label": label, "note": note, "time": now(), "roi": roi,
                    "frame": {k: v for k, v in frame.items() if k != "png"}, "profile": deepcopy(self.profile)}
        folder = self.store.root / "screenshots" / "samples" / sid
        folder.mkdir()
        (folder / "screen.png").write_bytes(frame["png"])
        if roi:
            x, y, w, h = roi
            image.crop((x, y, x + w, y + h)).save(folder / "feature.png")
        atomic_json(folder / "metadata.json", metadata)
        with self.store.lock:
            self.store.db.execute("INSERT INTO samples VALUES(?,?,?,?)", (sid, metadata["time"], label, json.dumps(metadata, ensure_ascii=False)))
            self.store.db.commit()
        self.store.event(f"已保存 {label} 样本" + ("及局部特征" if roi else "（未设识别特征）"))
        return metadata

    def recognize(self, raw: bytes):
        image = cv2.imdecode(np.frombuffer(raw, np.uint8), cv2.IMREAD_COLOR)
        if image is None or max(image.shape[:2]) > 8192:
            raise ValueError("无效图片或图片尺寸过大")
        scores = {}
        for sample in self.store.samples()[:100]:
            roi = sample.get("roi")
            if not roi or (sample["frame"]["width"], sample["frame"]["height"]) != (image.shape[1], image.shape[0]):
                continue
            feature = cv2.imdecode(np.fromfile(self.store.root / "screenshots" / "samples" / sample["id"] / "feature.png", np.uint8), cv2.IMREAD_COLOR)
            x, y, w, h = roi
            if feature is None or feature.shape != image[y:y+h, x:x+w].shape:
                continue
            # Fixed-coordinate comparison penalizes blank/low-variance templates as well.
            difference = float(np.mean(cv2.absdiff(image[y:y+h, x:x+w], feature)))
            score = max(0, 1 - difference / 255)
            scores[sample["label"]] = max(scores.get(sample["label"], 0), score)
        ranked = sorted(scores.items(), key=lambda pair: pair[1], reverse=True)
        if not ranked:
            return {"label": "未分类", "score": None, "candidates": []}
        best, score = ranked[0]
        conflict = len(ranked) > 1 and score - ranked[1][1] < 0.03
        return {"label": best if score >= 0.96 and not conflict else "未分类", "score": round(score, 4),
                "conflict": conflict, "candidates": [{"label": label, "score": round(value, 4)} for label, value in ranked[:5]],
                "method": "固定区域像素相似度，仅用于采集核对"}

    def delete_sample(self, sid: str):
        import shutil
        if not any(s["id"] == sid for s in self.store.samples()):
            raise ValueError("样本不存在")
        with self.lock, self.store.lock:
            self.store.db.execute("DELETE FROM samples WHERE id=?", (sid,))
            self.store.db.commit()
            shutil.rmtree(self.store.root / "screenshots" / "samples" / sid)
        self.store.event("已删除页面样本")

    def scan_colors(self, raw):
        try:
            return self.legacy.scan(self.legacy.decode(raw), self.color_profile)
        except ValueError as exc:
            return {"error": str(exc), "candidates": [], "candidate_only": True}

    def save_color_profile(self, profile, observing):
        with self.lock:
            self.color_profile = profile
            self.color_observing = observing
            self.config.update(color_profile=profile.model_dump(), color_observing=observing)
            self.save_config()
            self.legacy_result = self.scan_colors(self.frame["png"]) if self.frame and observing else None
            if self.legacy_result is not None:
                self.legacy_result.update(frame_id=self.frame["id"], time=self.frame["time"])
        self.store.event("已保存颜色核对设置，" + ("实时观察已开启" if observing else "实时观察已关闭"))
        return self.state()["legacy"]

    def save_fault(self, reason: str):
        reason = redact(reason)
        with self.lock:
            fid = uuid.uuid4().hex
            folder = self.store.root / "log" / "error" / fid
            folder.mkdir()
            atomic_json(folder / "state.json", {"reason": reason, "time": now(), "state": self.state()})
            if self.frame:
                (folder / "last-frame.png").write_bytes(self.frame["png"])
            atomic_json(folder / "events.json", self.store.events())
            try:
                atomic_text(folder / 'log.txt', self.store.fault_log(reason))
            except OSError:
                self.store.event('故障日志文本写入失败，可查看故障记录中的历史事件', 'warning')
        self.store.event(f"已保存故障现场：{reason}", "debug")
        return fid

    def refresh_fault_frame(self):
        """在任务锁外尽力补抓一帧最新画面供故障日志保存。"""
        try:
            with self.io_lock:
                if self.status != 'live' or not self.serial or self.emulator is None:
                    return
                raw, meta = self.capture()
            with self.lock:
                self.sequence += 1
                self.frame = FrameRecord(png=raw, id=self.sequence, time=now(), serial=self.serial, **meta)
                self.recent_frames[self.sequence] = self.frame
                if len(self.recent_frames) > 8:
                    del self.recent_frames[next(iter(self.recent_frames))]
        except Exception:
            pass

    def diagnostic(self):
        output = io.BytesIO()
        with zipfile.ZipFile(output, "w", zipfile.ZIP_DEFLATED) as archive:
            archive.writestr("state.json", json.dumps(self.state(), ensure_ascii=False, indent=2))
            archive.writestr("events.json", json.dumps(self.store.events(), ensure_ascii=False, indent=2))
            archive.writestr("color-profile.json", json.dumps({"profile": self.color_profile.model_dump(), "observing": self.color_observing}, ensure_ascii=False, indent=2))
            archive.write(self.legacy.folder / "provenance.json", "legacy-provenance.json")
            if self.frame:
                archive.writestr("last-frame.png", self.frame["png"])
            for folder in ("screenshots/samples", "log/error", "screenshots/sessions", "screenshots/runs"):
                for file in (self.store.root / folder).rglob("*"):
                    if file.is_file():
                        archive.write(file, file.relative_to(self.store.root))
        return output.getvalue()

    # --- device methods (ported AzurPilot screenshot / control backends) ------------
    def device_state(self):
        from module.device.device import CONTROL_METHODS, SCREENSHOT_METHODS
        return {'screenshot_method': self.config['screenshot_method'], 'control_method': self.config['control_method'],
                'mumu_path': self.config['mumu_path'], 'auto_restart_emulator': self.config['auto_restart_emulator'],
                'auto_restart_game': self.config['auto_restart_game'],
                'screenshot_methods': list(SCREENSHOT_METHODS),
                'control_methods': list(CONTROL_METHODS), 'ready': self.emulator is not None,
                'error': self.emulator_error, 'benchmark': deepcopy(self.benchmark)}

    def open_emulator(self, serial):
        """Create the method device for `serial`; on failure the ADB preview keeps working."""
        from module.device.connection import DeviceConfig
        from module.device.device import Device
        self.close_emulator()
        screenshot, control = self.config['screenshot_method'], self.config['control_method']
        if 'nemu_ipc' in (screenshot, control) and NemuIpcImpl.serial_to_id(serial) is None:
            # nemu_ipc only addresses MuMu12 by its 16xxx port; keep running over ADB
            # instead of failing every frame. The saved setting is left unchanged.
            screenshot = 'ADB' if screenshot == 'nemu_ipc' else screenshot
            control = 'ADB' if control == 'nemu_ipc' else control
            self.store.event(f'{serial} 不是 MuMu12 的 127.0.0.1:16xxx 地址，nemu_ipc 本次改用 ADB', 'warning')
        try:
            self.emulator = Device(DeviceConfig(
                Emulator_Serial=serial, Emulator_ScreenshotMethod=screenshot,
                Emulator_ControlMethod=control, EmulatorInfo_path=self.config['mumu_path'],
                AdbExecutable=self.adb.path if self.adb else ''))
            self.emulator_error = ''
        except Exception as exc:
            self.emulator, self.emulator_error = None, f'{type(exc).__name__}: {exc}'[:300]

    def close_emulator(self):
        if self.emulator is not None:
            try:
                self.emulator.release()
            except Exception:
                pass
        self.emulator = None

    def capture(self):
        """One preview/legacy frame: the configured method if available, else ADB PNG."""
        if self.emulator is None:
            return self.adb.screenshot(self.serial)
        started = time.monotonic()
        rgb = self.emulator.screenshot()
        cost = round((time.monotonic() - started) * 1000, 1)
        png = FrameRecord(rgb=rgb)['png']
        return png, {'width': rgb.shape[1], 'height': rgb.shape[0],
                     'backend': self.emulator.config.Emulator_ScreenshotMethod, 'capture_ms': cost,
                     'latency_ms': round((time.monotonic() - started) * 1000)}

    def publish_frame(self, rgb, **meta):
        """Native tasks publish every frame they decide on, for the live preview."""
        with self.lock:
            self.sequence += 1
            self.frame = FrameRecord(rgb=rgb, id=self.sequence, time=now(), serial=self.serial,
                                     width=rgb.shape[1], height=rgb.shape[0], **meta)
            self.recent_frames[self.sequence] = self.frame
            if len(self.recent_frames) > 8:
                del self.recent_frames[next(iter(self.recent_frames))]
        self._maybe_sample_home_resources(rgb=rgb)

    def _maybe_sample_home_resources(self, rgb=None, raw=None):
        """Passively record 港区 top-bar resources at most once every 15 seconds."""
        stats = getattr(self, 'stats', None)
        if stats is None:
            return
        with self._sample_lock:
            now_mono = time.monotonic()
            if now_mono - self._last_resource_sample < 15:
                return
            self._last_resource_sample = now_mono
        try:
            if rgb is None and raw is not None:
                arr = cv2.imdecode(np.frombuffer(raw, np.uint8), cv2.IMREAD_COLOR)
                if arr is None:
                    return
                rgb = cv2.cvtColor(arr, cv2.COLOR_BGR2RGB)
            if rgb is None or rgb.shape[:2] != (720, 1280):
                return
            if self._home_detector is None:
                from module.ui.pages import PageDetector
                self._home_detector = PageDetector(self.resources / 'assets' / 'pages.json')
            from module.stats.ocr import is_resource_detail_popup, read_home_resources, read_resource_detail_exact
            if is_resource_detail_popup(rgb):
                reading = read_resource_detail_exact(rgb)
                if reading is not None:
                    stats.record_snapshot(
                        reading.fuel,
                        reading.ammo,
                        reading.steel,
                        reading.bauxite,
                        precision='exact',
                        source='resource_detail',
                        raw_texts=reading.raw_texts,
                    )
                return
            if self._home_detector.detect(rgb) != '港区':
                return
            reading = read_home_resources(rgb)
            if reading is not None:
                stats.record_snapshot(
                    reading.fuel,
                    reading.ammo,
                    reading.steel,
                    reading.bauxite,
                    precision=reading.precision,
                    source='home_header',
                    raw_texts=reading.raw_texts,
                )
        except Exception:
            pass

    def sample_exact_resources(self) -> dict:
        """Click 港区 resource bar to open 资源产量 popup and record exact integer balances."""
        stats = getattr(self, 'stats', None)
        if stats is None:
            raise ValueError('统计服务未初始化')
        from module.stats.ocr import (
            HOME_RESOURCE_CLICK_POS,
            RESOURCE_DETAIL_CLOSE_POS,
            is_resource_detail_popup,
            read_resource_detail_exact,
        )
        from module.ui.pages import PageDetector

        with self.io_lock:
            if not self.serial or self.status != 'live' or self.emulator is None:
                raise ValueError('请先连接舰R并恢复实时画面')
            if self.automation.busy or self.benchmark['running'] or self.automation.update_pending:
                raise ValueError('任务、设备测试或更新进行中，请稍后再试')
            if self._home_detector is None:
                self._home_detector = PageDetector(self.resources / 'assets' / 'pages.json')

            def snap():
                rgb = self.emulator.screenshot()
                self.publish_frame(rgb, backend=self.emulator.config.Emulator_ScreenshotMethod)
                return rgb

            rgb = snap()
            reading = None
            opened_by_us = False
            if is_resource_detail_popup(rgb):
                reading = read_resource_detail_exact(rgb)
            else:
                if self._home_detector.detect(rgb) != '港区':
                    raise ValueError('游戏当前不在港区，请先回到港区后再读取精确库存')
                self.adb.ensure_input_ready(self.serial)
                self.emulator.click(*HOME_RESOURCE_CLICK_POS)
                opened_by_us = True
                for _ in range(12):
                    time.sleep(0.25)
                    rgb = snap()
                    if is_resource_detail_popup(rgb):
                        reading = read_resource_detail_exact(rgb)
                        if reading is not None:
                            break
            if opened_by_us:
                try:
                    self.emulator.click(*RESOURCE_DETAIL_CLOSE_POS)
                    for _ in range(8):
                        time.sleep(0.25)
                        after = snap()
                        if not is_resource_detail_popup(after):
                            break
                except Exception:
                    pass
            if reading is None:
                raise RuntimeError('未能读取资源产量详情弹窗，请确认游戏画面正常')

            stats.record_snapshot(
                reading.fuel,
                reading.ammo,
                reading.steel,
                reading.bauxite,
                precision='exact',
                source='resource_detail',
                raw_texts=reading.raw_texts,
                min_interval_seconds=0,
            )
            self.store.event(
                f'资源统计 · 精确库存：油 {reading.fuel:,} · 弹 {reading.ammo:,} · '
                f'钢 {reading.steel:,} · 铝 {reading.bauxite:,}'
            )
            return {
                'fuel': reading.fuel,
                'ammo': reading.ammo,
                'steel': reading.steel,
                'bauxite': reading.bauxite,
                'precision': 'exact',
                'source': 'resource_detail',
            }

    def save_device_settings(self, screenshot_method, control_method, mumu_path, auto_restart_emulator=None,
                             auto_restart_game=None):
        from module.device.device import CONTROL_METHODS, SCREENSHOT_METHODS
        if screenshot_method not in SCREENSHOT_METHODS or control_method not in CONTROL_METHODS:
            raise ValueError('未知的截图或控制方式')
        if auto_restart_emulator is not None and not isinstance(auto_restart_emulator, bool):
            raise ValueError('模拟器崩溃恢复必须为布尔值')
        if auto_restart_game is not None and not isinstance(auto_restart_game, bool):
            raise ValueError('异常自动重启游戏必须为布尔值')
        if mumu_path and not Path(mumu_path).exists():
            raise ValueError('MuMu 路径不存在')
        with self.io_lock:
            if self.automation.busy or self.benchmark['running'] or self.automation.update_pending:
                raise ValueError('任务或测试运行中，不能切换方式')
            with self.lock:
                if auto_restart_emulator is not None:
                    self.config['auto_restart_emulator'] = auto_restart_emulator
                if auto_restart_game is not None:
                    self.config['auto_restart_game'] = auto_restart_game
                if not self.config['auto_restart_emulator'] or mumu_path != self.config['mumu_path']:
                    self.mumu_instance = None
                    self.mumu_start_deadline = 0.0
                self.config.update(screenshot_method=screenshot_method, control_method=control_method,
                                   mumu_path=mumu_path)
                self.save_config()
            if self.serial and self.status != 'fault':
                self._bind_mumu(self.serial)
                self.open_emulator(self.serial)
        self.store.event(f'设备方式：截图 {screenshot_method} · 控制 {control_method}'
                         + (f' · 初始化失败：{self.emulator_error}' if self.emulator_error else ''))
        return self.device_state()

    def start_benchmark(self, kind, methods):
        """Screenshot tests send no input; click tests switch 出征 tabs (user-started only)."""
        from module.device import benchmark
        from module.device.device import CONTROL_METHODS, SCREENSHOT_METHODS
        allowed = SCREENSHOT_METHODS if kind == 'screenshot' else CONTROL_METHODS if kind == 'click' else ()
        if not allowed:
            raise ValueError('未知测试类型')
        methods = [m for m in methods if m in allowed] or list(allowed)
        with self.io_lock, self.lock:
            if self.emulator is None:
                raise ValueError('请先连接舰R实例' + (f'（{self.emulator_error}）' if self.emulator_error else ''))
            if self.automation.busy or self.benchmark['running'] or self.automation.update_pending:
                raise ValueError('任务或测试运行中')
            if kind == 'click':
                self.adb.ensure_input_ready(self.serial)
            self.benchmark.update(running=True, kind=kind, progress='准备中', error='')
            previous = self.status
            self.status = 'paused'  # keep the preview loop off the device during the test

        def worker():
            from module.ui.pages import PageDetector
            detector = PageDetector(self.resources / 'assets' / 'pages.json')

            def progress(text):
                self.benchmark['progress'] = text

            try:
                with self.io_lock:
                    if kind == 'screenshot':
                        results = benchmark.benchmark_screenshot(self.emulator, methods, detector, progress=progress)
                    else:
                        results = benchmark.benchmark_click(self.emulator, methods, detector, progress=progress)
                best = benchmark.recommend(results)
                with self.lock:
                    self.benchmark['results'][kind] = {'time': now(), 'results': benchmark.to_json(results),
                                                       'recommended': best}
                self.store.event(f'{"截图" if kind == "screenshot" else "点击"}测试完成，推荐 {best or "无可用方式"}')
            except Exception as exc:
                self.benchmark['error'] = f'{type(exc).__name__}: {exc}'[:500]
                self.store.event('设备方式测试失败：' + self.benchmark['error'], 'warning')
            finally:
                with self.lock:
                    self.benchmark.update(running=False, progress='')
                    if self.status == 'paused':
                        self.status = previous
                self.wake.set()

        threading.Thread(target=worker, name=f'benchmark-{kind}', daemon=True).start()
        self.store.event(f'开始{"截图" if kind == "screenshot" else "点击"}方式测试：{", ".join(methods)}')
        return self.device_state()

    def close(self):
        if self.stop_event.is_set():
            return
        self.stop_event.set()
        self.wake.set()
        self.thread.join(timeout=25)
        if self.automation.native:
            self.automation.native.stop('后台退出')
        self.close_emulator()
        if not self.thread.is_alive():
            if self.adb:self.adb.close()
            self.store.close()
            if getattr(self, 'stats', None) is not None:
                self.stats.close()
