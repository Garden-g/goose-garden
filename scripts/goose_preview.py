#!/usr/bin/env python3
"""本机预览HTTP服务：Python Hooks任务源及可选BLE发送共用一个进程；可选配置提醒时调用豆包TTS，任务状态源不调用模型。"""
from __future__ import annotations

import argparse
import asyncio
import sys
import copy
import gc
import json
import logging
import signal
import threading
import time
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

ROOT = Path(__file__).resolve().parents[1]
LOG = logging.getLogger('goose.preview')
# tests使用importlib加载入口，因此明确加入同目录，不依赖调用者cwd。
sys.path.insert(0, str(ROOT/'scripts'))
from goose_codex_source import HookSource
from goose_followup import FollowUpStore


class StatusFeed:
    """缓存观察器的白名单字段；来源退出或八秒无心跳时清空任务，不保留假在线状态。"""
    def __init__(self) -> None:
        """初始化线程锁和停止事件；无参数/返回值，不启动子进程，无预期异常。"""
        self.lock, self.stop = threading.Lock(), threading.Event()
        self.payload = self.offline()
        self.last_signature = ''
        self.source = HookSource()

    @staticmethod
    def offline() -> dict[str, Any]:
        """返回新的离线快照，无参数/外部副作用/预期异常。"""
        return {'schema': 1, 'status': 'offline', 'tasks': [], 'total': 0,
                'source': 'python-hooks', 'generated_at': time.time()}

    def receive(self, raw: str) -> None:
        """raw为一行观察器JSON；只缓存任务元数据，坏数据抛ValueError，不缓存正文和额外字段。"""
        data = json.loads(raw)
        if (data.get('schema') != 1 or data.get('status') not in {'online', 'offline'}
                or not isinstance(data.get('generated_at'), (int, float))
                or abs(time.time() - data['generated_at']) > 8
                or not isinstance(data.get('tasks'), list) or len(data['tasks']) > 4
                or not isinstance(data.get('total'), int) or data['total'] < len(data['tasks'])):
            raise ValueError('Invalid observer snapshot')
        tasks = []
        for item in data['tasks']:
            if (not isinstance(item, dict) or item.get('state') not in {'running', 'review', 'waiting', 'followup', 'overdue'}
                    or not all(isinstance(item.get(k), str) for k in ('id', 'title', 'project'))
                    or not isinstance(item.get('changed_at'), (int, float))):
                raise ValueError('Invalid task metadata')
            tasks.append({k: item[k] for k in ('id', 'title', 'project', 'state', 'changed_at')})
        peck_sequence=data.get('peck_sequence',0)
        if type(peck_sequence) is not int or not 0<=peck_sequence<=0xffffffff:raise ValueError('Invalid peck sequence')
        payload = {**self.offline(), 'peck_sequence':peck_sequence, 'status': data['status'], 'generated_at': data['generated_at'],
                   'tasks': tasks if data['status'] == 'online' else [],
                   'total': data['total'] if data['status'] == 'online' else 0}
        signature = json.dumps([payload['status'], [(x['id'], x['state']) for x in payload['tasks']]])
        if signature != self.last_signature:
            LOG.info('CODEX_STATE_CHANGE status=%s total=%d states=%s', payload['status'], payload['total'], [x['state'] for x in payload['tasks']])
            self.last_signature = signature
        with self.lock:
            self.payload = payload

    def snapshot(self) -> dict[str, Any]:
        """返回安全副本；心跳超过八秒直接离线，无参数/未捕获异常，不在请求里读取Codex。"""
        with self.lock:
            return copy.deepcopy(self.payload) if time.time() - self.payload['generated_at'] < 8 else self.offline()

    def poll(self) -> None:
        """每两秒读取Hook元数据与增量生命周期，失败明确离线；不创建Node或其他常驻子进程。"""
        while not self.stop.is_set():
            try:
                self.receive(json.dumps(self.source.snapshot()))
            except Exception as error:
                LOG.warning('PYTHON_SOURCE_OFFLINE type=%s', type(error).__name__)
                with self.lock:
                    self.payload = self.offline()
            # SQLite/Python临时游标含循环引用；每轮仅收集年轻代，及时释放原生缓存，避免RSS堆积。
            gc.collect(0)
            self.stop.wait(2)

    def codex_control(self,operation:str,value:str)->dict[str,Any]:
        """BLE控制回调；先持久化操作再立即刷新四槽，调用者等板端快照ACK后才回手机成功。"""
        with self.source.lock:
            result=self.source.control(operation,value)
            self.receive(json.dumps(self.source.snapshot()))
            return result

    def close(self) -> None:
        """停止自有轮询；无参数/返回值，无子进程或Codex进程需要结束，无预期异常。"""
        self.stop.set()


