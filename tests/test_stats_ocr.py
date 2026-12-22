"""Unit tests for WarshipPilot statistics OCR and template matching."""
from pathlib import Path
import unittest

import cv2
import numpy as np

from module.stats import ocr as stats_ocr

ROOT = Path(__file__).resolve().parents[1]


def _load_rgb(rel_path: str) -> np.ndarray:
    data = cv2.imdecode(np.fromfile(ROOT / rel_path, np.uint8), cv2.IMREAD_COLOR)
    return cv2.cvtColor(data, cv2.COLOR_BGR2RGB)


class ParseResourceTextTest(unittest.TestCase):
    def test_parses_exact_and_abbreviated_numbers(self):
        self.assertEqual(stats_ocr.parse_resource_text('123456'), (123456, '123456', True))
        self.assertEqual(stats_ocr.parse_resource_text(' 98,765 '), (98765, '98765', True))
        self.assertEqual(stats_ocr.parse_resource_text('12.5k'), (12500, '12.5K', False))
        self.assertEqual(stats_ocr.parse_resource_text('3.2M'), (3200000, '3.2M', False))
        self.assertIsNone(stats_ocr.parse_resource_text('3.2'))
        self.assertIsNone(stats_ocr.parse_resource_text('abc'))
        self.assertIsNone(stats_ocr.parse_resource_text(''))


def _compose_frame(fixture_name: str, box: tuple[int, int, int, int]) -> np.ndarray:
    canvas = np.zeros((720, 1280, 3), dtype=np.uint8)
    crop = _load_rgb(f'tests/fixtures/stats/{fixture_name}')
    x0, y0, x1, y1 = box
    canvas[y0:y1, x0:x1] = crop
    return canvas


class SanitizedFixtureOcrTest(unittest.TestCase):
    def test_resource_detail_popup_exact_ocr(self):
        detail_frame = _compose_frame('resource-detail-panel.png', (580, 48, 1060, 250))
        blank_frame = np.zeros((720, 1280, 3), dtype=np.uint8)

        self.assertTrue(stats_ocr.is_resource_detail_popup(detail_frame))
        self.assertFalse(stats_ocr.is_resource_detail_popup(blank_frame))
        self.assertIsNone(stats_ocr.read_resource_detail_exact(blank_frame))

        got = stats_ocr.read_resource_detail_exact(detail_frame)
        self.assertIsNotNone(got)
        self.assertEqual((got.fuel, got.ammo, got.steel, got.bauxite, got.precision),
                         (3306389, 3770196, 3539236, 3992941, 'exact'))
        self.assertEqual(got.limits, (100000, 100000, 100000, 100000))

    def test_reward_4digit_great_and_normal_zero(self):
        great_4d = _compose_frame('reward-4digit-great.png', (540, 20, 1180, 480))
        normal_zero = _compose_frame('reward-normal-zero.png', (540, 20, 1180, 480))

        got_great = stats_ocr.read_expedition_reward(great_4d, chapter=10, slot=1)
        self.assertIsNotNone(got_great)
        self.assertEqual(
            (got_great.fuel, got_great.ammo, got_great.steel, got_great.bauxite,
             got_great.great_success, got_great.item_id, got_great.item_name, got_great.item_count),
            (221, 0, 1107, 738, True, 'fast_repair', '快速修理工具', 4),
        )

        got_normal = stats_ocr.read_expedition_reward(normal_zero, chapter=1, slot=1)
        self.assertIsNotNone(got_normal)
        self.assertEqual(
            (got_normal.fuel, got_normal.ammo, got_normal.steel, got_normal.bauxite,
             got_normal.great_success, got_normal.item_id, got_normal.item_name, got_normal.item_count),
            (0, 30, 0, 0, False, '', '', 0),
        )

    def test_reward_item_catalog_fallback_when_template_missing(self):
        # Mask out the icon pixels inside an existing item card while keeping bright card + bottom-right '4'
        great_4d = _compose_frame('reward-4digit-great.png', (540, 20, 1180, 480)).copy()
        great_4d[348:418, 682:796] = (232, 208, 120)
        item_id, item_name, item_count = stats_ocr.read_expedition_item(great_4d, chapter=2, slot=3)
        self.assertEqual((item_id, item_name, item_count), ('equipment_blueprint', '装备蓝图', 4))


LIVE_FRAMES = [
    'evidence/v0.4-before.png',
    'evidence/expedition-1213-masked.png',
    'evidence/expedition-reward.png',
    'evidence/expedition-reward2-stable.png',
    'evidence/expedition-running.png',
    'evidence/expedition-redeploy.png',
    'evidence/nav-sortie-after.png',
    'evidence/field-sortie/runs/419ea6c8b72b429ead9d1cca4764024a/1794823417720.png',
    'evidence/field-sortie/runs/419ea6c8b72b429ead9d1cca4764024a/1794823566735.png',
]


