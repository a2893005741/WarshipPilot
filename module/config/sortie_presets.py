"""Sortie plan presets (from original UI ui.48..119) and custom snapshot restore."""
from copy import deepcopy

PLAN_SUFFIX = {'sortie_a': '', 'sortie_b': 'B', 'sortie': 'C'}
CUSTOM_KEY = '自定义'

# 原脚本 ui.48 / ui.72 / ui.96（重置）清零的 31 个受控配置字段。
PRESET_RESET = {
    '章': 0, '图': 0, '终点位置': 0, '两战捞胖次': False,
    '一战罗盘': 0, '二战罗盘': 0, '三战罗盘': 0, '四战罗盘': 0, '五战罗盘': 0, '六战罗盘': 0,
    '第一点阵型': 1, '第二点阵型': 1, '第三点阵型': 1, '第四点阵型': 1, '第五点阵型': 1, '第六点阵型': 1,
    '一战夜战': False, '二战夜战': False, '三战夜战': False, '四战夜战': False, '五战夜战': False, '六战夜战': False,
    '是否迂回': 0, '资源点SL': False, '出征SL': False,
    '判断位置1': '0', '判断位置EX1': '0', '判断位置EX2': '0', '索敌失败处理': 1,
    '满级换船开关': False, '满级换船开关2': False, '满级换船开关3': False, '满级换船开关4': False,
}

# 原脚本 ui.50..71 / ui.74..95 / ui.98..119 各预设的精确参数覆盖表。
PRESET_OVERRIDES = {
    '2-1胖次': {'章': 1, '图': 0, '终点位置': 0, '一战罗盘': 2},
    '2-2偷油': {'章': 1, '图': 1, '终点位置': 1, '一战罗盘': 1, '二战罗盘': 1},
    '2-3偷油': {'章': 1, '图': 2, '终点位置': 2, '一战罗盘': 1, '二战罗盘': 1, '资源点SL': True},
    '3-1偷弹': {'章': 2, '图': 0, '终点位置': 1, '二战罗盘': 2, '资源点SL': True},
    '3-1偷弹避战巡': {'章': 2, '图': 0, '终点位置': 1, '二战罗盘': 2, '资源点SL': True},
    '4-3偷铝': {'章': 3, '图': 2, '终点位置': 1, '一战罗盘': 2, '资源点SL': True},
    '4-3偷铝避轻母': {'章': 3, '图': 2, '终点位置': 1, '一战罗盘': 2, '资源点SL': True},
    '4-3偷铝避战巡': {'章': 3, '图': 2, '终点位置': 1, '一战罗盘': 2, '资源点SL': True},
    '5-2炸鱼': {'章': 4, '图': 1, '终点位置': 0, '一战罗盘': 5, '第一点阵型': 4, '一战夜战': True},
    '5-3偷钢': {'章': 4, '图': 2, '终点位置': 1, '一战罗盘': 2, '资源点SL': True},
    '6-1炸鱼': {'章': 5, '图': 0, '终点位置': 0, '一战罗盘': 3, '第一点阵型': 4, '一战夜战': True},
    '6-1避轻母': {'章': 5, '图': 0, '终点位置': 0, '一战罗盘': 3, '第一点阵型': 4},
    '7-1炸鱼': {'章': 6, '图': 0, '终点位置': 0, '一战罗盘': 0, '第一点阵型': 4, '一战夜战': True},
    '7-2练鱼': {'章': 6, '图': 1, '终点位置': 0, '一战罗盘': 5, '第一点阵型': 3, '一战夜战': False},
    '8-1炸鱼': {'章': 7, '图': 0, '终点位置': 0, '一战罗盘': 1, '第一点阵型': 4, '一战夜战': True},
    '8-1只打轻巡': {'章': 7, '图': 0, '终点位置': 0, '一战罗盘': 1, '第一点阵型': 4},
    '8-1不打重巡': {'章': 7, '图': 0, '终点位置': 0, '一战罗盘': 1, '第一点阵型': 4, '一战夜战': True},
    '8-2炸鱼': {'章': 7, '图': 1, '终点位置': 0, '一战罗盘': 3, '第一点阵型': 4, '一战夜战': True},
    '8-2不打重巡': {'章': 7, '图': 1, '终点位置': 0, '一战罗盘': 3, '第一点阵型': 4, '一战夜战': True},
    '8-5不打轻巡': {
        '章': 7, '图': 4, '终点位置': 1, '一战罗盘': 3,
        '第一点阵型': 3, '第二点阵型': 3, '一战夜战': True, '二战夜战': True,
    },
    '9-1炸鱼': {
        '章': 8, '图': 0, '终点位置': 0, '一战罗盘': 4, '第一点阵型': 4, '一战夜战': True,
        '二战罗盘': 1, '第二点阵型': 4, '二战夜战': True,
    },
    '9-2炸鱼': {'章': 8, '图': 1, '终点位置': 0, '一战罗盘': 5, '第一点阵型': 4, '一战夜战': True},
}

