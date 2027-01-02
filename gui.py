"""Source WebUI entry point; all user state stays outside tracked files."""
import argparse
import json
from pathlib import Path
import socket
import sys
import threading
import traceback
import webbrowser

from module.file_log import DailyLogs, redact, worker_logging

APP_DIR = Path(__file__).resolve().parent


def main():
    parser = argparse.ArgumentParser(description="舰R助手")
    parser.add_argument('--root', type=Path, default=APP_DIR)
    parser.add_argument('--host')
    parser.add_argument('--port', type=int)
    parser.add_argument('--no-browser', action='store_true')
    parser.add_argument('--webui-worker', action='store_true', help=argparse.SUPPRESS)
    args = parser.parse_args()
    root = args.root.resolve()
    files = DailyLogs(root)
    try:
        if not args.webui_worker:
            from deploy.webui_supervisor import supervise
            return supervise(root, sys.argv[1:], entry=APP_DIR / 'gui.py')
        with worker_logging(files):
            files.write('webui', '[WebUI] 正在初始化网页服务')
            return run_worker(root, args)
    except Exception as exc:
        detail = redact(traceback.format_exc())
        if args.webui_worker:
            files.write('webui', detail, 'error')
        # WarshipLauncher reads this exact marker from the current day's GUI log.
        files.write('gui', f'[GUI] AzurPilot Web服务启动失败：{exc}', 'error')
        try:
            (root / 'log' / 'startup-error.txt').write_text(detail, encoding='utf-8')
        except OSError:
            pass  # Preserve the original startup exception even if the file is locked.
        raise


def run_worker(root, args):
    # The supervisor must not import native runtime libraries: on Windows they
    # need to be released when this worker exits for dependency installation.
    import uvicorn
    from alas import Runtime
    from deploy.lock import instance_lock
    from module.config.config import Config
    from module.config.migration import migrate
    from module.api.app import create_app
    from module.api.server import WebServer, bind_listen_sockets
    from module.api.update_service import Updater
    from module.config.task_settings import normalize_tasks
    with instance_lock(root):
        migrated = migrate(root)
        normalize_tasks(root)
        config = Config(root)
        deployment = config.deploy()['WebUI']
        host, port = args.host or deployment['Host'], args.port or deployment['Port']
        key = deployment['AccessCode']
        url = f'http://127.0.0.1:{port}/#key={key}'
        with socket.socket() as probe:
            if probe.connect_ex(('127.0.0.1', port)) == 0:
                raise RuntimeError(f'端口 {port} 已被占用，请先退出旧后台')
        runtime = Runtime(root, APP_DIR)
        from module.runtime.firewall import check_lan_access
        threading.Thread(target=check_lan_access, args=(runtime.store, host, port),
                         name='firewall-check', daemon=True).start()
        from deploy.git import Git
        runtime.commit = Git(APP_DIR).run('rev-parse', 'HEAD')
        if migrated:
            runtime.store.webui_event(f'已复制旧数据 {migrated}；旧目录保留')
        server = None

        def shutdown():
            if server:
                server.should_exit = True

        def quiesce(value):
            with runtime.lock:
                runtime.automation.update_pending = value
                runtime.automation.save_due()
            runtime.wake.set()

        def stop_task(reason='正在应用更新，已暂停当前任务，更新完成后自动恢复调度'):
            with runtime.lock:
                if runtime.automation.busy:
                    runtime.automation.stop(reason)
            runtime.wake.set()

        argv = ['--no-browser']
        if args.host:
            argv += ['--host', args.host]
        if args.port:
            argv += ['--port', str(args.port)]
        runtime.updater = Updater(root, {'port': port, 'argv': argv},
            busy=lambda: runtime.automation.busy or runtime.benchmark['running'],
            shutdown=shutdown, event=runtime.store.webui_event, quiesce=quiesce,
            stop_task=stop_task, stop_event=runtime.stop_event,
            on_commit_updated=lambda sha: setattr(runtime, 'commit', sha))
        runtime.updater.start_auto_check(runtime.stop_event)
        app = create_app(runtime, key, shutdown)
        uvicorn_host = '::' if str(host).strip() in ('::', '[::]') else host
        uvicorn_config = uvicorn.Config(
            app, host=uvicorn_host, port=port,
            access_log=False, log_config=None, ws='wsproto', timeout_graceful_shutdown=10,
        )
        sockets = bind_listen_sockets(host, port, backlog=uvicorn_config.backlog)
        server = WebServer(uvicorn_config)
        (root / 'log' / 'console-url.txt').write_text(url, encoding='utf-8')
        listen_note = '（IPv4 + IPv6）' if sockets and len(sockets) == 2 else ''

        def open_when_ready():
            while not runtime.stop_event.wait(0.1):
                if server.started:
                    runtime.store.files.write('gui', f'[GUI] 舰 R 网页服务已启动，端口 {port}{listen_note}')
                    if not args.no_browser:
                        webbrowser.open(url)
                    return
                if server.should_exit:
                    return

        threading.Thread(target=open_when_ready, daemon=True).start()
        try:
            server.run(sockets=sockets)
        finally:
            runtime.close()
            if sockets:
                for listener in sockets:
                    listener.close()
        return runtime.updater.exit_code


if __name__ == '__main__':
    sys.exit(main())