@unittest.skipUnless(all((ROOT / p).exists() for p in LIVE_FRAMES), 'local evidence frames not present')
class LiveStatsOcrTest(unittest.TestCase):
    def test_home_top_bar_ocr(self):
        r1 = stats_ocr.read_home_resources(_load_rgb('evidence/v0.4-before.png'))
        self.assertIsNotNone(r1)
        self.assertEqual((r1.fuel, r1.ammo, r1.steel, r1.bauxite, r1.precision),
                         (3000000, 3600000, 3200000, 3800000, 'approx'))

        r2 = stats_ocr.read_home_resources(_load_rgb('evidence/expedition-1213-masked.png'))
        self.assertIsNotNone(r2)
        self.assertEqual((r2.fuel, r2.ammo, r2.steel, r2.bauxite, r2.precision),
                         (3200000, 3700000, 3400000, 3900000, 'approx'))

    def test_expedition_reward_vs_sortie_battle_result(self):
        reward_1 = _load_rgb('evidence/expedition-reward.png')
        reward_2 = _load_rgb('evidence/expedition-reward2-stable.png')
        sortie_result = _load_rgb('evidence/field-sortie/runs/419ea6c8b72b429ead9d1cca4764024a/1794823566735.png')

        self.assertTrue(stats_ocr.is_expedition_reward_page(reward_1))
        self.assertTrue(stats_ocr.is_expedition_reward_page(reward_2))
        self.assertFalse(stats_ocr.is_expedition_reward_page(sortie_result))
        self.assertIsNone(stats_ocr.read_expedition_reward(sortie_result))

        got1 = stats_ocr.read_expedition_reward(reward_1, chapter=2, slot=1)
        self.assertIsNotNone(got1)
        self.assertEqual(
            (got1.fuel, got1.ammo, got1.steel, got1.bauxite, got1.great_success, got1.item_id, got1.item_count),
            (264, 309, 35, 35, True, 'ship_blueprint', 1),
        )

        got2 = stats_ocr.read_expedition_reward(reward_2, chapter=3, slot=2)
        self.assertIsNotNone(got2)
        self.assertEqual(
            (got2.fuel, got2.ammo, got2.steel, got2.bauxite, got2.great_success, got2.item_id, got2.item_count),
            (105, 0, 105, 63, True, 'fast_build', 1),
        )

    def test_chapter_matching_handles_shifted_live_frames(self):
        cases = [
            ('evidence/field-sortie/runs/419ea6c8b72b429ead9d1cca4764024a/1794823417720.png', 1),
            ('evidence/nav-sortie-after.png', 2),
            ('evidence/expedition-redeploy.png', 3),
            ('evidence/expedition-running.png', 10),
        ]
        for path, expected in cases:
            with self.subTest(path=path):
                self.assertEqual(stats_ocr.match_expedition_chapter(_load_rgb(path)), expected)

    def test_idle_slot_durations_and_chapter_scan(self):
        ch1 = _load_rgb('evidence/field-sortie/runs/419ea6c8b72b429ead9d1cca4764024a/1794823417720.png')
        self.assertEqual(stats_ocr.read_idle_slot_durations(ch1), {0: 15, 1: 30, 2: 30, 3: 60})
        scan1 = stats_ocr.scan_expedition_chapter(ch1)
        self.assertIsNotNone(scan1)
        self.assertEqual(scan1['chapter'], 1)
        self.assertEqual(scan1['running_slots'], [])
        self.assertEqual([s['rewards'] for s in scan1['slots']], [
            (0, 30, 0, 0), (0, 30, 30, 0), (30, 30, 30, 0), (0, 100, 0, 0)
        ])
        self.assertEqual([s['item'] for s in scan1['slots']], [
            ('', 0), ('fast_repair', 1), ('', 0), ('fast_build', 1)
        ])

        ch2 = _load_rgb('evidence/nav-sortie-after.png')
        self.assertEqual(stats_ocr.read_idle_slot_durations(ch2), {1: 45, 2: 60, 3: 180})
        scan2 = stats_ocr.scan_expedition_chapter(ch2)
        self.assertEqual((scan2['chapter'], scan2['running_slots']), (2, [1]))
        self.assertEqual([s['item'] for s in scan2['slots']], [
            ('ship_blueprint', 1), ('', 0), ('equipment_blueprint', 1), ('fast_repair', 1)
        ])

        ch3 = _load_rgb('evidence/expedition-redeploy.png')
        self.assertEqual(stats_ocr.read_idle_slot_durations(ch3), {0: 240, 2: 300, 3: 480})
        scan3 = stats_ocr.scan_expedition_chapter(ch3)
        self.assertEqual((scan3['chapter'], scan3['running_slots']), (3, [2]))
        self.assertEqual([s['item'] for s in scan3['slots']], [
            ('equipment_blueprint', 1), ('fast_build', 1), ('', 0), ('ship_blueprint', 1)
        ])


if __name__ == '__main__':
    unittest.main()
