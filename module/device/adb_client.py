"""ADB is always executed as an argument array; screenshot bytes never cross a shell."""
import io
import os
from pathlib import Path
import re
import shutil
import socket
import subprocess
import time
from concurrent.futures import ThreadPoolExecutor

import cv2
import numpy as np
from PIL import Image

from module.base.nemu_ipc import NemuIpcImpl
from module.device.compat import DICT_PACKAGE_TO_ACTIVITY

GAME_PACKAGE = "com.huanmeng.zhanjian2"
OLD_PACKAGE = "com.mcmpnknkmcmlmkno.shipwarrliverfree"


MUMU12_FIRST_PORT, MUMU12_PORT_STEP, MUMU12_INSTANCES = 16384, 32, 32


def mumu12_alias_port(serial: str) -> int | None:
    """ADB port of a serial MuMu12 may also expose an instance under, else None.

    Besides 127.0.0.1:16384+32*N, MuMu12 instances can appear as
    emulator-5554+2N / 127.0.0.1:5555+2N (ADB's local emulator scan) or the
    legacy 127.0.0.1:7555. nemu_ipc and the MuMu checks need the 16xxx address.
    """
    match = re.fullmatch(r"emulator-([0-9]+)", serial)
    if match:
        port = int(match[1]) + 1
    else:
        match = re.fullmatch(r"127\.0\.0\.1:([0-9]{1,5})", serial)
        port = int(match[1]) if match else 0
    if port == 7555 or 5555 <= port <= 5555 + 2 * MUMU12_INSTANCES:
        return port
    return None


def _listening(port: int) -> bool:
    try:
        with socket.create_connection(("127.0.0.1", port), timeout=0.5):
            return True
    except OSError:
        return False


def mumu12_listening_ports() -> list[int]:
    ports = [MUMU12_FIRST_PORT + MUMU12_PORT_STEP * i for i in range(MUMU12_INSTANCES)]
    # Closed loopback ports take ~2 s to refuse on Windows; probe in parallel.
    with ThreadPoolExecutor(max_workers=len(ports)) as pool:
        return [p for p, ok in zip(ports, pool.map(_listening, ports)) if ok]


def find_adb(root: Path) -> str:
    candidates = [str(root / ".venv" / "adb" / "adb.exe"), str(root / "adb" / "adb.exe"), os.getenv("WARSHIPPILOT_ADB", ""),
                  r"D:\MuMu\MuMuPlayer\nx_main\adb.exe", r"C:\adb\adb.exe", shutil.which("adb")]
    for path in candidates:
        if path and Path(path).is_file():
            return path
    raise RuntimeError("没有找到 ADB，请在设备页填写 MuMu 的 adb.exe 完整路径")


