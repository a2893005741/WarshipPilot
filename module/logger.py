import json
import logging
from pathlib import Path
import sqlite3
import threading
import os
import tempfile
from datetime import datetime, timezone

from module.file_log import DailyLogs, format_line, redact

BANNER_RULE = '═' * 36


def now() -> str:
    return datetime.now(timezone.utc).isoformat()


def atomic_json(path: Path, value):
    atomic_text(path, json.dumps(value, ensure_ascii=False, indent=2))


def atomic_text(path: Path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, temporary = tempfile.mkstemp(prefix=path.name, suffix='.tmp', dir=path.parent)
    try:
        with os.fdopen(fd, 'w', encoding='utf-8') as stream:
            stream.write(value)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, path)
    finally:
        Path(temporary).unlink(missing_ok=True)


def hr(title, level=3):
    """AzurPilot section markers. Keep a banner in one event across paging and sorting."""
    title = str(title).upper()
    if level == 0:
        return f'{BANNER_RULE}\n{title.center(len(BANNER_RULE))}\n{BANNER_RULE}'
    if level in (1, 2):
        rule = ('═' if level == 1 else '─') * 12
        return f'{rule} {title} {rule}'
    return f'<<< {title} >>>'


def attr(name, value):
    return f'[{name}] {value}'


def error_context(title, reason, impact, action):
    return '\n'.join((
        f'[错误] {title}',
        f'原因：{reason}',
        f'影响：{impact}',
        f'建议：{action}',
    ))


class Store:
    def __init__(self, root: Path):
        self.root = root
        self.files = DailyLogs(root)
        root.mkdir(parents=True, exist_ok=True)
        for folder in ('log/error', 'screenshots/samples', 'screenshots/sessions', 'screenshots/runs'):
            (root / folder).mkdir(parents=True, exist_ok=True)
        self.lock = threading.RLock()
        self.db = sqlite3.connect(root / 'log' / "records.sqlite3", check_same_thread=False)
        self.db.execute("PRAGMA journal_mode=WAL")
        self.db.execute("CREATE TABLE IF NOT EXISTS events (id INTEGER PRIMARY KEY, time TEXT, level TEXT, message TEXT)")
        self.db.execute("CREATE TABLE IF NOT EXISTS samples (id TEXT PRIMARY KEY, time TEXT, label TEXT, metadata TEXT)")
        self.db.commit()

    def webui_event(self, message, level='info'):
        self.event(message, level, source='webui')

    def event(self, message: str, level="info", *, source='warship'):
        if source == 'warship' and level == 'debug':
            source = 'warship-debug'
        message = redact(message)
        with self.lock:
            moment = datetime.now(timezone.utc)
            self.db.execute("INSERT INTO events(time,level,message) VALUES(?,?,?)", (moment.isoformat(), level, message))
            self.db.execute("DELETE FROM events WHERE id < (SELECT COALESCE(MAX(id),0)-5000 FROM events)")
            self.db.commit()
            self.files.write(source, message, level, moment=moment)

    def fault_log(self, reason):
        """Include the latest task across midnight, bounded by the event history."""
        with self.lock:
            rows = self.db.execute("SELECT time, level, message FROM events ORDER BY id DESC")
            lines = []
            for stamp, level, message in rows:
                lines.append(format_line(datetime.fromisoformat(stamp).astimezone(), level, message))
                if message.startswith(BANNER_RULE + '\n'):
                    break
        return ''.join(reversed(lines)) + format_line(datetime.now(), 'error', reason)

    def events(self):
        with self.lock:
            return [dict(zip(("id", "time", "level", "message"), row)) for row in
                    self.db.execute("SELECT id,time,level,message FROM events ORDER BY id DESC LIMIT 120")]

    def events_after(self, after: int, limit: int = 500):
        """Events with id > after, oldest first (WebUI log cursor), and the newest id."""
        with self.lock:
            newest = self.db.execute("SELECT COALESCE(MAX(id),0) FROM events").fetchone()[0]
            if after > newest:
                after = 0  # the store was reset; send the tail again
            rows = self.db.execute("SELECT id,time,level,message FROM (SELECT * FROM events WHERE id > ? "
                                   "ORDER BY id DESC LIMIT ?) ORDER BY id", (after, limit)).fetchall()
            return [dict(zip(("id", "time", "level", "message"), row)) for row in rows], newest

    def latest_event_id(self):
        with self.lock:
            return self.db.execute("SELECT COALESCE(MAX(id),0) FROM events").fetchone()[0]

    def samples(self):
        with self.lock:
            return [json.loads(row[0]) for row in self.db.execute("SELECT metadata FROM samples ORDER BY time DESC LIMIT 1000")]

    def close(self):
        self.db.close()


_log = logging.getLogger("warship.device")

class _Logger:
    """AzurPilot logger surface: info/warning/... plus attr() and hr()."""

    def __getattr__(self, name):
        return getattr(_log, name)

    @staticmethod
    def attr(name, text):
        _log.info(attr(name, text))

    @staticmethod
    def hr(title, level=3):
        _log.info(hr(title, level))


logger = _Logger()
