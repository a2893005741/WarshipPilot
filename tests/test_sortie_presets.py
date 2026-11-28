"""Sortie preset override and custom snapshot restore tests."""
from pathlib import Path
import tempfile
import unittest

from module.config.config import Config
from module.config.schema import config_values, save_field
from module.config.sortie_presets import (
    CUSTOM_KEY,
    PLAN_SUFFIX,
    PRESET_OVERRIDES,
    PRESET_RESET,
)
from module.config.task_settings import read_tasks


class SortiePresetsTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)

    def test_all_presets_apply_exact_overrides_and_mutual_exclusion(self):
        for task, suffix in PLAN_SUFFIX.items():
            for preset, overrides in PRESET_OVERRIDES.items():
                key = preset + suffix
                with self.subTest(task=task, preset=key):
                    save_field(self.root, f'{task}.Map.{key}', True)
                    legacy = read_tasks(self.root)[task]['legacy']
                    self.assertFalse(legacy[CUSTOM_KEY + suffix])
                    for other in PRESET_OVERRIDES:
                        self.assertEqual(legacy[other + suffix], other == preset)
                    for base, reset_val in PRESET_RESET.items():
                        expected = overrides.get(base, reset_val)
                        self.assertEqual(legacy[base + suffix], expected)

    def test_enable_preset_snapshots_and_custom_restores_across_switches(self):
        # 1. 在 sortie_a 下手动配置自定义参数与非受控参数
        custom_changes = [
            ('sortie_a.Map.章', 7),
            ('sortie_a.Map.图', 3),
            ('sortie_a.Map.终点位置', 2),
            ('sortie_a.Map.两战捞胖次', True),
            ('sortie_a.Battle.二战罗盘', 3),
            ('sortie_a.Battle.第三点阵型', 4),
            ('sortie_a.Battle.三战夜战', True),
            ('sortie_a.Sortie.是否迂回', 2),
            ('sortie_a.Sortie.出征SL', True),
            ('sortie_a.Enemy.判断位置1', '12'),
            ('sortie_a.Enemy.索敌失败处理', 3),
            ('sortie_a.Fleet.满级换船开关', True),
            ('sortie_a.Fleet.满级换船开关4', True),
            # 非受控字段，不应受预设覆盖或恢复影响
            ('sortie_a.Fleet.出征舰队', 2),
            ('sortie_a.Map.胖次方案A', True),
        ]
        for path, val in custom_changes:
            save_field(self.root, path, val)

        # 2. 启用 2-1胖次：保存快照，重置其它受控项并写入 2-1 预设
        save_field(self.root, 'sortie_a.Map.2-1胖次', True)
        legacy = read_tasks(self.root)['sortie_a']['legacy']
        self.assertFalse(legacy['自定义'])
        self.assertTrue(legacy['2-1胖次'])
        self.assertEqual(legacy['章'], 1)
        self.assertEqual(legacy['图'], 0)
        self.assertEqual(legacy['终点位置'], 0)
        self.assertEqual(legacy['一战罗盘'], 2)
        self.assertEqual(legacy['二战罗盘'], 0)
        self.assertEqual(legacy['第三点阵型'], 1)
        self.assertFalse(legacy['三战夜战'])
        self.assertEqual(legacy['是否迂回'], 0)
        self.assertFalse(legacy['出征SL'])
        self.assertEqual(legacy['判断位置1'], '0')
        self.assertEqual(legacy['索敌失败处理'], 1)
        self.assertFalse(legacy['满级换船开关'])
        self.assertFalse(legacy['满级换船开关4'])
        # 非受控字段保留
        self.assertEqual(legacy['出征舰队'], 2)
        self.assertTrue(legacy['胖次方案A'])
        self.assertIn('sortie_a', Config(self.root).section('PresetSnapshots'))

        # 3. 连续切换多个预设，并在预设下微调某字段，原始快照不被覆写
        save_field(self.root, 'sortie_a.Map.6-1炸鱼', True)
        save_field(self.root, 'sortie_a.Map.9-1炸鱼', True)
        save_field(self.root, 'sortie_a.Map.两战捞胖次', True)
        legacy_mid = read_tasks(self.root)['sortie_a']['legacy']
        self.assertTrue(legacy_mid['9-1炸鱼'])
        self.assertFalse(legacy_mid['2-1胖次'])
        self.assertEqual(legacy_mid['章'], 8)
        self.assertTrue(legacy_mid['二战夜战'])

        # 4. 启用 自定义：完整恢复最初的自定义设置并清理快照
        save_field(self.root, 'sortie_a.Map.自定义', True)
        restored = read_tasks(self.root)['sortie_a']['legacy']
        self.assertTrue(restored['自定义'])
        self.assertFalse(restored['9-1炸鱼'])
        self.assertEqual(restored['章'], 7)
        self.assertEqual(restored['图'], 3)
        self.assertEqual(restored['终点位置'], 2)
        self.assertTrue(restored['两战捞胖次'])
        self.assertEqual(restored['二战罗盘'], 3)
        self.assertEqual(restored['第三点阵型'], 4)
        self.assertTrue(restored['三战夜战'])
        self.assertEqual(restored['是否迂回'], 2)
        self.assertTrue(restored['出征SL'])
        self.assertEqual(restored['判断位置1'], '12')
        self.assertEqual(restored['索敌失败处理'], 3)
        self.assertTrue(restored['满级换船开关'])
        self.assertTrue(restored['满级换船开关4'])
        self.assertEqual(restored['出征舰队'], 2)
        self.assertTrue(restored['胖次方案A'])
        self.assertNotIn('sortie_a', Config(self.root).section('PresetSnapshots'))

    def test_turning_off_only_preset_falls_back_to_custom_and_restores(self):
        save_field(self.root, 'sortie_b.Map.章B', 6)
        save_field(self.root, 'sortie_b.Map.图B', 2)
        save_field(self.root, 'sortie_b.Map.5-2炸鱼B', True)
        self.assertEqual(read_tasks(self.root)['sortie_b']['legacy']['章B'], 4)

        save_field(self.root, 'sortie_b.Map.5-2炸鱼B', False)
        restored = read_tasks(self.root)['sortie_b']['legacy']
        self.assertTrue(restored['自定义B'])
        self.assertFalse(restored['5-2炸鱼B'])
        self.assertEqual(restored['章B'], 6)
        self.assertEqual(restored['图B'], 2)
        self.assertNotIn('sortie_b', Config(self.root).section('PresetSnapshots'))

    def test_enabling_custom_without_snapshot_preserves_existing_settings(self):
        save_field(self.root, 'sortie.Map.章C', 4)
        save_field(self.root, 'sortie.Map.图C', 2)
        save_field(self.root, 'sortie.Map.自定义C', True)
        legacy = read_tasks(self.root)['sortie']['legacy']
        self.assertTrue(legacy['自定义C'])
        self.assertFalse(legacy['6-1避轻母C'])
        self.assertEqual(legacy['章C'], 4)
        self.assertEqual(legacy['图C'], 2)

    def test_plans_are_isolated_from_each_other(self):
        save_field(self.root, 'sortie_a.Map.章', 7)
        save_field(self.root, 'sortie_b.Map.章B', 3)
        save_field(self.root, 'sortie_a.Map.2-1胖次', True)
        save_field(self.root, 'sortie_b.Map.8-1炸鱼B', True)

        self.assertEqual(config_values(self.root, 'sortie_a')['values']['Map']['章'], 1)
        self.assertEqual(config_values(self.root, 'sortie_b')['values']['Map']['章B'], 7)

        save_field(self.root, 'sortie_a.Map.自定义', True)
        self.assertEqual(config_values(self.root, 'sortie_a')['values']['Map']['章'], 7)
        self.assertEqual(config_values(self.root, 'sortie_b')['values']['Map']['章B'], 7)
        self.assertTrue(config_values(self.root, 'sortie_b')['values']['Map']['8-1炸鱼B'])


if __name__ == '__main__':
    unittest.main()
