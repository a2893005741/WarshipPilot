"""Player-facing task descriptions. Keep device and VM details in debug events."""
from module.config.schema import schema
from module.legacy.vm import SORTIE_PLANS
from module.logger import attr, error_context


NAMES = {'expedition': '远征', 'sortie_a': '出征方案 A', 'sortie_b': '出征方案 B',
         'sortie': '出征方案 C', 'campaign': '战役', 'exercise': '演习',
         'reward': '任务奖励', 'decisive': '决战', 'restart': '重启游戏'}


def task_details(task, config):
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
            return {'关卡': f'{area}-{stage + 1}', '舰队': f'第{fleet}舰队'}
    if task == 'campaign':
        return {'战役': label('Campaign', '战役章节'), '难度': label('Campaign', '战役难度')}
    if task == 'exercise':
        return {'舰队': label('Exercise', '演习舰队'), '阵型': label('Exercise', '演习阵型')}
    if task == 'decisive':
        return {'关卡': label('Decisive', '决战方案').partition('(')[0]}
    if task == 'reward':
        return {'检查': '可领取的任务奖励'}
    return {}


def task_end(task, due, disabled, scheduled):
    name = NAMES[task]
    if disabled:
        return attr('任务', f'「{name}」已结束，任务已关闭')
    if scheduled:
        return attr('调度器', f'结束任务「{name}」，下次检查 {due.astimezone():%m-%d %H:%M}')
    return attr('任务', f'「{name}」已结束')


def wait_message(message):
    if message.startswith('决战慢修等待'):
        return '等待舰船修理完成'
    if message.startswith('有船在慢修'):
        return '暂时没有可替换的舰船，等待修理完成'
    if '晚上11点58到12点3分' in message:
        return '等待跨天，零点过后继续'
    return ''


def failure_details(message):
    """Summarize known technical failures without echoing coordinates or a stack trace."""
    if '坐标越界' in message:
        return '操作位置超出画面', '检查游戏是否为 1280×720 横屏'
    if '重启游戏' in message and '不自动重启' in message:
        return '游戏需要重新启动', '手动重启游戏并重新进入港区'
    if '重复十次同一操作' in message or '画面无变化' in message:
        return '多次操作后画面没有变化', '检查游戏是否卡住或有弹窗遮挡'
    if '无法识别页面' in message or '长期没有进展' in message:
        return '无法确认当前画面', '检查游戏是否在前台或有弹窗遮挡'
    if '未命中已知结束条件' in message or '未回到母港' in message:
        return '未能确认任务完成', '检查游戏画面，确认是否已经回港'
    if '提前返回' in message:
        return '演习提前结束', '检查两页演习对手是否还有可挑战的目标'
    if '账号登录' in message:
        return '需要手动登录账号', '在模拟器内完成登录后重新启动调度'
    if '重启游戏超时' in message:
        return '重启后未能进入港区', '检查模拟器网络、游戏更新弹窗或登录状态'
    if '已退到后台或闪退' in message:
        return '重启后游戏再次退出', '检查模拟器内存和游戏客户端是否正常'
    if 'ScreenSizeError' in message or '画布' in message:
        return '画面尺寸不匹配', '将模拟器设为 1280×720 横屏'
    if '不在前台' in message:
        return '舰 R 不在前台', '切回游戏并确认已进入港区'
    if message.startswith(('GameStuckError: ', 'UnknownPageError: ', 'EmulatorNotRunningError: ')):
        message = message.partition(': ')[2]
    if not message or not ('\u4e00' <= message[0] <= '\u9fff') or message.startswith(('原函数', '原脚本', '原滑动', '未知原函数')):
        return '任务执行异常', '在「故障记录」中查看详情'
    reason, _, action = message.splitlines()[0][:160].partition('，请')
    return reason, action or '查看「故障记录」中的画面和日志'


def task_failure(task, message, impact, count=0):
    title = f'「{NAMES[task]}」执行失败' if task in NAMES else '任务执行失败'
    if count > 1:
        title += f'（连续 {count} 次）'
    reason, action = failure_details(message)
    return error_context(title, reason, impact, action)
