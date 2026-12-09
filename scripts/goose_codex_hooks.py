"""Codex Hook 入口：只写少量生命周期元数据，绝不连接蓝牙或改变模型行为。"""
from __future__ import annotations

import json
import logging
import os
from pathlib import Path
import sqlite3
import sys
import time
import uuid

ROOT = Path(__file__).resolve().parents[1]
STORE = ROOT / 'build/goose-hooks.sqlite'
LOG = logging.getLogger('goose.hooks')


def record_event(data: dict, store: Path = STORE, now: float | None = None) -> None:
    """data为Hook输入、store为私有数据库、now为测试时间；保存白名单字段，坏UUID/结构抛ValueError。"""
    identity = str(uuid.UUID(data['session_id']))
    event = data.get('hook_event_name')
    states = {'UserPromptSubmit': 'running', 'PostToolUse': 'running',
              'PermissionRequest': 'review', 'Interrupt': 'interrupted'}
    # Stop发生在最终完成之前；SessionEnd也不代表任务完成，不用二者伪造完成。
    if event not in states:
        return
    stamp = time.time() if now is None else now
    store.parent.mkdir(exist_ok=True)
    with sqlite3.connect(store, timeout=.15) as db:
        db.execute('CREATE TABLE IF NOT EXISTS events (id TEXT PRIMARY KEY, state TEXT, stamp REAL, turn TEXT)')
        db.execute('INSERT INTO events VALUES (?,?,?,?) ON CONFLICT(id) DO UPDATE SET '
                   'state=excluded.state,stamp=excluded.stamp,turn=excluded.turn WHERE excluded.stamp>=events.stamp',
                   (identity, states[event], stamp, str(data.get('turn_id', ''))[:128]))
    os.chmod(store, 0o600)
    LOG.info('HOOK_RECORDED event=%s', event)


def main() -> None:
    """读取stdin JSON并输出空对象；所有故障只记日志并放行，不阻塞/注入上下文，不抛出异常。"""
    (ROOT / 'logs').mkdir(exist_ok=True)
    logging.basicConfig(filename=ROOT/'logs/goose-hooks.log', level=logging.INFO,
                        format='%(asctime)s %(levelname)s %(message)s')
    try:
        # 官方输入可能含正文；只瞬时解析，数据库与日志永远不保存正文。
        raw = sys.stdin.buffer.read(2 * 1024 * 1024 + 1)
        if len(raw) > 2 * 1024 * 1024:
            raise ValueError('Hook input exceeds limit')
        record_event(json.loads(raw))
    except Exception as error:
        LOG.warning('HOOK_IGNORED type=%s', type(error).__name__)
    print('{}')


if __name__ == '__main__':
    main()
