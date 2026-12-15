"""Bind a live game device to one MuMuManager instance before it goes offline."""
from dataclasses import dataclass
import json
import os
from pathlib import Path
import subprocess

from module.base.nemu_ipc import NemuIpcImpl
from module.device.adb_client import GAME_PACKAGE, MUMU12_FIRST_PORT, MUMU12_PORT_STEP
from module.device.method.nemu_ipc import find_mumu_folders


def _manager(configured: str) -> Path:
    explicit = configured or os.getenv('WARSHIPPILOT_MUMU', '')
    managers = set()
    for folder in find_mumu_folders(configured):
        root = Path(folder).resolve()
        if root.drive.startswith('\\\\') or (explicit and not Path(explicit).resolve().is_relative_to(root)):
            continue  # Never fall back to another installation for process control.
        for sub in ('nx_main', 'shell'):
            exe = root / sub / 'MuMuManager.exe'
            if exe.is_file() and exe.resolve().is_relative_to(root):
                managers.add(exe)
                break
    if len(managers) != 1:
        raise RuntimeError('无法确定唯一的 MuMuManager.exe，请检查「设备」中的 MuMu 安装目录')
    return managers.pop()


@dataclass(frozen=True)
class MuMuInstance:
    serial: str
    manager: Path
    index: int
    created: str = ''

    def _run(self, *args):
        result = subprocess.run([str(self.manager), *args], cwd=self.manager.parent,
                                capture_output=True, timeout=10,
                                creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
        if result.returncode:
            raise RuntimeError(f'MuMuManager {args[0]} 失败，退出码 {result.returncode}')
        return result.stdout

    def _info(self):
        key = str(self.index)
        raw = self._run('info', '-v', key)
        try:
            data = json.loads(raw[raw.index(b'{'):].decode('utf-8', errors='replace'))
        except ValueError as exc:
            raise RuntimeError('无法解析 MuMuManager 实例状态') from exc
        info = data.get(key, data) if isinstance(data, dict) else None
        if (not isinstance(info, dict) or str(info.get('index')) != key
                or info.get('error_code', 0) or info.get('errcode', 0)
                or (self.created and str(info.get('created_timestamp')) != self.created)):
            raise RuntimeError(f'无法确认 MuMu 实例 {key} 的身份或状态')
        return info

    @classmethod
    def bind(cls, serial, configured):
        index = NemuIpcImpl.serial_to_id(serial)
        if index is None or not serial.startswith('127.0.0.1:'):
            return None
        manager = _manager(configured)
        info = cls(serial, manager, index)._info()
        port = info.get('adb_port') or MUMU12_FIRST_PORT + MUMU12_PORT_STEP * index
        if info.get('is_process_started') is not True or serial != f'127.0.0.1:{port}':
            raise RuntimeError(f'MuMu 实例 {index} 的运行状态或端口与 {serial} 不符')
        return cls(serial, manager, index, str(info.get('created_timestamp') or ''))

    def stopped(self):
        info = self._info()
        return info.get('is_process_started') is False and info.get('is_android_started') is False

    def launch(self):
        # Launch is non-destructive even if the user started it between checks.
        self._run('control', '-v', str(self.index), 'launch', '-pkg', GAME_PACKAGE)
