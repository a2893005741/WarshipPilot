"""SQLite storage and aggregation for resource snapshots and expedition rewards."""
from dataclasses import replace
from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
import sqlite3
import threading

from module.stats.catalog import (
    CATALOG_VERSION,
    EXPEDITION_CATALOG,
    EXPEDITION_PLANNER_REFERENCE,
    ITEM_ORDER,
    calc_24h_theory,
    get_expedition,
    get_item_name,
)


def _normalize_items(counts: dict[str, int] | None) -> dict[str, int]:
    if not counts:
        return {}
    result: dict[str, int] = {}
    for key in ITEM_ORDER:
        val = int(counts.get(key, 0))
        if val > 0:
            result[key] = val
    for key, val in counts.items():
        iv = int(val)
        if iv > 0 and key not in result:
            result[key] = iv
    return result

RESOURCE_META = (
    ('Fuel', 'fuel', '油料'),
    ('Ammo', 'ammo', '弹药'),
    ('Steel', 'steel', '钢材'),
    ('Bauxite', 'bauxite', '铝材'),
)


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


def _to_utc(dt: datetime | None) -> datetime:
    if dt is None:
        return _utc_now()
    if dt.tzinfo is None:
        return dt.astimezone().astimezone(timezone.utc)
    return dt.astimezone(timezone.utc)


def _format_display(value: int, precision: str, raw: str | None) -> str:
    if precision == 'approx':
        if raw:
            return f'~{raw}'
        if value >= 1_000_000:
            return f'~{value / 1_000_000:.1f}M'
        if value >= 1_000:
            return f'~{value / 1_000:.1f}K'
    return f'{value:,}'


