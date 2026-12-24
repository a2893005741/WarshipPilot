"""Player-facing task descriptions. Keep device and VM details in debug events."""
from module.config.schema import schema
from module.legacy.vm import SORTIE_PLANS


NAMES = {'expedition': '远征', 'sortie_a': '出征方案 A', 'sortie_b': '出征方案 B',
         'sortie': '出征方案 C', 'campaign': '战役', 'exercise': '演习',
         'reward': '任务奖励', 'decisive': '决战'}


def start_message(task, config):
    """Use the same option labels as the settings page, with the VM's effective values."""
    def label(group, key):
        options = schema()['args'][task][group][key]['option']
        return next((o['label'] for o in options if o['value'] == config.get(key)), '未指定')

    if task in SORTIE_PLANS:
        code = SORTIE_PLANS[task]['code']
        fleet = label('Fleet', '出征舰队' + code)
        chapter = config.get('章' + code)
        stage = config.get('图' + code)
        if isinstance(chapter, int) and isinstance(stage, int):
            area = chapter + 1 if chapter < 10 else label('Map', '章' + code)
            return f'开始执行，目标 {area}-{stage + 1}，第{fleet}舰队'
    if task == 'campaign':
        return f'开始检查{label("Campaign", "战役章节")}战役（{label("Campaign", "战役难度")}）'
    if task == 'exercise':
        return f'开始检查演习对手，使用{label("Exercise", "演习舰队")}'
    if task == 'decisive':
        return '开始决战，目标 ' + label('Decisive', '决战方案').partition('(')[0]
    if task == 'reward':
        return '检查可领取的任务奖励'
    return '开始执行'


def wait_message(message):
    if message.startswith('决战慢修等待'):
        return '等待舰船修理完成'
    if message.startswith('有船在慢修'):
        return '暂时没有可替换的舰船，等待修理完成'
    if '晚上11点58到12点3分' in message:
        return '等待跨天，零点过后继续'
    return ''


def failure_message(message):
    """Summarize known technical failures without echoing coordinates or a stack trace."""
    if '坐标越界' in message:
        return '操作位置超出画面，请检查游戏是否为 1280×720 横屏'
    if '重启游戏' in message and '不自动重启' in message:
        return '需要手动重启游戏，请重新进入港区'
    if '重复十次同一操作' in message or '画面无变化' in message:
        return '多次操作后画面没有变化，请检查游戏是否卡住'
    if '无法识别页面' in message or '长期没有进展' in message:
        return '无法确认当前画面，请检查游戏是否在前台或有弹窗遮挡'
    if '未命中已知结束条件' in message or '未回到母港' in message:
        return '未能确认任务完成，请检查游戏画面'
    if '提前返回' in message:
        return '演习提前结束，未确认两页对手均已检查'
    if 'ScreenSizeError' in message or '画布' in message:
        return '画面尺寸不匹配，请将模拟器设为 1280×720 横屏'
    if message.startswith(('GameStuckError: ', 'UnknownPageError: ', 'EmulatorNotRunningError: ')):
        message = message.partition(': ')[2]
    if not message or not ('\u4e00' <= message[0] <= '\u9fff') or message.startswith(('原函数', '原脚本', '原滑动', '未知原函数')):
        return '任务执行异常，请在「故障记录」中查看详情'
    return message.splitlines()[0][:160]
