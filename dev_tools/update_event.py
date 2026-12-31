"""标准化《战舰少女R》活动出征更新流水线工具：capture -> build -> sync -> verify。"""
import argparse
import base64
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import unittest

import cv2
import numpy as np
import yaml

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from module.config.config_updater import build as build_config_files
from module.event.adapter import EventAdapter, EventConfig, load_event_config

DEFAULT_HOST = 'DESKTOP-3F63TNA'
DEFAULT_SERIAL = '127.0.0.1:16416'
DEFAULT_CROPS: dict[str, tuple[int, int, int, int]] = {
    'overview_title': (560, 20, 800, 62),
    'mode_btn': (20, 650, 175, 700),
    'detail_points_header': (985, 92, 1230, 140),
    'detail_prep_btn': (988, 598, 1228, 646),
    'detail_close_btn': (1208, 49, 1257, 99),
    'detail_stage_title': (90, 50, 315, 82),
    'entry_alpha': (1050, 410, 1162, 450),
    'entry_beta': (1050, 479, 1162, 519),
}
DEFAULT_ROIS: dict[str, tuple[int, int, int, int]] = {
    'overview_title': (548, 14, 812, 68),
    'overview_mode_btn': (10, 642, 188, 708),
    'detail_prep_btn': (978, 590, 1240, 654),
    'detail_points_header': (978, 86, 1238, 148),
    'detail_stage_title': (82, 44, 326, 88),
    'entry_alpha': (1042, 404, 1170, 456),
    'entry_beta': (1042, 473, 1170, 525),
}
DEFAULT_COLOR_CHECK: dict[str, tuple[int, int, int, int]] = {
    'title_box': (565, 22, 795, 60),
    'mode_btn_box': (24, 654, 170, 696),
}


def _decode_bgr(path: Path) -> np.ndarray:
    img = cv2.imdecode(np.frombuffer(path.read_bytes(), np.uint8), cv2.IMREAD_COLOR)
    if img is None or img.shape[:2] != (720, 1280):
        raise ValueError(f'截图必须是 1280x720 PNG：{path}')
    return img


def _save_crop(bgr: np.ndarray, box: tuple[int, int, int, int], out_path: Path) -> None:
    x1, y1, x2, y2 = box
    ok, buf = cv2.imencode('.png', bgr[y1:y2, x1:x2])
    if not ok:
        raise RuntimeError(f'模板编码失败：{out_path}')
    out_path.write_bytes(buf.tobytes())


def detect_detail_buttons(bgr: np.ndarray) -> dict[str, tuple[int, int]]:
    """从单图出击准备页 1280x720 画面自动定位入口、出击准备与关闭按钮中心。"""
    b, g, r = bgr[:, :, 0].astype(int), bgr[:, :, 1].astype(int), bgr[:, :, 2].astype(int)

    blue_mask = (b > 180) & (g > 100) & (g < 185) & (r < 65)
    blue_mask[:, :950] = False
    num, _, stats, centroids = cv2.connectedComponentsWithStats(blue_mask.astype(np.uint8))

    prep_center = (1108, 621)
    blue_entry_centers: list[tuple[int, int]] = []
    for i in range(1, num):
        x, y, w, h, area = stats[i]
        if area < 1500:
            continue
        cx, cy = round(float(centroids[i][0])), round(float(centroids[i][1]))
        if y >= 560 and w >= 180:
            prep_center = (cx, cy)
        elif 380 <= y <= 550 and 90 <= w <= 150:
            blue_entry_centers.append((cx, cy))

    gray_mask = (np.abs(b - g) < 12) & (np.abs(g - r) < 12) & (r > 120) & (r < 190)
    gray_mask[:, :980] = False
    gray_mask[:, 1220:] = False
    gray_mask[:360, :] = False
    gray_mask[560:, :] = False
    num, _, stats, centroids = cv2.connectedComponentsWithStats(gray_mask.astype(np.uint8))
    gray_entry_centers: list[tuple[int, int]] = []
    for i in range(1, num):
        x, y, w, h, area = stats[i]
        if area >= 1500 and 90 <= w <= 150:
            gray_entry_centers.append((round(float(centroids[i][0])), round(float(centroids[i][1]))))

    all_entries = sorted(blue_entry_centers + gray_entry_centers, key=lambda pt: pt[1])
    alpha_center = all_entries[0] if len(all_entries) >= 1 else (1105, 430)
    beta_center = all_entries[1] if len(all_entries) >= 2 else (1106, 498)

    red_mask = (r > 120) & (g < 45) & (b < 45)
    red_mask[:30, :] = False
    red_mask[130:, :] = False
    red_mask[:, :1180] = False
    num, _, stats, centroids = cv2.connectedComponentsWithStats(red_mask.astype(np.uint8))
    close_center = (1232, 74)
    for i in range(1, num):
        if stats[i][4] >= 400:
            close_center = (round(float(centroids[i][0])), round(float(centroids[i][1])))
            break

    return {
        'alpha': alpha_center,
        'beta': beta_center,
        'prep': prep_center,
        'close': close_center,
    }


