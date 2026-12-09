"""把 Codex 钩子状态通知本机服务。服务不可用时保存最新状态供重连。"""
from __future__ import annotations

from contextlib import closing
import json
import logging
import math
import os
from pathlib import Path
import sqlite3
import sys
import time
import urllib.error
import urllib.request
import uuid

ROOT = Path(__file__).resolve().parents[1]
STORE = ROOT / 'build/goose-hook-status.sqlite'
EVENT_PATH = '/api/codex/event'
EVENT_URL = 'http://127.0.0.1:8765' + EVENT_PATH
MAX_EVENT_BYTES = 1024
LOG = logging.getLogger('goose.hooks')

STATES = {
    'UserPromptSubmit': 'start', 'PostToolUse': 'running',
    'PermissionRequest': 'review', 'Stop': 'complete', 'Interrupt': 'aborted',
}
TERMINAL = {'complete', 'aborted'}


def event_metadata(data: dict) -> dict | None:
    """从钩子输入提取状态事件，丢弃正文、工具参数和文件路径。"""
    hook = data.get('hook_event_name')
    tool = str(data.get('tool_name', '')).rsplit('__', 1)[-1]
    kind = STATES.get(hook)
    if tool == 'request_user_input':
        if hook == 'PreToolUse':
            kind = 'waiting'
        elif hook == 'PostToolUse':
            kind = 'answered'
    elif tool == 'request_user_input_async' and hook == 'PostToolUse':
        kind = 'waiting'
    if kind is None:
        return None
    return {'id': str(uuid.UUID(data['session_id'])), 'kind': kind,
            'stamp': time.time(), 'turn': str(data.get('turn_id') or '')[:128]}


def write_event(event: dict, store: Path = STORE) -> bool:
    """原子保存每个会话最后的钩子状态，返回是否接受事件。"""
    if not isinstance(event, dict) or set(event) != {'id', 'kind', 'stamp', 'turn'}:
        raise ValueError('Invalid hook event')
    identity = str(uuid.UUID(event['id']))
    kind, stamp, turn = event['kind'], event['stamp'], event['turn']
    if (kind not in (*STATES.values(), 'waiting', 'answered')
            or type(stamp) not in (int, float) or not math.isfinite(stamp) or stamp <= 0
            or stamp > time.time() + 5 or not isinstance(turn, str) or len(turn) > 128):
        raise ValueError('Invalid hook state')
    store.parent.mkdir(exist_ok=True)
    if not store.exists():
        fd = os.open(store, os.O_WRONLY | os.O_CREAT, 0o600)
        os.close(fd)
    with closing(sqlite3.connect(store, timeout=.2)) as db, db:
        db.execute('CREATE TABLE IF NOT EXISTS events (id TEXT PRIMARY KEY, state TEXT, stamp REAL, turn TEXT)')
        db.execute('BEGIN IMMEDIATE')
        old = db.execute('SELECT state,stamp,turn FROM events WHERE id=?', (identity,)).fetchone()
        if old:
            old_state, old_stamp, old_turn = old
            if stamp <= old_stamp:
                return False
            same_turn = not turn or turn == old_turn or old_turn.startswith('started:')
            if kind != 'start' and not same_turn:
                # 新一轮由 UserPromptSubmit 开始。上一轮迟到的停止或工具回调不能覆盖它。
                return False
            if same_turn and old_state in TERMINAL:
                new_start = kind == 'start' and turn != old_turn
                interrupted = old_state == 'complete' and kind == 'aborted'
                if not (new_start or interrupted):
                    return False
            if kind == 'running' and old_state == 'waiting':
                return False
            if kind != 'start':
                turn = turn or old_turn
        if kind == 'answered' and (not old or old[0] != 'waiting'):
            return False
        state = 'running' if kind in {'start', 'answered'} else kind
        db.execute('INSERT OR REPLACE INTO events VALUES(?,?,?,?)',
                   (identity, state, stamp, turn or f'started:{stamp:.6f}'))
        return True


def deliver_event(event: dict, store: Path = STORE) -> str:
    """优先经回环 HTTP 通知服务。请求失败时将事件存到同一个状态库。"""
    request = urllib.request.Request(
        EVENT_URL, data=json.dumps(event).encode(),
        headers={'Content-Type': 'application/json', 'X-Goose-Hook': '1'},
    )
    try:
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        with opener.open(request, timeout=.45) as response:
            if response.status == 204:
                return 'http'
    except (OSError, urllib.error.URLError):
        pass
    write_event(event, store)
    return 'stored'


def main() -> None:
    """钩子失败时放行原任务，仅记录事件类型和投递状态。"""
    (ROOT / 'logs').mkdir(exist_ok=True)
    logging.basicConfig(filename=ROOT/'logs/goose-hooks.log', level=logging.INFO,
                        format='%(asctime)s %(levelname)s %(message)s')
    try:
        raw = sys.stdin.buffer.read(2 * 1024 * 1024 + 1)
        if len(raw) > 2 * 1024 * 1024:
            raise ValueError('Oversized hook payload')
        data = json.loads(raw)
        event = event_metadata(data)
        if event is not None:
            LOG.info('HOOK_RECORDED event=%s delivery=%s', data['hook_event_name'], deliver_event(event))
    except Exception as error:
        LOG.warning('HOOK_IGNORED type=%s', type(error).__name__)
    print('{}')


if __name__ == '__main__':
    main()