class Adb:
    def __init__(self, path: str):
        self.path = path
        self.input_checked = 0.
        self.ipc = None
        self.ipc_failed = ''

    def run(self, *args: str, timeout: float = 15) -> bytes:
        result = subprocess.run([self.path, *args], capture_output=True, timeout=timeout,
                                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        if result.returncode:
            raise RuntimeError(result.stderr.decode("utf-8", errors="replace").strip()[:500] or "ADB 执行失败")
        return result.stdout

    def shell(self, serial: str, *args: str) -> str:
        return self.run("-s", serial, "shell", *args).decode("utf-8", errors="replace").strip()

    def is_game_foreground(self, serial: str, package: str = GAME_PACKAGE) -> bool:
        """检查目标游戏应用当前是否位于前台。"""
        activity = self.shell(serial, 'dumpsys', 'activity', 'activities')
        return any(package + '/' in line for line in activity.splitlines() if 'ResumedActivity' in line)

    def stop_app(self, serial: str, package: str = GAME_PACKAGE) -> None:
        """通过 am force-stop 强制停止目标游戏。"""
        self.input_checked = 0.0
        self.shell(serial, 'am', 'force-stop', package)

    def start_app(self, serial: str, package: str = GAME_PACKAGE) -> None:
        """优先通过 am start 启动游戏，失败时回退 monkey。"""
        self.input_checked = 0.0
        activity = DICT_PACKAGE_TO_ACTIVITY.get(package)
        if activity:
            out = self.shell(
                serial, 'am', 'start', '-a', 'android.intent.action.MAIN',
                '-c', 'android.intent.category.LAUNCHER', '-n', f'{package}/{activity}'
            )
            if 'Error:' not in out and 'Permission Denial' not in out:
                return
        out = self.shell(
            serial, 'monkey', '-p', package, '-c', 'android.intent.category.LAUNCHER', '--pct-syskeys', '0', '1'
        )
        if 'No activities found' in out or 'inaccessible' in out:
            raise RuntimeError(f'无法启动游戏 {package}：{out[:200]}')

    def ensure_input_ready(self, serial):
        # Any connected instance may receive input, but only while the game is
        # in front and no other automation (old script / probes) runs on it.
        if time.monotonic()-self.input_checked<2:
            return
        if not self.is_game_foreground(serial):
            raise RuntimeError('舰R不在前台，已停止输入')
        processes=self.shell(serial,'ps','-A','-o','ARGS')
        if OLD_PACKAGE in processes or 'frida-server' in processes:
            raise RuntimeError('旧脚本或提取工具仍在运行，不能同时接管输入')
        self.input_checked=time.monotonic()

    def click(self, serial, x, y):
        # Adapted from ALAS Adb.click_adb: input is not retried after an ambiguous failure.
        self.shell(serial,'input','tap',str(int(x)),str(int(y)))

    def swipe(self, serial, x1, y1, x2, y2, duration):
        # Adapted from ALAS Adb.swipe_adb, milliseconds retained from original SWIPEEX.
        self.shell(serial,'input','swipe',*[str(int(v)) for v in (x1,y1,x2,y2,duration)])

    def _devices(self):
        for line in self.run("devices", "-l").decode("utf-8", errors="replace").splitlines():
            parts = line.split(maxsplit=2)
            if len(parts) >= 2 and not line.startswith(("List of devices", "*")):
                yield parts[0], parts[1], parts[2] if len(parts) == 3 else ""

    def device_state(self, serial: str) -> str:
        return next((state for name, state, _ in self._devices() if name == serial), "")

    def discover(self) -> list[dict]:
        devices = []
        for serial, state, detail in self._devices():
            item = {"serial": serial, "state": state, "detail": detail, "game_installed": False}
            if state == "device":
                try:
                    item["game_installed"] = ("package:" + GAME_PACKAGE) in self.shell(serial, "pm", "list", "packages", GAME_PACKAGE).splitlines()
                    item["size"] = self.shell(serial, "wm", "size")
                except (RuntimeError, subprocess.TimeoutExpired) as exc:
                    item["error"] = str(exc)
            devices.append(item)
        return devices

    def connect(self, serial: str) -> str:
        if not re.fullmatch(r"127\.0\.0\.1:[0-9]{1,5}", serial) or not 1 <= int(serial.split(":")[1]) <= 65535:
            raise ValueError("请填写本机 MuMu 地址，例如 127.0.0.1:16416")
        return self.run("connect", serial).decode("utf-8", errors="replace").strip()

    def reconnect(self, serial: str):
        """Refresh only the selected emulator transport."""
        if serial.startswith("127.0.0.1:"):
            self.run("disconnect", serial)
            self.connect(serial)
        else:
            self.run("-s", serial, "reconnect")

    def boot_id(self, serial: str) -> str:
        return self.shell(serial, "cat", "/proc/sys/kernel/random/boot_id")

    def mumu12_serial(self, serial: str) -> str | None:
        """The 127.0.0.1:16xxx address of the same MuMu12 instance as `serial`, if any.

        Candidates are verified by boot_id, so another emulator (LDPlayer also
        uses emulator-55xx) or another MuMu instance is never picked.
        """
        port = mumu12_alias_port(serial)
        if port is None:
            return None
        listening = mumu12_listening_ports()
        if port != 7555:  # emulator-5554+2N is usually instance N; try it first.
            guess = MUMU12_FIRST_PORT + MUMU12_PORT_STEP * ((port - 5555) // 2)
            listening.sort(key=lambda p: p != guess)
        if not listening:
            return None
        identity = self.boot_id(serial)
        if not identity:
            return None
        for p in listening:
            candidate = f"127.0.0.1:{p}"
            try:
                self.connect(candidate)
                if self.device_state(candidate) == "device" and self.boot_id(candidate) == identity:
                    return candidate
            except (RuntimeError, subprocess.TimeoutExpired):
                continue
        return None

    def game_instances(self) -> list[str]:
        """One online serial per emulator instance with the game installed.

        Listening MuMu12 ports are connected first so their 16xxx address is
        listed; aliases of one instance (same boot_id) collapse to it.
        """
        for port in mumu12_listening_ports():
            try:
                self.connect(f"127.0.0.1:{port}")
            except (RuntimeError, subprocess.TimeoutExpired):
                pass
        groups = {}
        for item in self.discover():
            if item["state"] != "device" or not item["game_installed"]:
                continue
            try:
                identity = self.boot_id(item["serial"]) or item["serial"]
            except (RuntimeError, subprocess.TimeoutExpired):
                identity = item["serial"]
            groups.setdefault(identity, []).append(item["serial"])
        return [min(serials, key=lambda s: mumu12_alias_port(s) is not None) for serials in groups.values()]

    def restart_service(self):
        """Restart the shared server addressed by this ADB client."""
        self.input_checked = 0.
        self.run("kill-server", timeout=20)
        self.run("start-server", timeout=20)

    def profile(self, serial: str) -> dict:
        packages = self.shell(serial, "pm", "list", "packages", GAME_PACKAGE)
        if ("package:" + GAME_PACKAGE) not in packages.splitlines():
            raise ValueError("这个实例没有安装战舰少女R，请选择舰R实例")
        activity = self.shell(serial, "dumpsys", "activity", "activities")
        resumed = [line.strip() for line in activity.splitlines() if "ResumedActivity" in line]
        package = self.shell(serial, "dumpsys", "package", GAME_PACKAGE)
        version = re.search(r"versionName=(.*)", package)
        # pidof returns exit status 1 when the legacy app is stopped.
        try:
            legacy = self.shell(serial, "pidof", OLD_PACKAGE)
        except RuntimeError:
            legacy = ""
        return {"serial": serial, "package": GAME_PACKAGE, "version": version.group(1).strip() if version else "未读取",
                "android_size": self.shell(serial, "wm", "size"), "foreground": resumed,
                "game_foreground": any(GAME_PACKAGE + "/" in line for line in resumed),
                "legacy_running": bool(legacy), "model": self.shell(serial, "getprop", "ro.product.model")}

    def screenshot(self, serial: str) -> tuple[bytes, dict]:
        start = time.monotonic()
        if serial=='127.0.0.1:16416' and not self.ipc_failed:
            try:
                if self.ipc is None:
                    folder=os.getenv('WARSHIPPILOT_MUMU',r'D:\MuMu\MuMuPlayer')
                    self.ipc=NemuIpcImpl(folder,NemuIpcImpl.serial_to_id(serial),display_id=0)
                capture_started=time.monotonic()
                rgba=self.ipc.screenshot(timeout=2)
                capture_ms=round((time.monotonic()-capture_started)*1000,1)
                # Same color conversion and vertical flip as ALAS screenshot_nemu_ipc.
                bgr=cv2.flip(cv2.cvtColor(rgba,cv2.COLOR_RGBA2BGR),0)
                height,width=bgr.shape[:2]
                if (width,height)!=(1280,720):
                    raise RuntimeError(f'IPC画面尺寸不是1280×720：{width}×{height}')
                ok,png=cv2.imencode('.png',bgr,[cv2.IMWRITE_PNG_COMPRESSION,1])
                if not ok:raise RuntimeError('IPC图像编码失败')
                return png.tobytes(),{'width':width,'height':height,'backend':'nemu_ipc',
                                     'capture_ms':capture_ms,'latency_ms':round((time.monotonic()-start)*1000)}
            except Exception as exc:
                self.ipc_failed=str(exc)[:300]
        raw = self.run("-s", serial, "exec-out", "screencap", "-p", timeout=20)
        with Image.open(io.BytesIO(raw)) as im:
            im.load()
            width, height = im.size
        return raw, {"width": width, "height": height, "backend":"adb_png", "ipc_error":self.ipc_failed,
                     "latency_ms": round((time.monotonic() - start) * 1000)}

    def close(self):
        if self.ipc:
            try:self.ipc.disconnect()
            except Exception:pass
            self.ipc=None
