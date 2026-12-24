"""Unit tests for StatsStore persistence, aggregations, and 24h expedition analytics."""
from datetime import datetime, timedelta, timezone
from pathlib import Path
import sqlite3
import tempfile
import unittest

from module.stats.catalog import EXPEDITION_CATALOG, calc_nga_expedition_metrics, get_expedition_by_id
from module.stats.store import StatsStore


class StatsStoreTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.store = StatsStore(Path(tmp.name))
        self.addCleanup(self.store.close)

    def test_snapshot_throttling_and_precision_upgrade(self):
        t0 = datetime(2026, 12, 22, 10, 0, tzinfo=timezone.utc)
        self.assertTrue(self.store.record_snapshot(3000000, 3600000, 3200000, 3800000, 'approx', raw_texts=['3.0M', '3.6M', '3.2M', '3.8M'], recorded_at=t0))
        # Identical values within min_interval are throttled
        self.assertFalse(self.store.record_snapshot(3000000, 3600000, 3200000, 3800000, 'approx', raw_texts=['3.0M', '3.6M', '3.2M', '3.8M'], recorded_at=t0 + timedelta(minutes=2)))
        # Exact precision upgrade bypasses throttling even with identical numbers
        self.assertTrue(self.store.record_snapshot(3000000, 3600000, 3200000, 3800000, 'exact', source='resource_detail', recorded_at=t0 + timedelta(minutes=3)))
        # Value change always writes
        self.assertTrue(self.store.record_snapshot(3001200, 3600000, 3200500, 3800000, 'exact', source='resource_detail', recorded_at=t0 + timedelta(minutes=4)))

        resources = self.store.latest_resources()
        self.assertEqual([r['name'] for r in resources], ['Fuel', 'Ammo', 'Steel', 'Bauxite'])
        self.assertEqual(resources[0]['value'], 3001200)
        self.assertEqual(resources[0]['display'], '3,001,200')
        self.assertEqual(resources[0]['precision'], 'exact')

        overview = self.store.overview_stats(days=30, now=t0 + timedelta(minutes=5))
        self.assertEqual(len(overview['series']), 3)
        self.assertEqual(overview['delta'], {'fuel': 1200, 'ammo': 0, 'steel': 500, 'bauxite': 0})
        self.assertTrue(overview['exactDetailSupported'])

        # Matching approximate header readings within 6 hours must not overwrite exact numbers
        self.assertFalse(self.store.record_snapshot(
            3000000, 3600000, 3200000, 3800000, 'approx',
            raw_texts=['3.0M', '3.6M', '3.2M', '3.8M'],
            recorded_at=t0 + timedelta(minutes=30),
        ))
        self.assertEqual(self.store.latest_resources()[0]['precision'], 'exact')
        self.assertEqual(self.store.latest_resources()[0]['value'], 3001200)
        self.assertAlmostEqual(self.store.last_exact_age_seconds(t0 + timedelta(minutes=14)), 600.0)

    def test_expedition_daily_pagination_and_24h_aggregation(self):
        now = datetime(2026, 12, 23, 12, 0, tzinfo=timezone.utc)
        self.store.record_expedition(
            2, 1, 264, 309, 35, 35, great_success=True,
            recorded_at=now - timedelta(hours=2), item_id='ship_blueprint', item_count=1,
        )
        self.store.record_expedition(
            3, 2, 105, 0, 105, 63, great_success=True,
            recorded_at=now - timedelta(hours=5), item_id='fast_build', item_count=2,
        )
        self.store.record_expedition(
            3, 2, 50, 0, 50, 30, great_success=False,
            recorded_at=now - timedelta(hours=30),
        )

        ov = self.store.overview_stats(days=30, now=now)
        self.assertEqual(ov['last24h']['items'], {'fast_build': 2, 'ship_blueprint': 1})

        exp = self.store.expedition_stats(days=30, now=now)
        self.assertEqual(exp['summary']['count'], 3)
        self.assertEqual(exp['summary']['greatCount'], 2)
        self.assertEqual(exp['summary']['fuel'], 419)
        self.assertEqual(exp['summary']['total'], 1046)
        self.assertEqual(exp['summary']['items'], {'fast_build': 2, 'ship_blueprint': 1})
        self.assertEqual(len(exp['records']), 3)
        self.assertEqual(exp['records'][0]['expeditionId'], '2-1')
        self.assertEqual((exp['records'][0]['itemId'], exp['records'][0]['itemName'], exp['records'][0]['itemCount']),
                         ('ship_blueprint', '舰船蓝图', 1))

        filtered = self.store.expedition_stats(days=30, expedition_id='3-2', now=now)
        self.assertEqual(filtered['summary']['count'], 2)
        self.assertEqual(filtered['summary']['items'], {'fast_build': 2})

        h24 = self.store.expedition_24h_stats(mode='great', extra_bonus=1.0, now=now)
        self.assertEqual(h24['actual24hSummary']['count'], 2)
        self.assertEqual(h24['actual24hSummary']['total'], 643 + 273)
        self.assertEqual(h24['actual24hSummary']['items'], {'fast_build': 2, 'ship_blueprint': 1})
        self.assertEqual([item['expeditionId'] for item in h24['actual24h']], ['2-1', '3-2'])
        self.assertEqual(h24['actual24h'][0]['items'], {'ship_blueprint': 1})
        self.assertEqual(len(h24['theory24h']), len(EXPEDITION_CATALOG))
        row_3_2 = next(item for item in h24['theory24h'] if item['expeditionId'] == '3-2')
        self.assertEqual(row_3_2['actualCount'], 1)
        self.assertEqual(row_3_2['actualTotal'], 273)
        self.assertEqual(row_3_2['actualItems'], {'fast_build': 2})
        self.assertEqual(row_3_2['actualItemCount'], 2)
        self.assertEqual(row_3_2['observedCount'], 2)
        self.assertEqual(len(h24['hourly24']), 24)
        self.assertEqual(sum(b['total'] for b in h24['hourly24']), 643 + 273)
        self.assertGreater(row_3_2['achievementRate'], 0.0)

        self.store.set_active_expeditions(['2-1', '3-2', '10-1'], updated_at=now)
        h24_active = self.store.expedition_24h_stats(now=now)
        self.assertEqual(h24_active['activeExpeditions']['expeditionIds'], ['2-1', '3-2', '10-1'])

    def test_override_updates_24h_theory_and_clear_item(self):
        self.store.upsert_expedition_override('10-1', fuel=200, ammo=0, steel=600, bauxite=400, item_id='', item_count=0)
        h24 = self.store.expedition_24h_stats(mode='normal')
        self.assertEqual(h24['calibratedCount'], 1)
        row_10_1 = next(item for item in h24['theory24h'] if item['expeditionId'] == '10-1')
        self.assertTrue(row_10_1['calibrated'])
        self.assertEqual(row_10_1['baseFuel'], 200)
        self.assertEqual(row_10_1['dailyFuel'], 800)
        self.assertEqual(row_10_1['itemId'], '')
        self.assertEqual(row_10_1['baseItemCount'], 0)

    def test_legacy_sqlite_schema_auto_migration(self):
        legacy_tmp = tempfile.TemporaryDirectory()
        self.addCleanup(legacy_tmp.cleanup)
        legacy_root = Path(legacy_tmp.name)
        db_dir = legacy_root / 'log'
        db_dir.mkdir(parents=True, exist_ok=True)
        conn = sqlite3.connect(db_dir / 'statistics.sqlite3')
        conn.executescript(
            """
            CREATE TABLE expedition_records (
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
                total INTEGER NOT NULL
            );
            CREATE TABLE expedition_catalog_overrides (
                expedition_id TEXT PRIMARY KEY,
                duration_minutes INTEGER,
                fuel INTEGER,
                ammo INTEGER,
                steel INTEGER,
                bauxite INTEGER,
                updated_at TEXT NOT NULL
            );
            INSERT INTO expedition_records(recorded_at, local_date, expedition_id, chapter, slot, name, great_success, fuel, ammo, steel, bauxite, total)
            VALUES('2026-12-22T10:00:00+00:00', '2026-12-22', '2-1', 2, 1, '护航任务', 1, 264, 309, 35, 35, 643);
            """
        )
        conn.commit()
        conn.close()

        migrated = StatsStore(legacy_root)
        self.addCleanup(migrated.close)
        exp = migrated.expedition_stats(days=3650)
        self.assertEqual(exp['summary']['count'], 1)
        self.assertEqual((exp['records'][0]['itemId'], exp['records'][0]['itemCount']), ('', 0))
        migrated.record_expedition(10, 1, 221, 0, 1107, 738, great_success=True, item_id='fast_repair', item_count=4)
        exp2 = migrated.expedition_stats(days=3650)
        self.assertEqual(exp2['summary']['items'], {'fast_repair': 4})

    def test_catalog_nga_v24_data_and_formulas(self):
        self.assertEqual(len(EXPEDITION_CATALOG), 37)
        spec_7_3 = get_expedition_by_id('7-3')
        self.assertIsNotNone(spec_7_3)
        self.assertEqual((spec_7_3.steel, spec_7_3.item_count, spec_7_3.great_item_count), (1200, 1, 2))

        spec_9_4 = get_expedition_by_id('9-4')
        self.assertIsNotNone(spec_9_4)
        self.assertEqual(
            (spec_9_4.fuel, spec_9_4.ammo, spec_9_4.steel, spec_9_4.bauxite, spec_9_4.great_item_count),
            (450, 0, 550, 30, 3),
        )

        spec_10_1 = get_expedition_by_id('10-1')
        self.assertIsNotNone(spec_10_1)
        self.assertEqual((spec_10_1.item_count, spec_10_1.great_item_count), (1, 4))

        # Keep item_count in {0, 1} for list-page OCR calibration compatibility
        for spec in EXPEDITION_CATALOG:
            self.assertIn(spec.item_count, (0, 1))

        m11 = calc_nga_expedition_metrics(get_expedition_by_id('1-1'))
        self.assertEqual((m11['normalAmmo'], m11['greatAmmo']), (44, 67))
        self.assertAlmostEqual(m11['expectedAmmo'], 6056.64, places=2)
        self.assertAlmostEqual(m11['weightedTotal'], 6662.30, places=2)
        self.assertAlmostEqual(m11['expectedAdmiralExp'], 1358.40, places=2)
        self.assertAlmostEqual(m11['expectedAffection'], 0.0, places=4)

        m21 = calc_nga_expedition_metrics(get_expedition_by_id('2-1'))
        self.assertEqual(
            (m21['normalFuel'], m21['normalAmmo'], m21['normalSteel'], m21['normalBauxite']),
            (215, 251, 28, 28),
        )
        self.assertEqual(
            (m21['greatFuel'], m21['greatAmmo'], m21['greatSteel'], m21['greatBauxite']),
            (323, 378, 43, 43),
        )
        self.assertAlmostEqual(m21['expectedTotal'], 8903.40, places=2)
        self.assertAlmostEqual(m21['weightedTotal'], 9428.17, places=2)
        self.assertAlmostEqual(m21['expectedItems'], 10.98, places=2)
        self.assertAlmostEqual(m21['expectedAdmiralExp'], 849.00, places=2)
        self.assertAlmostEqual(m21['expectedAffection'], 5.71, places=2)

        m54 = calc_nga_expedition_metrics(get_expedition_by_id('5-4'))
        self.assertEqual((m54['normalSteel'], m54['greatSteel']), (210, 315))
        self.assertAlmostEqual(m54['expectedSteel'], 3477.60, places=2)
        self.assertAlmostEqual(m54['expectedItems'], 21.12, places=2)
        self.assertAlmostEqual(m54['expectedAdmiralExp'], 3312.00, places=2)
        self.assertAlmostEqual(m54['expectedAffection'], 5.49, places=2)

        m94 = calc_nga_expedition_metrics(spec_9_4)
        self.assertEqual((m94['normalFuel'], m94['normalSteel'], m94['normalBauxite']), (543, 664, 36))
        self.assertEqual((m94['greatFuel'], m94['greatSteel'], m94['greatBauxite']), (815, 996, 54))
        self.assertAlmostEqual(m94['expectedTotal'], 10891.44, places=2)
        self.assertAlmostEqual(m94['weightedTotal'], 9304.13, places=2)
        self.assertAlmostEqual(m94['expectedItems'], 17.28, places=2)
        self.assertAlmostEqual(m94['expectedAdmiralExp'], 3153.60, places=2)
        self.assertAlmostEqual(m94['expectedAffection'], 7.14, places=2)

        m101 = calc_nga_expedition_metrics(spec_10_1)
        self.assertEqual((m101['normalFuel'], m101['normalSteel'], m101['normalBauxite']), (172, 862, 575))
        self.assertEqual((m101['greatFuel'], m101['greatSteel'], m101['greatBauxite']), (258, 1293, 862))
        self.assertAlmostEqual(m101['expectedTotal'], 9105.28, places=2)
        self.assertAlmostEqual(m101['weightedTotal'], 9268.02, places=2)
        self.assertAlmostEqual(m101['expectedItems'], 14.64, places=2)
        self.assertAlmostEqual(m101['expectedAdmiralExp'], 2094.20, places=2)
        self.assertAlmostEqual(m101['expectedAffection'], 7.17, places=2)

        m101_top = calc_nga_expedition_metrics(spec_10_1, engineering_bonus=0.30, equip_bonus=0.35)
        self.assertEqual((m101_top['normalFuel'], m101_top['normalSteel'], m101_top['normalBauxite']), (242, 1210, 807))
        self.assertEqual((m101_top['greatFuel'], m101_top['greatSteel'], m101_top['greatBauxite']), (363, 1816, 1210))
        self.assertAlmostEqual(m101_top['expectedTotal'], 12787.60, places=2)

        h24 = self.store.expedition_24h_stats(mode='normal')
        self.assertEqual(h24['catalogVersion'], 'NGA第24版-2026.4.16')
        self.assertIn('presetPlans', h24['plannerReference'])


if __name__ == '__main__':
    unittest.main()
