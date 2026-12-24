"""Isolated WebUI for browser tests: real APIs, temporary data, no device I/O."""
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

import uvicorn

from module.api.app import create_app
from module.config.task_settings import TaskDraft, save_task
from module.logger import attr, hr
from module.runtime.runtime import Runtime
from module.runtime.task_log import task_failure


def idle(runtime):
    runtime.stop_event.wait()


if __name__ == '__main__':
    resources = Path(__file__).resolve().parents[1]
    with TemporaryDirectory(prefix='warship-mobile-') as folder, patch.object(Runtime, '_loop', idle):
        root = Path(folder)
        save_task(root, 'expedition', TaskDraft(enabled=True))
        save_task(root, 'reward', TaskDraft(enabled=True))
        runtime = Runtime(root, resources)
        runtime.store.event('手机端界面验证：使用独立配置，不连接模拟器。')
        runtime.store.event(attr('调度器', '开始任务「出征方案 C」'))
        runtime.store.event(hr('出征方案 C', 0))
        runtime.store.event(attr('关卡', '6-1'))
        runtime.store.event(attr('舰队', '第二舰队'))
        runtime.store.event('[出征方案 C] tap 123,456', 'debug')
        runtime.store.event(hr('第 1 战', 2))
        runtime.store.event(task_failure('sortie', '画面无变化', '本轮任务已停止，10 分钟后重试', 1), 'warning')
        app = create_app(runtime, 'mobile-e2e', lambda: None)
        uvicorn.run(app, host='127.0.0.1', port=22393, access_log=False)
