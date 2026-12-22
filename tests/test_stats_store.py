"""Unit tests for StatsStore persistence, aggregations, and 24h expedition analytics."""
from datetime import datetime, timedelta, timezone
from pathlib import Path
import tempfile
import unittest

from module.stats.catalog import EXPEDITION_CATALOG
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
        self.store.record_expedition(2, 1, 264, 309, 35, 35, great_success=True, recorded_at=now - timedelta(hours=2))
        self.store.record_expedition(3, 2, 105, 0, 105, 63, great_success=True, recorded_at=now - timedelta(hours=5))
        self.store.record_expedition(3, 2, 50, 0, 50, 30, great_success=False, recorded_at=now - timedelta(hours=30))

        exp = self.store.expedition_stats(days=30, now=now)
        self.assertEqual(exp['summary']['count'], 3)
        self.assertEqual(exp['summary']['greatCount'], 2)
        self.assertEqual(exp['summary']['fuel'], 419)
        self.assertEqual(exp['summary']['total'], 1046)
        self.assertEqual(len(exp['records']), 3)
        self.assertEqual(exp['records'][0]['expeditionId'], '2-1')

        filtered = self.store.expedition_stats(days=30, expedition_id='3-2', now=now)
        self.assertEqual(filtered['summary']['count'], 2)

        h24 = self.store.expedition_24h_stats(mode='great', extra_bonus=1.0, now=now)
        self.assertEqual(h24['actual24hSummary']['count'], 2)
        self.assertEqual(h24['actual24hSummary']['total'], 643 + 273)
        self.assertEqual([item['expeditionId'] for item in h24['actual24h']], ['2-1', '3-2'])
        self.assertEqual(len(h24['theory24h']), len(EXPEDITION_CATALOG))
        row_3_2 = next(item for item in h24['theory24h'] if item['expeditionId'] == '3-2')
        self.assertEqual(row_3_2['actualCount'], 1)
        self.assertEqual(row_3_2['actualTotal'], 273)
        self.assertEqual(row_3_2['observedCount'], 2)
        self.assertEqual(len(h24['hourly24']), 24)
        self.assertEqual(sum(b['total'] for b in h24['hourly24']), 643 + 273)
        self.assertGreater(row_3_2['achievementRate'], 0.0)

        self.store.set_active_expeditions(['2-1', '3-2', '10-1'], updated_at=now)
        h24_active = self.store.expedition_24h_stats(now=now)
        self.assertEqual(h24_active['activeExpeditions']['expeditionIds'], ['2-1', '3-2', '10-1'])

    def test_override_updates_24h_theory(self):
        self.store.upsert_expedition_override('10-1', fuel=200, ammo=0, steel=600, bauxite=400)
        h24 = self.store.expedition_24h_stats(mode='normal')
        self.assertEqual(h24['calibratedCount'], 1)
        row_10_1 = next(item for item in h24['theory24h'] if item['expeditionId'] == '10-1')
        self.assertTrue(row_10_1['calibrated'])
        self.assertEqual(row_10_1['baseFuel'], 200)
        self.assertEqual(row_10_1['dailyFuel'], 800)


if __name__ == '__main__':
    unittest.main()