def handler_for(feed: StatusFeed):
    """feed为缓存源，返回仅服务design目录与只读状态API的处理类，无网络副作用。"""
    class Handler(SimpleHTTPRequestHandler):
        def __init__(self, *args: Any, **kwargs: Any) -> None:
            """标准HTTP处理器参数原样传递；根目录固定design，连接错误由HTTPServer处理。"""
            super().__init__(*args, directory=str(ROOT / 'design'), **kwargs)

        def do_GET(self) -> None:
            """仅允许本机Host；GET状态不含对话正文/路径/凭证，无返回值，断开由框架处理。"""
            if self.headers.get('Host') not in {'127.0.0.1:8765', 'localhost:8765'}:
                self.send_error(403)
                return
            if urlsplit(self.path).path != '/api/codex/status':
                return super().do_GET()
            origin = self.headers.get('Origin')
            if (origin and origin not in {'http://127.0.0.1:8765', 'http://localhost:8765'}) or self.headers.get('Sec-Fetch-Site') == 'cross-site':
                self.send_error(403)
                return
            data = json.dumps(feed.snapshot(), ensure_ascii=False).encode()
            self.send_response(200)
            self.send_header('Content-Type', 'application/json; charset=utf-8')
            self.send_header('Cache-Control', 'no-store')
            self.send_header('Content-Length', str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def end_headers(self) -> None:
            """所有预览资源禁止缓存，刷新即可加载新JS；无参数/返回值，网络异常交给框架。"""
            self.send_header('Cache-Control', 'no-store')
            super().end_headers()

        def log_message(self, fmt: str, *args: Any) -> None:
            """标准访问日志写DEBUG；fmt与args为框架格式，不输出任务内容或请求认证信息。"""
            LOG.debug('HTTP %s', fmt % args)
    return Handler


def main() -> None:
    """启动本机预览及观察器；无参数/返回值，端口占用抛OSError，Ctrl-C关闭自有子进程。"""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--device', help='显式启用BLE：使用已经核实的macOS设备UUID')
    parser.add_argument('--project-chars',type=int,choices=(16,48),default=16,help='板端项目名兼容上限；新版排版刷入后用48')
    parser.add_argument("--reminders", action="store_true", help="启用本进程USB提醒语音生成/同步，不录音")
    args = parser.parse_args()
    (ROOT / 'logs').mkdir(exist_ok=True)
    logging.basicConfig(filename=ROOT / 'logs/goose-preview-server.log', level=logging.INFO,
                        format='%(asctime)s %(levelname)s %(message)s')
    feed = StatusFeed()
    server = ThreadingHTTPServer(('127.0.0.1', 8765), handler_for(feed))
    # 只在实际服务中启用持久化跟进策略，离线HTTP测试不会写生产状态。
    feed.source.followups = FollowUpStore(ROOT/'build/goose-followup.json')
    worker = threading.Thread(target=feed.poll, daemon=True)
    worker.start()
    # CoreBluetooth事件循环保留在主线程，HTTP后台线程只负责本地预览请求。
    # 不另建BLE进程，沿用已验证的事务ACK与重连实现。
    http_worker = None
    if args.device:
        http_worker = threading.Thread(target=server.serve_forever, daemon=True)
        http_worker.start()
    signal.signal(signal.SIGTERM, lambda signum, frame: (_ for _ in ()).throw(KeyboardInterrupt()))
    reminder_stop=threading.Event();reminder_worker=None
    if args.reminders:
        from goose_reminders import watch
        reminder_worker=threading.Thread(target=watch,args=(reminder_stop,),daemon=True,name="goose-reminders")
        reminder_worker.start()
    LOG.info('PREVIEW_SERVER_STARTED bind=127.0.0.1:8765 source=python-hooks')
    try:
        if args.device:
            from goose_codex_sync import run
            asyncio.run(run(argparse.Namespace(scan=False, once=False, watch=True, device=args.device, project_chars=args.project_chars, codex_control=feed.codex_control)))
        else:
            server.serve_forever()
    except (KeyboardInterrupt, asyncio.CancelledError):
        LOG.info('PREVIEW_SERVER_STOP_REQUESTED')
    finally:
        reminder_stop.set()
        if reminder_worker is not None:reminder_worker.join(timeout=5)
        feed.close()
        if http_worker is not None:
            server.shutdown()
            http_worker.join(timeout=3)
        server.server_close()
        worker.join(timeout=4)


if __name__ == '__main__':
    main()