def _classify_button_bg(bgr: np.ndarray, box: tuple[int, int, int, int]) -> str:
    """判断单图右侧入口按钮底色：'on'(蓝)、'off'(深灰) 或 'locked'(浅灰 ---)。"""
    x1, y1, x2, y2 = box
    patch = bgr[y1 + 4:y1 + 14, x1 + 6:x1 + 26]
    mean_b, mean_g, mean_r = [float(v) for v in patch.mean(axis=(0, 1))]
    if mean_b - mean_r > 80:
        return 'on'
    if abs(mean_b - mean_r) < 15:
        return 'locked' if mean_r >= 160 else 'off'
    return 'unknown'


def _find_capture_files(capture_dir: Path) -> dict[str, Path]:
    files = {p.name: p for p in sorted(capture_dir.rglob('*.png'))}
    if not files:
        raise FileNotFoundError(f'目录中未找到任何 PNG 截图：{capture_dir}')
    return files


def _pick_by_pattern(files: dict[str, Path], pattern: str) -> Path:
    regex = re.compile(pattern, re.I)
    for name, path in files.items():
        if regex.search(name):
            return path
    raise FileNotFoundError(f'缺少匹配 {pattern!r} 的实机截图')


def build_event_assets(capture_dir: Path, meta: dict, resources: Path = ROOT) -> EventConfig:
    """从 1280x720 实机截图裁剪静态模板并生成 assets/game/event/config.json，然后全量自检。"""
    files = _find_capture_files(capture_dir)
    hard_path = _pick_by_pattern(files, r'overview_hard')
    normal_path = _pick_by_pattern(files, r'overview_normal')
    stage_paths = {num: _pick_by_pattern(files, rf'(?:^|_)ex{num}(?:\D|$)') for num in range(7, 13)}

    hard_bgr = _decode_bgr(hard_path)
    normal_bgr = _decode_bgr(normal_path)
    stage_bgrs = {num: _decode_bgr(p) for num, p in stage_paths.items()}

    # 搜索所有单图截图（含 10b_* 等补充入口截图），自动找齐 α_on/off、β_on/off 与 locked 样本
    detail_candidates: list[np.ndarray] = list(stage_bgrs.values())
    for name, path in files.items():
        if re.search(r'(entry|alpha|beta|10b)', name, re.I):
            detail_candidates.append(_decode_bgr(path))

    alpha_box = tuple(meta.get('crops', {}).get('entry_alpha', DEFAULT_CROPS['entry_alpha']))
    beta_box = tuple(meta.get('crops', {}).get('entry_beta', DEFAULT_CROPS['entry_beta']))

    alpha_on_bgr = alpha_off_bgr = beta_on_bgr = beta_off_bgr = locked_bgr = None
    for img in detail_candidates:
        a_kind = _classify_button_bg(img, alpha_box)
        b_kind = _classify_button_bg(img, beta_box)
        if a_kind == 'on' and alpha_on_bgr is None:
            alpha_on_bgr = img
        elif a_kind == 'off' and alpha_off_bgr is None:
            alpha_off_bgr = img
        if b_kind == 'on' and beta_on_bgr is None:
            beta_on_bgr = img
        elif b_kind == 'off' and beta_off_bgr is None:
            beta_off_bgr = img
        elif b_kind == 'locked' and locked_bgr is None:
            locked_bgr = img

    missing = [
        label for label, obj in (
            ('entry_alpha_on', alpha_on_bgr),
            ('entry_alpha_off', alpha_off_bgr),
            ('entry_beta_on', beta_on_bgr),
            ('entry_beta_off', beta_off_bgr),
            ('entry_locked', locked_bgr),
        ) if obj is None
    ]
    if missing:
        raise RuntimeError(f'双入口实机截图样本不完整，缺少：{", ".join(missing)}')

    out_dir = resources / 'assets' / 'game' / 'event'
    out_dir.mkdir(parents=True, exist_ok=True)
    crops = {k: tuple(meta.get('crops', {}).get(k, v)) for k, v in DEFAULT_CROPS.items()}

    _save_crop(hard_bgr, crops['overview_title'], out_dir / 'overview_title_hard.png')
    _save_crop(normal_bgr, crops['overview_title'], out_dir / 'overview_title_normal.png')
    _save_crop(hard_bgr, crops['mode_btn'], out_dir / 'mode_btn_hard.png')
    _save_crop(normal_bgr, crops['mode_btn'], out_dir / 'mode_btn_normal.png')
    _save_crop(stage_bgrs[7], crops['detail_points_header'], out_dir / 'detail_points_header.png')
    _save_crop(stage_bgrs[7], crops['detail_prep_btn'], out_dir / 'detail_prep_btn.png')
    _save_crop(stage_bgrs[7], crops['detail_close_btn'], out_dir / 'detail_close_btn.png')
    for num, img in stage_bgrs.items():
        _save_crop(img, crops['detail_stage_title'], out_dir / f'stage_ex{num}.png')

    _save_crop(alpha_on_bgr, crops['entry_alpha'], out_dir / 'entry_alpha_on.png')
    _save_crop(alpha_off_bgr, crops['entry_alpha'], out_dir / 'entry_alpha_off.png')
    _save_crop(beta_on_bgr, crops['entry_beta'], out_dir / 'entry_beta_on.png')
    _save_crop(beta_off_bgr, crops['entry_beta'], out_dir / 'entry_beta_off.png')
    _save_crop(locked_bgr, crops['entry_beta'], out_dir / 'entry_locked.png')

    # 用 OpenCV 从实机单图测量按钮中心，同时允许 meta.json 显式覆写
    btns = detect_detail_buttons(alpha_off_bgr)
    meta_entries = meta.get('entry_btns', {})
    config_dict = {
        'name': str(meta['name']),
        'slug': str(meta.get('slug') or 'event'),
        'home_banner_center': list(meta.get('home_banner_center', [1188, 348])),
        'overview_back_btn': list(meta.get('overview_back_btn', [48, 42])),
        'overview_mode_btn': list(meta.get('overview_mode_btn', [90, 680])),
        'detail_close_btn': list(meta.get('detail_close_btn', btns['close'])),
        'detail_prep_btn': list(meta.get('detail_prep_btn', btns['prep'])),
        'entry_btns': {
            'alpha': list(meta_entries.get('alpha', btns['alpha'])),
            'beta': list(meta_entries.get('beta', btns['beta'])),
        },
        'hard_stage_centers': {str(k): list(v) for k, v in meta['hard_stage_centers'].items()},
        'stage_names': {str(k): str(v) for k, v in meta['stage_names'].items()},
        'dual_entry_stages': sorted(int(x) for x in meta.get('dual_entry_stages', [9, 10, 11, 12])),
        'rois': {k: list(meta.get('rois', {}).get(k, v)) for k, v in DEFAULT_ROIS.items()},
        'crops': {k: list(v) for k, v in crops.items()},
        'color_check': {k: list(meta.get('color_check', {}).get(k, v)) for k, v in DEFAULT_COLOR_CHECK.items()},
    }
    (out_dir / 'config.json').write_text(json.dumps(config_dict, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')

    cfg = load_event_config(resources)
    verify_captures(capture_dir, resources)
    return cfg


def verify_captures(capture_dir: Path, resources: Path = ROOT) -> list[dict]:
    """用 EventAdapter 对 capture_dir 全部实机截图执行 100% 识别检验。"""
    adapter = EventAdapter(resources)
    files = _find_capture_files(capture_dir)
    results: list[dict] = []
    for name, path in files.items():
        bgr = _decode_bgr(path)
        rgb = cv2.cvtColor(bgr, cv2.COLOR_BGR2RGB)
        ov = adapter.detect_overview(rgb)
        st = adapter.detect_stage_detail(rgb)
        ent = adapter.detect_entry_states(rgb)
        results.append({'file': name, 'overview': ov, 'stage': st, 'entries': ent})

        if re.search(r'overview_hard', name, re.I) and ov != 'hard':
            raise AssertionError(f'{name} 应识别为 hard 总览，实际={ov!r}')
        if re.search(r'overview_normal', name, re.I) and ov != 'normal':
            raise AssertionError(f'{name} 应识别为 normal 总览，实际={ov!r}')
        m = re.search(r'(?:^|_)ex(\d+)(?:_|\.)', name, re.I)
        if m:
            expected_stage = int(m.group(1))
            if st != expected_stage:
                raise AssertionError(f'{name} 应识别为 Ex-{expected_stage}，实际={st!r}')
            if ent[0] is None or ent[1] is None:
                raise AssertionError(f'{name} 入口状态识别失败：entries={ent!r}')
        if re.fullmatch(r'(?:\d+_)?(?:home|back_home|sortie_prep)\.png', name, re.I):
            if ov is not None or st is not None:
                raise AssertionError(f'{name} 不应误识别为活动总览或单图页：ov={ov!r}, st={st!r}')
    return results


def _format_dual_range(dual_stages: frozenset[int]) -> str:
    ordered = sorted(dual_stages)
    if not ordered:
        return '无双入口关卡'
    if ordered == list(range(ordered[0], ordered[-1] + 1)):
        return f'Ex-{ordered[0]} ～ Ex-{ordered[-1]}'
    return '、'.join(f'Ex-{s}' for s in ordered)


def sync_project(resources: Path = ROOT, event_cfg: EventConfig | None = None) -> EventConfig:
    """将当前活动 config.json 同步到 YAML 配置、README 与生成式 JSON。"""
    cfg = event_cfg or load_event_config(resources)
    arg_dir = resources / 'module' / 'config' / 'argument'

    # 1. 更新 argument.yaml 中的章选项 label (value == 10)
    arg_path = arg_dir / 'argument.yaml'
    arg_data = yaml.safe_load(arg_path.read_text(encoding='utf-8'))
    for task_name, group_key, field_key in (
        ('sortie_a', 'Map', '章'),
        ('sortie_b', 'Map', '章B'),
        ('sortie', 'Map', '章C'),
    ):
        for opt in arg_data[task_name][group_key][field_key]['option']:
            if opt.get('value') == 10:
                opt['label'] = cfg.name
    arg_path.write_text(yaml.dump(arg_data, allow_unicode=True, sort_keys=False), encoding='utf-8')

    # 2. 更新 override.yaml 中三套方案的章 / 图 / 入口帮助文本
    ov_path = arg_dir / 'override.yaml'
    ov_data = yaml.safe_load(ov_path.read_text(encoding='utf-8')) or {}
    first_stage = cfg.stage_names.get(7, 'Ex-7').removesuffix('(困难)')
    last_stage = cfg.stage_names.get(12, 'Ex-12').removesuffix('(困难)')
    dual_text = _format_dual_range(cfg.dual_entry_stages)

    for prefix, suffix in (('sortie_a.Map', ''), ('sortie_b.Map', 'B'), ('sortie.Map', 'C')):
        ov_data.setdefault(f'{prefix}.章{suffix}', {})['help'] = (
            f'选择「{cfg.name}」即进入当前活动（活动图需保持“自定义”开启）。'
        )
        ov_data.setdefault(f'{prefix}.图{suffix}', {})['help'] = (
            f'普通章节选一～六；《{cfg.name}》模式下选七～十二对应困难 {first_stage}～{last_stage}。'
        )
        ov_data.setdefault(f'{prefix}.入口{suffix}', {})['help'] = (
            f'仅《{cfg.name}》{dual_text} 生效，可选择 α 或 β 入口（需先在游戏内解锁对应入口）。'
        )
    ov_path.write_text(yaml.dump(ov_data, allow_unicode=True, sort_keys=False), encoding='utf-8')

    # 3. 同步 README.md 活动出征说明段落
    readme_path = resources / 'README.md'
    readme_text = readme_path.read_text(encoding='utf-8')
    ordered_dual = sorted(cfg.dual_entry_stages)
    if ordered_dual and ordered_dual == list(range(ordered_dual[0], ordered_dual[-1] + 1)):
        dual_md = f'在 `Ex-{ordered_dual[0]}` ～ `Ex-{ordered_dual[-1]}` '
    elif ordered_dual:
        dual_md = '在 ' + '、'.join(f'`Ex-{s}`' for s in ordered_dual) + ' '
    else:
        dual_md = ''
    entry_note = f'（支持{dual_md}自动切换 `α` / `β` 入口）' if dual_md else ''
    replacement = (
        f'活动出征保持「自定义」开启、将「章」设为「{cfg.name}」并选「图」七～十二，'
        f'即可自动出征《{cfg.name}》困难模式 `Ex-7` ～ `Ex-12`{entry_note}。'
    )
    updated_readme, count = re.subn(
        r'活动出征保持「自定义」开启、将「章」设为「[^」]+」并选「图」七～十二，即可自动出征《[^》]+》困难模式 `Ex-7` ～ `Ex-12`(?:（[^）]+）)?。',
        replacement,
        readme_text,
    )
    if count:
        readme_path.write_text(updated_readme, encoding='utf-8')

    # 4. 仅在操作真实项目目录时直接运行 config_updater（或按 resources 路径写入）
    if resources.resolve() == ROOT.resolve():
        build_config_files()
    else:
        _build_config_files_for(arg_dir, resources / 'config' / 'template.json')
    return cfg


def _build_config_files_for(folder: Path, template_out: Path) -> None:
    load = lambda name: yaml.safe_load((folder / name).read_text(encoding='utf-8')) or {}
    task, args, labels = load('task.yaml'), load('argument.yaml'), load('gui.yaml')
    for name in ('default.yaml', 'override.yaml'):
        for path, values in load(name).items():
            owner, group, argument = path.split('.', 2)
            args[owner][group][argument].update(values)
    schema = {'menu': task['menu'], 'tasks': task['tasks'], 'groups': labels, 'args': args}
    for name, value in [('args.json', args), ('menu.json', task['menu']), ('schema.json', schema)]:
        (folder / name).write_text(json.dumps(value, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
    template = {
        'schema_version': 2,
        'Device': {'serial': '', 'interval': 3, 'screenshot_method': 'nemu_ipc',
                   'control_method': 'ADB', 'mumu_path': '', 'auto_restart_emulator': True},
        'Tasks': {t: {g: {n: f['value'] for n, f in fields.items()} for g, fields in groups.items()}
                  for t, groups in args.items()},
        'Scheduler': {'Enable': False, 'NextRun': {}},
    }
    template_out.parent.mkdir(parents=True, exist_ok=True)
    template_out.write_text(json.dumps(template, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')


def _run_remote_python(host: str, py_code: str) -> str:
    cred_path = Path(os.environ['LOCALAPPDATA']) / 'Codex' / 'Credentials' / f'{host}.xml'
    if not cred_path.is_file():
        raise FileNotFoundError(f'未找到远端主机凭据：{cred_path}')
    enc = base64.b64encode(py_code.encode('utf-8')).decode('ascii')
    ps = (
        f"$cred = Import-Clixml -LiteralPath '{cred_path}'; "
        f"Invoke-Command -ComputerName {host} -Credential $cred -ArgumentList '{enc}' -ScriptBlock {{ "
        f"param($e); & 'D:\\WarshipPilot\\.venv\\Scripts\\python.exe' -c \"import base64; exec(base64.b64decode('$e'))\" }}"
    )
    proc = subprocess.run(['powershell', '-NoProfile', '-Command', ps], capture_output=True, text=True, encoding='utf-8')
    if proc.returncode != 0:
        raise RuntimeError(f'远端执行失败：\n{proc.stderr}\n{proc.stdout}')
    return proc.stdout.strip()


def _parse_xy(raw: str) -> tuple[int, int]:
    parts = [int(p.strip()) for p in raw.split(',')]
    if len(parts) != 2:
        raise ValueError(f'坐标格式应为 X,Y：{raw}')
    return parts[0], parts[1]


def _parse_stage_coords(raw: str) -> dict[int, tuple[int, int]]:
    out: dict[int, tuple[int, int]] = {}
    for item in raw.split(';'):
        item = item.strip()
        if not item:
            continue
        k, v = item.split(':', 1)
        out[int(k.strip())] = _parse_xy(v)
    if set(out) != set(range(7, 13)):
        raise ValueError(f'--coords 必须包含 7..12 六个关卡坐标，当前：{sorted(out)}')
    return out


def cmd_capture(args: argparse.Namespace) -> None:
    out_dir = Path(args.out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    serial = args.serial

    remote_prelude = f"""
import sys, json, urllib.request, base64, subprocess, time
from pathlib import Path
sys.path.insert(0, 'D:/WarshipPilot')
from module.config.config import Config
from module.device.adb_client import find_adb

root = Path('D:/WarshipPilot')
key = Config(root).deploy()['WebUI']['AccessCode']
adb = find_adb(root)
headers = {{'Authorization': 'Bearer ' + key}}

def get_frame():
    req = urllib.request.Request('http://127.0.0.1:22680/api/frame', headers=headers)
    with urllib.request.urlopen(req, timeout=30) as r:
        return int(r.headers.get('X-Frame-Id', '0')), r.read()

def tap_wait(x, y, wait=2.2):
    fid0, _ = get_frame()
    subprocess.run([adb, '-s', {serial!r}, 'shell', 'input', 'tap', str(x), str(y)], check=True)
    time.sleep(wait)
    deadline = time.monotonic() + 6.0
    fid1, raw = fid0, b''
    while time.monotonic() < deadline:
        fid1, raw = get_frame()
        if fid1 > fid0:
            break
        time.sleep(0.4)
    return fid1, raw
"""

    def save_remote_frames(raw_json: str) -> None:
        data = json.loads(raw_json)
        for name, b64 in data.items():
            dest = out_dir / f'{name}.png'
            dest.write_bytes(base64.b64decode(b64))
            print(f'已保存：{dest}')

    if args.step == 'home':
        code = remote_prelude + "\n_, raw = get_frame()\nprint(json.dumps({'01_home': base64.b64encode(raw).decode('ascii')}))\n"
        save_remote_frames(_run_remote_python(args.host, code))
        return

    if args.step == 'overview':
        bx, by = _parse_xy(args.banner)
        mx, my = _parse_xy(args.mode_btn)
        code = remote_prelude + f"""
out = {{}}
_, raw0 = tap_wait({bx}, {by}, 2.6)
out['02_overview_initial'] = base64.b64encode(raw0).decode('ascii')
_, raw1 = tap_wait({mx}, {my}, 2.4)
out['03_overview_toggled'] = base64.b64encode(raw1).decode('ascii')
_, raw2 = tap_wait({mx}, {my}, 2.4)
out['04_overview_restored'] = base64.b64encode(raw2).decode('ascii')
print(json.dumps(out))
"""
        save_remote_frames(_run_remote_python(args.host, code))
        # 按红蓝通道自动命名 03_overview_normal.png / 04_overview_hard.png
        final_is_hard = False
        for candidate in ('02_overview_initial.png', '03_overview_toggled.png', '04_overview_restored.png'):
            p = out_dir / candidate
            bgr = _decode_bgr(p)
            title = bgr[22:60, 565:795].astype(np.int16)
            rb = float(np.mean(title[:, :, 2] - title[:, :, 0]))
            if rb > 30:
                (out_dir / '04_overview_hard.png').write_bytes(p.read_bytes())
                if candidate == '04_overview_restored.png':
                    final_is_hard = True
            elif rb < -30:
                (out_dir / '03_overview_normal.png').write_bytes(p.read_bytes())
        if not final_is_hard:
            _run_remote_python(args.host, remote_prelude + f"\ntap_wait({mx}, {my}, 2.4)\n")
        print('已根据标题色调整理 03_overview_normal.png 与 04_overview_hard.png，并确保停留在困难模式')
        return

    if args.step == 'stages':
        coords = _parse_stage_coords(args.coords)
        seq = [(num, coords[num][0], coords[num][1]) for num in range(7, 13)]
        code = remote_prelude + f"""
out = {{}}
for num, sx, sy in {seq!r}:
    _, raw = tap_wait(sx, sy, 2.2)
    out[f'{{num - 2:02d}}_ex{{num}}'] = base64.b64encode(raw).decode('ascii')
    tap_wait(1232, 74, 2.0)
print(json.dumps(out))
"""
        save_remote_frames(_run_remote_python(args.host, code))
        return

    if args.step == 'prep':
        coords = _parse_stage_coords(args.coords)
        sx, sy = coords[args.stage]
        ex_path = out_dir / f'{args.stage - 2:02d}_ex{args.stage}.png'
        if ex_path.is_file():
            btns = detect_detail_buttons(_decode_bgr(ex_path))
            a_state = _classify_button_bg(_decode_bgr(ex_path), DEFAULT_CROPS['entry_alpha'])
            alt_xy = btns['beta'] if a_state == 'on' else btns['alpha']
        else:
            btns = {'alpha': (1105, 430), 'beta': (1106, 498), 'prep': (1108, 621), 'close': (1232, 74)}
            alt_xy = btns['beta']
        code = remote_prelude + f"""
out = {{}}
tap_wait({sx}, {sy}, 2.2)
_, raw_alt = tap_wait({alt_xy[0]}, {alt_xy[1]}, 1.8)
out['10b_entry_alt'] = base64.b64encode(raw_alt).decode('ascii')
_, raw_prep = tap_wait({btns['prep'][0]}, {btns['prep'][1]}, 2.5)
out['11_sortie_prep'] = base64.b64encode(raw_prep).decode('ascii')
tap_wait(52, 42, 2.0)
tap_wait({btns['close'][0]}, {btns['close'][1]}, 2.0)
_, raw_home = tap_wait(48, 42, 2.5)
out['99_back_home'] = base64.b64encode(raw_home).decode('ascii')
print(json.dumps(out))
"""
        save_remote_frames(_run_remote_python(args.host, code))
        return

    if args.step == 'return-home':
        code = remote_prelude + """
tap_wait(52, 42, 1.5)
tap_wait(1232, 74, 1.5)
_, raw = tap_wait(48, 42, 2.2)
print(json.dumps({'99_back_home': base64.b64encode(raw).decode('ascii')}))
"""
        save_remote_frames(_run_remote_python(args.host, code))


def cmd_build(args: argparse.Namespace) -> None:
    meta = json.loads(Path(args.meta).read_text(encoding='utf-8'))
    cfg = build_event_assets(Path(args.capture_dir), meta, ROOT)
    print(f'已生成活动《{cfg.name}》模板与 config.json，并完成实机截图全量自检。')


def cmd_sync(_args: argparse.Namespace) -> None:
    cfg = sync_project(ROOT)
    print(f'已同步活动《{cfg.name}》配置、帮助文本与 README，并生成 args.json/schema.json/template.json。')


def cmd_verify(args: argparse.Namespace) -> None:
    if args.capture_dir:
        rows = verify_captures(Path(args.capture_dir), ROOT)
        for row in rows:
            print(f"{row['file']:24s} -> overview={row['overview']!r:8s} stage={row['stage']!r:4s} entries={row['entries']!r}")
    suite = unittest.defaultTestLoader.loadTestsFromNames([
        'tests.test_config_schema',
        'tests.test_event_sortie',
        'tests.test_sortie',
        'tests.test_webui_protocol',
    ])
    result = unittest.TextTestRunner(verbosity=2).run(suite)
    if not result.wasSuccessful():
        sys.exit(1)


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description='WarshipPilot 活动出征更新流水线工具')
    sub = parser.add_subparsers(dest='command', required=True)

    p_cap = sub.add_parser('capture', help='从远端主机安全采集活动 1280x720 实机画面')
    p_cap.add_argument('--step', required=True, choices=['home', 'overview', 'stages', 'prep', 'return-home'])
    p_cap.add_argument('--out-dir', default='screenshots/event-capture')
    p_cap.add_argument('--host', default=DEFAULT_HOST)
    p_cap.add_argument('--serial', default=DEFAULT_SERIAL)
    p_cap.add_argument('--banner', default='1188,348')
    p_cap.add_argument('--mode-btn', default='90,680')
    p_cap.add_argument('--coords', default='')
    p_cap.add_argument('--stage', type=int, default=12)
    p_cap.set_defaults(func=cmd_capture)

    p_build = sub.add_parser('build', help='裁剪模板、生成 config.json 并校验实机截图识别')
    p_build.add_argument('--capture-dir', required=True)
    p_build.add_argument('--meta', required=True)
    p_build.set_defaults(func=cmd_build)

    p_sync = sub.add_parser('sync', help='将 assets/game/event/config.json 同步至配置 YAML 与 README')
    p_sync.set_defaults(func=cmd_sync)

    p_verify = sub.add_parser('verify', help='校验实机截图并运行核心离线测试')
    p_verify.add_argument('--capture-dir', default='')
    p_verify.set_defaults(func=cmd_verify)

    args = parser.parse_args(argv)
    args.func(args)


if __name__ == '__main__':
    main()