PRESET_HELP = {
    '2-1胖次': '4条船去',
    '2-2偷油': '推荐萤火虫+信赖',
    '2-3偷油': '单欧根全满装甲',
    '3-1偷弹': '建议萤火虫+信赖或者4Z驱',
    '3-1偷弹避战巡': '建议萤火虫+信赖或者4Z驱,遇到战巡回港',
    '4-3偷铝': '4Z驱或者满装甲BSM',
    '4-3偷铝避轻母': '4Z驱或者满装甲BSM',
    '4-3偷铝避战巡': '4-3偷铝避战巡',
    '5-2炸鱼': '最早炸鱼地,旗舰要低速,最多一条驱逐',
    '5-3偷钢': '拿桶换钢,敌人非常强,要求全高速',
    '6-1炸鱼': '练级圣地,要带条低速,炸鱼,避轻母和雷巡',
    '6-1避轻母': '练级圣地,要带条低速,炸鱼和雷巡,避轻母',
    '7-1炸鱼': '混合练级地',
    '7-2练鱼': '7-2F点,对面没反潜,适合全潜艇练级',
    '8-1炸鱼': '练级圣地,舰队速度≥30节,只打潜艇,不打轻巡和重巡',
    '8-1只打轻巡': '练级圣地,舰队速度≥30节,只打轻巡,不打潜艇和重巡',
    '8-1不打重巡': '练级圣地,舰队速度≥30节,遇到重巡撤退',
    '8-2炸鱼': '练级圣地,驱逐当旗舰',
    '8-2不打重巡': '驱逐当旗舰,遇到重巡撤退',
    '8-5不打轻巡': '建议全潜艇队去',
    '9-1炸鱼': '9-1B只打潜艇',
    '9-2炸鱼': '9-2C只打潜艇',
}


def _restore_custom(config, task, legacy, managed_keys, preset_keys, custom_key, snapshots):
    """Turn off all presets, enable custom mode, and restore any saved snapshot."""
    for pk in preset_keys:
        legacy[pk] = False
    legacy[custom_key] = True
    snap = snapshots.get(task)
    if isinstance(snap, dict):
        for k in managed_keys:
            if k in snap:
                legacy[k] = deepcopy(snap[k])
        snapshots.pop(task, None)
        config.save_section('PresetSnapshots', snapshots)


def apply_sortie_preset(config, task, key, value, legacy, defaults):
    """Apply preset overrides with snapshot backup, or restore saved custom settings.

    Must be called under ``config.lock``. Returns True if ``key`` is a preset or
    custom switch of ``task`` and ``legacy`` has been updated.
    """
    if task not in PLAN_SUFFIX:
        return False
    suffix = PLAN_SUFFIX[task]
    custom_key = CUSTOM_KEY + suffix
    preset_map = {base + suffix: base for base in PRESET_OVERRIDES}
    if key not in preset_map and key != custom_key:
        return False

    managed_keys = {base + suffix: deepcopy(default) for base, default in PRESET_RESET.items()}
    raw_snapshots = config.section('PresetSnapshots')
    snapshots = dict(raw_snapshots) if isinstance(raw_snapshots, dict) else {}

    if key in preset_map and value is True:
        # 仅在首次从非预设态切入预设时保存快照；在预设间连续切换保留最初的自定义设置。
        if task not in snapshots:
            snapshots[task] = {k: deepcopy(legacy.get(k, defaults.get(k, v))) for k, v in managed_keys.items()}
            config.save_section('PresetSnapshots', snapshots)
        legacy[custom_key] = False
        for pk in preset_map:
            legacy[pk] = (pk == key)
        for k, v in managed_keys.items():
            legacy[k] = deepcopy(v)
        for base, v in PRESET_OVERRIDES[preset_map[key]].items():
            legacy[base + suffix] = deepcopy(v)
        return True

    if key == custom_key and value is True:
        _restore_custom(config, task, legacy, managed_keys, preset_map, custom_key, snapshots)
        return True

    if key in preset_map and value is False:
        legacy[key] = False
        custom_on = bool(legacy.get(custom_key, defaults.get(custom_key, False)))
        if not custom_on and not any(bool(legacy.get(pk, defaults.get(pk, False))) for pk in preset_map):
            _restore_custom(config, task, legacy, managed_keys, preset_map, custom_key, snapshots)
        return True

    # 关闭自定义开关时只更新自身状态，不动已有配置和快照。
    legacy[custom_key] = False
    return True
