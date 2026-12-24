"""Daily UTF-8 logs shared by the worker, its supervisor and the installer.

Keep this module standard-library only. Importing it must not create any files.
"""
from contextlib import contextmanager
from datetime import datetime
import logging
from pathlib import Path
import re
import threading


KEEP_COUNT = 7
_SECRET = re.compile(
    r"""(?i)(\b(?:key|accesscode|password|token|secret|authorization|access_token|"""
    r"""(?:AP|ALAS)_WEBUI_TRUST_SECRET|访问码|密码|令牌)['"]?\s*[:=：]\s*"""
    r"""(?:bearer\s+)?)(?:"[^"\n]*"|'[^'\n]*'|[^\s&,;]+)"""
)


def redact(message):
    message = re.sub(r'(https?://)[^/\s]+@', r'\1***@', str(message))
    return _SECRET.sub(r'\1***', message)


def format_line(moment, level, message):
    stamp = moment.strftime('%Y-%m-%d %H:%M:%S.%f')[:-3]
    return f'{stamp} | {level.upper()} | {redact(message)}\n'


class DailyLogs:
    def __init__(self, root):
        self.folder = Path(root) / 'log'
        self.days = {}
        self.lock = threading.Lock()

    def write(self, name, message, level='info', *, moment=None):
        local = (moment or datetime.now()).astimezone()
        day = local.date()
        path = self.folder / f'{day}_{name}.txt'
        try:
            with self.lock:
                if self.days.get(name) != day:
                    self.folder.mkdir(parents=True, exist_ok=True)
                with path.open('a', encoding='utf-8', errors='replace') as stream:
                    stream.write(format_line(local, level, message))
                if self.days.get(name) != day:
                    self.days[name] = day
                    self._archive(name, day)
        except OSError as exc:
            # Report outside the file lock; a logging handler may be waiting for it.
            logging.getLogger('warship.file_log').warning('无法写入或归档 %s：%s', path.name, exc)

    def _archive(self, name, day):
        suffix = f'_{name}.txt'
        paths = sorted(p for p in self.folder.glob('????-??-??' + suffix)
                       if p.name[:10] <= str(day) and p.is_file() and not p.is_symlink()
                       and re.fullmatch(r'\d{4}-\d{2}-\d{2}', p.name[:10]))
        for path in paths[:-KEEP_COUNT]:
            backup = self.folder / 'bak' / path.name
            backup.parent.mkdir(exist_ok=True)
            if not backup.exists():
                path.rename(backup)


class _WorkerHandler(logging.Handler):
    def __init__(self, files):
        super().__init__()
        self.files = files

    def emit(self, record):
        if record.name == 'warship.file_log':
            return
        try:
            name = 'webui' if record.name.startswith(('warship.webui', 'uvicorn.error')) else 'warship-debug'
            self.files.write(name, self.format(record), record.levelname)
        except Exception:
            self.handleError(record)


@contextmanager
def worker_logging(files):
    """Only the serving process owns these handlers. Exclude HTTP access logs."""
    handler = _WorkerHandler(files)
    loggers = [logging.getLogger(name) for name in ('warship', 'uvicorn.error')]
    previous = [logger.level for logger in loggers]
    try:
        for logger in loggers:
            logger.addHandler(handler)
            logger.setLevel(logging.DEBUG if logger.name == 'warship' else logging.INFO)
        yield
    finally:
        for logger, level in zip(loggers, previous):
            logger.removeHandler(handler)
            logger.setLevel(level)
        handler.close()