class StatsStore:
    def __init__(self, root: Path):
        self.root = Path(root)
        log_dir = self.root / 'log'
        log_dir.mkdir(parents=True, exist_ok=True)
        self.lock = threading.RLock()
        self.db = sqlite3.connect(log_dir / 'statistics.sqlite3', check_same_thread=False)
        self.db.row_factory = sqlite3.Row
        self.db.execute('PRAGMA journal_mode=WAL')
        self.db.executescript(
            """
            CREATE TABLE IF NOT EXISTS resource_snapshots (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                recorded_at TEXT NOT NULL,
                fuel INTEGER NOT NULL,
                ammo INTEGER NOT NULL,
                steel INTEGER NOT NULL,
                bauxite INTEGER NOT NULL,
                precision TEXT NOT NULL,
                source TEXT NOT NULL,
                raw_json TEXT NOT NULL
            );
            CREATE INDEX IF NOT EXISTS idx_resource_snapshots_time ON resource_snapshots(recorded_at);

            CREATE TABLE IF NOT EXISTS expedition_records (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                recorded_at TEXT NOT NULL,
                local_date TEXT NOT NULL,
                expedition_id TEXT NOT NULL,
                chapter INTEGER NOT NULL,
                slot INTEGER NOT NULL,
                name TEXT NOT NULL,
                great_success INTEGER NOT NULL,
                fuel INTEGER NOT NULL,
                ammo INTEGER NOT NULL,
                steel INTEGER NOT NULL,
                bauxite INTEGER NOT NULL,
                total INTEGER NOT NULL,
                item_id TEXT NOT NULL DEFAULT '',
                item_name TEXT NOT NULL DEFAULT '',
                item_count INTEGER NOT NULL DEFAULT 0
            );
            CREATE INDEX IF NOT EXISTS idx_expedition_records_time ON expedition_records(recorded_at);
            CREATE INDEX IF NOT EXISTS idx_expedition_records_date ON expedition_records(local_date);
            CREATE INDEX IF NOT EXISTS idx_expedition_records_exp ON expedition_records(expedition_id);

            CREATE TABLE IF NOT EXISTS expedition_catalog_overrides (
                expedition_id TEXT PRIMARY KEY,
                duration_minutes INTEGER,
                fuel INTEGER,
                ammo INTEGER,
                steel INTEGER,
                bauxite INTEGER,
                item_id TEXT,
                item_count INTEGER,
                updated_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS stats_meta (
                key TEXT PRIMARY KEY,
                value TEXT NOT NULL,
                updated_at TEXT NOT NULL
            );
            """
        )
        self._ensure_schema()
        self.db.commit()
        self._last_observed_at: str | None = None

    def _ensure_schema(self):
        exp_cols = {row['name'] for row in self.db.execute('PRAGMA table_info(expedition_records)').fetchall()}
        for col, ddl in (
            ('item_id', "TEXT NOT NULL DEFAULT ''"),
            ('item_name', "TEXT NOT NULL DEFAULT ''"),
            ('item_count', 'INTEGER NOT NULL DEFAULT 0'),
        ):
            if col not in exp_cols:
                self.db.execute(f'ALTER TABLE expedition_records ADD COLUMN {col} {ddl}')

        ov_cols = {row['name'] for row in self.db.execute('PRAGMA table_info(expedition_catalog_overrides)').fetchall()}
        for col, ddl in (
            ('item_id', 'TEXT'),
            ('item_count', 'INTEGER'),
        ):
            if col not in ov_cols:
                self.db.execute(f'ALTER TABLE expedition_catalog_overrides ADD COLUMN {col} {ddl}')

    def close(self):
        with self.lock:
            self.db.close()

    # --- writes -----------------------------------------------------------------
    def record_snapshot(
        self,
        fuel: int,
        ammo: int,
        steel: int,
        bauxite: int,
        precision: str = 'approx',
        source: str = 'home_header',
        raw_texts: tuple[str, str, str, str] | list[str] | None = None,
        recorded_at: datetime | None = None,
        min_interval_seconds: int = 600,
    ) -> bool:
        moment = _to_utc(recorded_at)
        stamp = moment.isoformat()
        with self.lock:
            last = self.db.execute(
                'SELECT recorded_at, fuel, ammo, steel, bauxite, precision FROM resource_snapshots ORDER BY id DESC LIMIT 1'
            ).fetchone()
            if last is not None:
                elapsed = (moment - datetime.fromisoformat(last['recorded_at'])).total_seconds()
                same_values = (last['fuel'], last['ammo'], last['steel'], last['bauxite']) == (fuel, ammo, steel, bauxite)
                same_precision = last['precision'] == precision
                downgraded = last['precision'] == 'exact' and precision == 'approx'
                if downgraded and elapsed < 6 * 3600:
                    # Keep recent exact numbers intact when passive header OCR only sees matching ~M/~K rounding.
                    close_to_exact = all(
                        abs(new_v - old_v) <= max(100_000, int(old_v * 0.06))
                        for new_v, old_v in zip((fuel, ammo, steel, bauxite),
                                                (last['fuel'], last['ammo'], last['steel'], last['bauxite']))
                    )
                    if close_to_exact:
                        self._last_observed_at = stamp
                        return False
                if same_values and (same_precision or downgraded):
                    if elapsed < min_interval_seconds:
                        self._last_observed_at = stamp
                        return False
            raw_payload = json.dumps(list(raw_texts) if raw_texts else [], ensure_ascii=False)
            self.db.execute(
                'INSERT INTO resource_snapshots(recorded_at, fuel, ammo, steel, bauxite, precision, source, raw_json) '
                'VALUES(?,?,?,?,?,?,?,?)',
                (stamp, int(fuel), int(ammo), int(steel), int(bauxite), precision, source, raw_payload),
            )
            self.db.commit()
            self._last_observed_at = stamp
            return True

    def record_expedition(
        self,
        chapter: int,
        slot: int,
        fuel: int,
        ammo: int,
        steel: int,
        bauxite: int,
        great_success: bool = False,
        recorded_at: datetime | None = None,
        expedition_id: str | None = None,
        name: str | None = None,
        item_id: str = '',
        item_name: str = '',
        item_count: int = 0,
    ) -> dict:
        moment = _to_utc(recorded_at)
        local_date = moment.astimezone().strftime('%Y-%m-%d')
        spec = get_expedition(chapter, slot) if chapter and slot else None
        resolved_id = expedition_id or (spec.id if spec else (f'{chapter}-{slot}' if chapter and slot else 'unknown'))
        resolved_name = name or (spec.name if spec else (f'未知远征 {resolved_id}' if resolved_id != 'unknown' else '未知远征'))
        total = int(fuel) + int(ammo) + int(steel) + int(bauxite)
        resolved_item_id = (item_id or '').strip()
        resolved_item_count = int(item_count) if resolved_item_id and int(item_count) > 0 else 0
        if resolved_item_count == 0:
            resolved_item_id = ''
            resolved_item_name = ''
        else:
            resolved_item_name = (item_name or '').strip() or get_item_name(resolved_item_id) or resolved_item_id
        stamp = moment.isoformat()
        with self.lock:
            cursor = self.db.execute(
                'INSERT INTO expedition_records(recorded_at, local_date, expedition_id, chapter, slot, name, '
                'great_success, fuel, ammo, steel, bauxite, total, item_id, item_name, item_count) '
                'VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)',
                (stamp, local_date, resolved_id, int(chapter), int(slot), resolved_name,
                 1 if great_success else 0, int(fuel), int(ammo), int(steel), int(bauxite), total,
                 resolved_item_id, resolved_item_name, resolved_item_count),
            )
            self.db.commit()
            row_id = cursor.lastrowid
        return {
            'id': row_id,
            'time': stamp,
            'date': local_date,
            'expeditionId': resolved_id,
            'chapter': int(chapter),
            'slot': int(slot),
            'name': resolved_name,
            'greatSuccess': bool(great_success),
            'fuel': int(fuel),
            'ammo': int(ammo),
            'steel': int(steel),
            'bauxite': int(bauxite),
            'total': total,
            'itemId': resolved_item_id,
            'itemName': resolved_item_name,
            'itemCount': resolved_item_count,
        }

    def upsert_expedition_override(
        self,
        expedition_id: str,
        duration_minutes: int | None = None,
        fuel: int | None = None,
        ammo: int | None = None,
        steel: int | None = None,
        bauxite: int | None = None,
        item_id: str | None = None,
        item_count: int | None = None,
    ):
        stamp = _utc_now().isoformat()
        with self.lock:
            existing = self.db.execute(
                'SELECT duration_minutes, fuel, ammo, steel, bauxite, item_id, item_count '
                'FROM expedition_catalog_overrides WHERE expedition_id=?',
                (expedition_id,),
            ).fetchone()
            merged = (
                duration_minutes if duration_minutes is not None else (existing['duration_minutes'] if existing else None),
                fuel if fuel is not None else (existing['fuel'] if existing else None),
                ammo if ammo is not None else (existing['ammo'] if existing else None),
                steel if steel is not None else (existing['steel'] if existing else None),
                bauxite if bauxite is not None else (existing['bauxite'] if existing else None),
                item_id if item_id is not None else (existing['item_id'] if existing else None),
                item_count if item_count is not None else (existing['item_count'] if existing else None),
            )
            self.db.execute(
                'INSERT INTO expedition_catalog_overrides('
                'expedition_id, duration_minutes, fuel, ammo, steel, bauxite, item_id, item_count, updated_at) '
                'VALUES(?,?,?,?,?,?,?,?,?) '
                'ON CONFLICT(expedition_id) DO UPDATE SET '
                'duration_minutes=excluded.duration_minutes, fuel=excluded.fuel, ammo=excluded.ammo, '
                'steel=excluded.steel, bauxite=excluded.bauxite, '
                'item_id=excluded.item_id, item_count=excluded.item_count, updated_at=excluded.updated_at',
                (expedition_id, *merged, stamp),
            )
            self.db.commit()

    def get_expedition_override(self, expedition_id: str) -> dict | None:
        with self.lock:
            row = self.db.execute(
                'SELECT expedition_id, duration_minutes, fuel, ammo, steel, bauxite, item_id, item_count '
                'FROM expedition_catalog_overrides WHERE expedition_id=?',
                (expedition_id,),
            ).fetchone()
        return dict(row) if row is not None else None

    def set_active_expeditions(self, expedition_ids: list[str], updated_at: datetime | None = None):
        """Persist currently running expedition IDs observed during a full chapter walk."""
        seen = []
        for eid in expedition_ids:
            if eid and eid not in seen:
                seen.append(eid)
        seen = seen[:4]
        stamp = _to_utc(updated_at).isoformat()
        with self.lock:
            self.db.execute(
                'INSERT INTO stats_meta(key, value, updated_at) VALUES(?,?,?) '
                'ON CONFLICT(key) DO UPDATE SET value=excluded.value, updated_at=excluded.updated_at',
                ('active_expeditions', json.dumps(seen, ensure_ascii=False), stamp),
            )
            self.db.commit()

    def get_active_expeditions(self) -> dict:
        with self.lock:
            row = self.db.execute(
                "SELECT value, updated_at FROM stats_meta WHERE key='active_expeditions'"
            ).fetchone()
        if row is None:
            return {'expeditionIds': [], 'updatedAt': None}
        try:
            ids = json.loads(row['value'])
            if not isinstance(ids, list):
                ids = []
        except (ValueError, TypeError):
            ids = []
        return {'expeditionIds': [str(x) for x in ids[:4]], 'updatedAt': row['updated_at']}

    # --- reads ------------------------------------------------------------------
    def _latest_snapshot_row(self):
        with self.lock:
            return self.db.execute(
                'SELECT recorded_at, fuel, ammo, steel, bauxite, precision, source, raw_json '
                'FROM resource_snapshots ORDER BY id DESC LIMIT 1'
            ).fetchone()

    def last_exact_age_seconds(self, now: datetime | None = None) -> float | None:
        """Seconds elapsed since the most recent exact resource snapshot, or None if none exists."""
        current = _to_utc(now)
        with self.lock:
            row = self.db.execute(
                "SELECT recorded_at FROM resource_snapshots WHERE precision='exact' ORDER BY id DESC LIMIT 1"
            ).fetchone()
        if row is None:
            return None
        return max(0.0, (current - datetime.fromisoformat(row['recorded_at'])).total_seconds())

    def latest_resources(self) -> list[dict]:
        row = self._latest_snapshot_row()
        if row is None:
            return [
                {'name': key, 'label': label, 'value': None, 'record': '2020-01-01 00:00:00'}
                for key, _, label in RESOURCE_META
            ]
        raw_texts = []
        try:
            raw_texts = json.loads(row['raw_json'])
        except (ValueError, TypeError):
            raw_texts = []
        observed_at = self._last_observed_at or row['recorded_at']
        items = []
        for idx, (key, col, label) in enumerate(RESOURCE_META):
            val = int(row[col])
            raw = raw_texts[idx] if idx < len(raw_texts) else None
            items.append({
                'name': key,
                'label': label,
                'value': val,
                'display': _format_display(val, row['precision'], raw),
                'precision': row['precision'],
                'record': observed_at,
            })
        return items

    def _item_counts_where(self, where_clause: str, params: list) -> dict[str, int]:
        joiner = f'{where_clause} AND' if where_clause else 'WHERE'
        rows = self.db.execute(
            f"SELECT item_id, COALESCE(SUM(item_count), 0) AS cnt FROM expedition_records "
            f"{joiner} item_id != '' AND item_count > 0 GROUP BY item_id",
            params,
        ).fetchall()
        return _normalize_items({r['item_id']: int(r['cnt']) for r in rows})

    def _expedition_totals_since(self, since_iso: str | None = None, local_date: str | None = None) -> dict:
        clauses, params = [], []
        if since_iso is not None:
            clauses.append('recorded_at >= ?')
            params.append(since_iso)
        if local_date is not None:
            clauses.append('local_date = ?')
            params.append(local_date)
        where = ('WHERE ' + ' AND '.join(clauses)) if clauses else ''
        with self.lock:
            row = self.db.execute(
                f'SELECT COUNT(*) AS cnt, COALESCE(SUM(great_success), 0) AS great_cnt, '
                f'COALESCE(SUM(fuel), 0) AS fuel, COALESCE(SUM(ammo), 0) AS ammo, '
                f'COALESCE(SUM(steel), 0) AS steel, COALESCE(SUM(bauxite), 0) AS bauxite, '
                f'COALESCE(SUM(total), 0) AS total FROM expedition_records {where}',
                params,
            ).fetchone()
            items = self._item_counts_where(where, params)
        cnt = int(row['cnt'])
        great_cnt = int(row['great_cnt'])
        return {
            'count': cnt,
            'greatCount': great_cnt,
            'greatRate': round(great_cnt / cnt * 100, 1) if cnt else 0.0,
            'fuel': int(row['fuel']),
            'ammo': int(row['ammo']),
            'steel': int(row['steel']),
            'bauxite': int(row['bauxite']),
            'total': int(row['total']),
            'items': items,
        }

    def overview_stats(self, days: int = 30, now: datetime | None = None) -> dict:
        current = _to_utc(now)
        since = (current - timedelta(days=days)).isoformat()
        latest_row = self._latest_snapshot_row()
        latest = None
        if latest_row is not None:
            try:
                raw_texts = json.loads(latest_row['raw_json'])
            except (ValueError, TypeError):
                raw_texts = []
            latest = {
                'fuel': int(latest_row['fuel']),
                'ammo': int(latest_row['ammo']),
                'steel': int(latest_row['steel']),
                'bauxite': int(latest_row['bauxite']),
                'precision': latest_row['precision'],
                'source': latest_row['source'],
                'recordedAt': self._last_observed_at or latest_row['recorded_at'],
                'display': {
                    col: _format_display(int(latest_row[col]), latest_row['precision'], raw_texts[idx] if idx < len(raw_texts) else None)
                    for idx, (_, col, _) in enumerate(RESOURCE_META)
                },
            }

        with self.lock:
            rows = self.db.execute(
                'SELECT recorded_at, fuel, ammo, steel, bauxite, precision FROM resource_snapshots '
                'WHERE recorded_at >= ? ORDER BY recorded_at ASC, id ASC',
                (since,),
            ).fetchall()

        if len(rows) > 2000:
            step = (len(rows) - 1) / 1999
            indices = sorted({round(i * step) for i in range(1999)} | {len(rows) - 1})
            rows = [rows[i] for i in indices]

        series = [
            {
                'time': r['recorded_at'],
                'fuel': int(r['fuel']),
                'ammo': int(r['ammo']),
                'steel': int(r['steel']),
                'bauxite': int(r['bauxite']),
                'precision': r['precision'],
            }
            for r in rows
        ]
        if len(series) >= 2:
            first, last = series[0], series[-1]
            delta = {
                'fuel': last['fuel'] - first['fuel'],
                'ammo': last['ammo'] - first['ammo'],
                'steel': last['steel'] - first['steel'],
                'bauxite': last['bauxite'] - first['bauxite'],
            }
        else:
            delta = {'fuel': 0, 'ammo': 0, 'steel': 0, 'bauxite': 0}

        today_date = current.astimezone().strftime('%Y-%m-%d')
        since_24h = (current - timedelta(hours=24)).isoformat()
        return {
            'latest': latest,
            'resources': self.latest_resources(),
            'today': self._expedition_totals_since(local_date=today_date),
            'last24h': self._expedition_totals_since(since_iso=since_24h),
            'delta': delta,
            'series': series,
            'exactDetailSupported': True,
        }

    def expedition_stats(
        self,
        days: int = 30,
        expedition_id: str | None = None,
        date: str | None = None,
        offset: int = 0,
        limit: int = 50,
        now: datetime | None = None,
    ) -> dict:
        current = _to_utc(now)
        since = (current - timedelta(days=days)).isoformat()
        base_clauses = ['recorded_at >= ?']
        base_params: list = [since]
        if expedition_id:
            base_clauses.append('expedition_id = ?')
            base_params.append(expedition_id)
        base_where = 'WHERE ' + ' AND '.join(base_clauses)

        record_clauses = list(base_clauses)
        record_params = list(base_params)
        if date:
            record_clauses.append('local_date = ?')
            record_params.append(date)
        record_where = 'WHERE ' + ' AND '.join(record_clauses)

        with self.lock:
            summary_row = self.db.execute(
                f'SELECT COUNT(*) AS cnt, COALESCE(SUM(great_success), 0) AS great_cnt, '
                f'COALESCE(SUM(fuel), 0) AS fuel, COALESCE(SUM(ammo), 0) AS ammo, '
                f'COALESCE(SUM(steel), 0) AS steel, COALESCE(SUM(bauxite), 0) AS bauxite, '
                f'COALESCE(SUM(total), 0) AS total FROM expedition_records {record_where}',
                record_params,
            ).fetchone()

            summary_items = self._item_counts_where(record_where, record_params)

            daily_rows = self.db.execute(
                f'SELECT local_date, COUNT(*) AS cnt, COALESCE(SUM(great_success), 0) AS great_cnt, '
                f'COALESCE(SUM(fuel), 0) AS fuel, COALESCE(SUM(ammo), 0) AS ammo, '
                f'COALESCE(SUM(steel), 0) AS steel, COALESCE(SUM(bauxite), 0) AS bauxite, '
                f'COALESCE(SUM(total), 0) AS total FROM expedition_records {base_where} '
                f'GROUP BY local_date ORDER BY local_date ASC',
                base_params,
            ).fetchall()

            daily_item_rows = self.db.execute(
                f"SELECT local_date, item_id, COALESCE(SUM(item_count), 0) AS cnt "
                f"FROM expedition_records {base_where} AND item_id != '' AND item_count > 0 "
                f"GROUP BY local_date, item_id",
                base_params,
            ).fetchall()

            total_records = int(summary_row['cnt'])
            record_rows = self.db.execute(
                f'SELECT id, recorded_at, local_date, expedition_id, chapter, slot, name, great_success, '
                f'fuel, ammo, steel, bauxite, total, item_id, item_name, item_count '
                f'FROM expedition_records {record_where} '
                f'ORDER BY recorded_at DESC, id DESC LIMIT ? OFFSET ?',
                [*record_params, int(limit), int(offset)],
            ).fetchall()

            option_rows = self.db.execute(
                'SELECT expedition_id, MAX(name) AS name, COUNT(*) AS cnt '
                'FROM expedition_records GROUP BY expedition_id ORDER BY expedition_id ASC'
            ).fetchall()

        daily_items_map: dict[str, dict[str, int]] = {}
        for r in daily_item_rows:
            bucket = daily_items_map.setdefault(r['local_date'], {})
            bucket[r['item_id']] = bucket.get(r['item_id'], 0) + int(r['cnt'])

        cnt = total_records
        great_cnt = int(summary_row['great_cnt'])
        return {
            'summary': {
                'count': cnt,
                'greatCount': great_cnt,
                'greatRate': round(great_cnt / cnt * 100, 1) if cnt else 0.0,
                'fuel': int(summary_row['fuel']),
                'ammo': int(summary_row['ammo']),
                'steel': int(summary_row['steel']),
                'bauxite': int(summary_row['bauxite']),
                'total': int(summary_row['total']),
                'items': summary_items,
            },
            'daily': [
                {
                    'date': r['local_date'],
                    'count': int(r['cnt']),
                    'greatCount': int(r['great_cnt']),
                    'fuel': int(r['fuel']),
                    'ammo': int(r['ammo']),
                    'steel': int(r['steel']),
                    'bauxite': int(r['bauxite']),
                    'total': int(r['total']),
                    'items': _normalize_items(daily_items_map.get(r['local_date'])),
                }
                for r in daily_rows
            ],
            'records': [
                {
                    'id': int(r['id']),
                    'time': r['recorded_at'],
                    'date': r['local_date'],
                    'expeditionId': r['expedition_id'],
                    'chapter': int(r['chapter']),
                    'slot': int(r['slot']),
                    'name': r['name'],
                    'greatSuccess': bool(r['great_success']),
                    'fuel': int(r['fuel']),
                    'ammo': int(r['ammo']),
                    'steel': int(r['steel']),
                    'bauxite': int(r['bauxite']),
                    'total': int(r['total']),
                    'itemId': r['item_id'] or '',
                    'itemName': r['item_name'] or '',
                    'itemCount': int(r['item_count'] or 0),
                }
                for r in record_rows
            ],
            'totalRecords': total_records,
            'expeditionOptions': [
                {'id': r['expedition_id'], 'name': r['name'], 'count': int(r['cnt'])}
                for r in option_rows
            ],
        }

    def expedition_24h_stats(self, mode: str = 'normal', extra_bonus: float = 1.0, now: datetime | None = None) -> dict:
        current = _to_utc(now)
        since_24h = (current - timedelta(hours=24)).isoformat()
        multiplier = (1.5 if mode == 'great' else 1.0) * float(extra_bonus)

        with self.lock:
            actual_rows = self.db.execute(
                'SELECT expedition_id, MAX(chapter) AS chapter, MAX(slot) AS slot, MAX(name) AS name, '
                'COUNT(*) AS cnt, COALESCE(SUM(great_success), 0) AS great_cnt, '
                'COALESCE(SUM(fuel), 0) AS fuel, COALESCE(SUM(ammo), 0) AS ammo, '
                'COALESCE(SUM(steel), 0) AS steel, COALESCE(SUM(bauxite), 0) AS bauxite, '
                'COALESCE(SUM(total), 0) AS total '
                'FROM expedition_records WHERE recorded_at >= ? '
                'GROUP BY expedition_id ORDER BY total DESC, cnt DESC',
                (since_24h,),
            ).fetchall()

            actual_item_rows = self.db.execute(
                "SELECT expedition_id, item_id, COALESCE(SUM(item_count), 0) AS cnt "
                "FROM expedition_records WHERE recorded_at >= ? AND item_id != '' AND item_count > 0 "
                "GROUP BY expedition_id, item_id",
                (since_24h,),
            ).fetchall()

            observed_rows = self.db.execute(
                'SELECT expedition_id, COUNT(*) AS cnt, AVG(fuel) AS avg_fuel, AVG(ammo) AS avg_ammo, '
                'AVG(steel) AS avg_steel, AVG(bauxite) AS avg_bauxite, AVG(total) AS avg_total '
                'FROM expedition_records GROUP BY expedition_id'
            ).fetchall()

            recent_rows = self.db.execute(
                'SELECT recorded_at, great_success, fuel, ammo, steel, bauxite, total, item_id, item_count '
                'FROM expedition_records WHERE recorded_at >= ? ORDER BY recorded_at ASC',
                (since_24h,),
            ).fetchall()

            override_rows = self.db.execute(
                'SELECT expedition_id, duration_minutes, fuel, ammo, steel, bauxite, item_id, item_count '
                'FROM expedition_catalog_overrides'
            ).fetchall()

        actual_items_map: dict[str, dict[str, int]] = {}
        for r in actual_item_rows:
            bucket = actual_items_map.setdefault(r['expedition_id'], {})
            bucket[r['item_id']] = bucket.get(r['item_id'], 0) + int(r['cnt'])

        overrides = {r['expedition_id']: dict(r) for r in override_rows}
        local_now = current.astimezone()
        end_hour = local_now.replace(minute=0, second=0, microsecond=0)
        hour_buckets: dict[str, dict] = {}
        hour_order: list[str] = []
        for offset in range(23, -1, -1):
            dt = end_hour - timedelta(hours=offset)
            key = dt.strftime('%Y-%m-%d %H:00')
            hour_order.append(key)
            hour_buckets[key] = {
                'hour': dt.strftime('%m-%d %H:00'),
                'label': dt.strftime('%H:00'),
                'count': 0,
                'greatCount': 0,
                'fuel': 0,
                'ammo': 0,
                'steel': 0,
                'bauxite': 0,
                'total': 0,
                'items': {},
            }
        for r in recent_rows:
            try:
                local_dt = datetime.fromisoformat(r['recorded_at']).astimezone().replace(minute=0, second=0, microsecond=0)
                key = local_dt.strftime('%Y-%m-%d %H:00')
            except ValueError:
                continue
            bucket = hour_buckets.get(key)
            if bucket is None:
                continue
            bucket['count'] += 1
            bucket['greatCount'] += int(r['great_success'])
            bucket['fuel'] += int(r['fuel'])
            bucket['ammo'] += int(r['ammo'])
            bucket['steel'] += int(r['steel'])
            bucket['bauxite'] += int(r['bauxite'])
            bucket['total'] += int(r['total'])
            item_id = r['item_id'] or ''
            item_cnt = int(r['item_count'] or 0)
            if item_id and item_cnt > 0:
                bucket['items'][item_id] = bucket['items'].get(item_id, 0) + item_cnt
        for b in hour_buckets.values():
            b['items'] = _normalize_items(b['items'])
        hourly_24 = [hour_buckets[k] for k in hour_order]

        actual_by_id = {}
        actual_24h = []
        for r in actual_rows:
            cnt = int(r['cnt'])
            great_cnt = int(r['great_cnt'])
            eid = r['expedition_id']
            entry = {
                'expeditionId': eid,
                'chapter': int(r['chapter']),
                'slot': int(r['slot']),
                'name': r['name'],
                'count': cnt,
                'greatCount': great_cnt,
                'greatRate': round(great_cnt / cnt * 100, 1) if cnt else 0.0,
                'fuel': int(r['fuel']),
                'ammo': int(r['ammo']),
                'steel': int(r['steel']),
                'bauxite': int(r['bauxite']),
                'total': int(r['total']),
                'items': _normalize_items(actual_items_map.get(eid)),
                'avgFuel': round(int(r['fuel']) / cnt, 1) if cnt else 0.0,
                'avgAmmo': round(int(r['ammo']) / cnt, 1) if cnt else 0.0,
                'avgSteel': round(int(r['steel']) / cnt, 1) if cnt else 0.0,
                'avgBauxite': round(int(r['bauxite']) / cnt, 1) if cnt else 0.0,
                'avgTotal': round(int(r['total']) / cnt, 1) if cnt else 0.0,
            }
            actual_24h.append(entry)
            actual_by_id[eid] = entry

        observed_by_id = {
            r['expedition_id']: (
                int(r['cnt']),
                float(r['avg_fuel']),
                float(r['avg_ammo']),
                float(r['avg_steel']),
                float(r['avg_bauxite']),
                float(r['avg_total']),
            )
            for r in observed_rows
        }

        theory_24h = []
        for spec in EXPEDITION_CATALOG:
            ov = overrides.get(spec.id)
            if ov:
                eff_item_id = ov['item_id'] if ov['item_id'] is not None else spec.item_id
                eff_item_count = ov['item_count'] if ov['item_count'] is not None else spec.item_count
                eff_great_item_count = 0 if (not eff_item_id or eff_item_count == 0) else spec.great_item_count
                effective = replace(
                    spec,
                    duration_minutes=ov['duration_minutes'] if ov['duration_minutes'] else spec.duration_minutes,
                    fuel=ov['fuel'] if ov['fuel'] is not None else spec.fuel,
                    ammo=ov['ammo'] if ov['ammo'] is not None else spec.ammo,
                    steel=ov['steel'] if ov['steel'] is not None else spec.steel,
                    bauxite=ov['bauxite'] if ov['bauxite'] is not None else spec.bauxite,
                    item_id=eff_item_id,
                    item_count=eff_item_count,
                    great_item_count=eff_great_item_count,
                )
            else:
                effective = spec
            row = calc_24h_theory(effective, multiplier=multiplier)
            actual = actual_by_id.get(spec.id)
            obs = observed_by_id.get(spec.id)
            obs_count = obs[0] if obs else 0
            actual_total = actual['total'] if actual else 0
            actual_items = _normalize_items(actual_items_map.get(spec.id))
            row['calibrated'] = ov is not None
            row['actualCount'] = actual['count'] if actual else 0
            row['actualGreatCount'] = actual['greatCount'] if actual else 0
            row['actualGreatRate'] = actual['greatRate'] if actual else 0.0
            row['actualFuel'] = actual['fuel'] if actual else 0
            row['actualAmmo'] = actual['ammo'] if actual else 0
            row['actualSteel'] = actual['steel'] if actual else 0
            row['actualBauxite'] = actual['bauxite'] if actual else 0
            row['actualTotal'] = actual_total
            row['actualItems'] = actual_items
            row['actualItemCount'] = sum(actual_items.values())
            row['achievementRate'] = round(actual_total / row['dailyTotal'] * 100, 1) if row['dailyTotal'] > 0 and actual_total > 0 else 0.0
            row['observedCount'] = obs_count
            row['observedAvgFuel'] = round(obs[1], 1) if obs else None
            row['observedAvgAmmo'] = round(obs[2], 1) if obs else None
            row['observedAvgSteel'] = round(obs[3], 1) if obs else None
            row['observedAvgBauxite'] = round(obs[4], 1) if obs else None
            row['observedAvgTotal'] = round(obs[5], 1) if obs else None
            row['observed24hEstimate'] = round(obs[5] * row['runsPer24h']) if obs else None
            theory_24h.append(row)

        theory_24h.sort(key=lambda item: item['dailyTotal'], reverse=True)
        return {
            'mode': mode,
            'extraBonus': float(extra_bonus),
            'multiplier': round(multiplier, 4),
            'catalogVersion': CATALOG_VERSION,
            'plannerReference': EXPEDITION_PLANNER_REFERENCE,
            'actual24hSummary': self._expedition_totals_since(since_iso=since_24h),
            'actual24h': actual_24h,
            'hourly24': hourly_24,
            'activeExpeditions': self.get_active_expeditions(),
            'calibratedCount': len(overrides),
            'totalCatalogCount': len(EXPEDITION_CATALOG),
            'theory24h': theory_24h,
        }
