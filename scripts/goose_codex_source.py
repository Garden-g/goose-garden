"""根据钩子状态、桌面未读标记和项目目录生成板端任务列表。"""
from __future__ import annotations

from contextlib import closing
import json
import logging
import re
from pathlib import Path
import sqlite3
import time
import threading
from typing import Any

from goose_codex_hooks import STORE
from goose_followup import FollowUpStore, RETENTION, working_seconds

LOG = logging.getLogger('goose.codex.source')


def unread_ids(data: dict) -> set[str] | None:
    """data为Codex UI状态；返回唯一账号/本机未读ID，身份不明确返回None，不猜账号，不抛预期异常。"""
    identities = data.get('electron-thread-read-state-v1', {}).get('unreadByIdentity')
    if not isinstance(identities, dict) or len(identities) != 1:
        return None
    groups = next(iter(identities.values()))
    if not isinstance(groups, dict):
        return None
    local = [v for k, v in groups.items() if k.startswith('local:')]
    if len(local) != 1 or not isinstance(local[0], list) or not all(isinstance(x, str) for x in local[0]):
        return None
    return set(local[0])


class HookSource:
    def __init__(self, home: Path | None = None, store: Path | None = None,
                 followups: FollowUpStore | None = None) -> None:
        self.home = home or Path.home()/'.codex'
        self.store = store or STORE
        self.followups = followups
        self.lock = threading.RLock()
        self.catalog: list[dict[str, Any]] = []
        self.executions: dict[str, str] = {}
        self.transitions: dict[str, tuple[str, float]] = {}
        self.unread_signature = None
        self.unread_cache: set[str] | None = None
        self.ui_buffer = bytearray()

    def read_unread(self) -> set[str] | None:
        """只解析UI文件中的未读节点；返回缓存集合或None，文件变化才读取，IO/坏JSON异常上抛。"""
        database = self.home/'.codex-global-state.sqlite'
        if database.exists():
            with closing(sqlite3.connect(database.as_uri()+'?mode=ro', uri=True, timeout=.3)) as db:
                row = db.execute("SELECT value FROM settings WHERE scope='global' AND key='electron-thread-read-state-v1'").fetchone()
            if row is not None:
                return unread_ids({'electron-thread-read-state-v1': json.loads(row[0])})
        path = self.home/'.codex-global-state.json'
        stat = path.stat()
        signature = stat.st_mtime_ns, stat.st_size
        if signature == self.unread_signature:
            return self.unread_cache
        if stat.st_size > 16*1024*1024:
            raise ValueError('Oversized UI state')
        # 复用同一块缓冲区；UI每次保存都变化，不能反复分配数MB字符串。
        if len(self.ui_buffer) < stat.st_size:
            self.ui_buffer = bytearray(stat.st_size + 65536)
        with path.open('rb') as stream:
            count = stream.readinto(self.ui_buffer)
        after = path.stat()
        if count != stat.st_size or (after.st_mtime_ns, after.st_size) != signature:
            raise OSError('UI state changed while reading')
        raw = memoryview(self.ui_buffer)[:count]
        # UI文件包含很多无关历史；只解码唯一未读节点，避免反复建立整个大对象树。
        # 实际属性前有{或逗号；字符串内容的引号会转义，不会冒充此属性。
        matches = list(re.finditer(rb'(?:\{|,)\s*"electron-thread-read-state-v1"\s*:', raw))
        if len(matches) != 1:
            raise ValueError('Missing or ambiguous unread node')
        start = matches[0].end()
        # 原文件按bytes扫描；只把目标后最多512KB转Unicode，避免大文件UTF8缓存膨胀。
        node, _ = json.JSONDecoder().raw_decode(bytes(raw[start:start+512*1024]).decode('utf-8').lstrip())
        self.unread_cache = unread_ids({'electron-thread-read-state-v1':node})
        self.unread_signature = signature
        return self.unread_cache

    def hooks(self) -> dict[str, tuple[str, float, str]]:
        """返回Hook元数据映射；不存在时为空，锁定/损坏抛sqlite异常，由主循环离线处理。"""
        if not self.store.exists():
            return {}
        with closing(sqlite3.connect(self.store.as_uri()+'?mode=ro', uri=True, timeout=.15)) as db:
            return {row[0]:(row[1], row[2], row[3]) for row in db.execute('SELECT id,state,stamp,turn FROM events')}

    def snapshot(self) -> dict[str, Any]:
        """持锁读取源状态；返回四槽快照并更新完整手机目录，来源异常向上传递。"""
        with self.lock:return self._snapshot()

    def control(self,operation:str,value:str)->dict[str,Any]:
        """手机白名单操作list/ignore；value为页偏移或UUID，只改大鹅私有库，失败抛异常。"""
        with self.lock:
            self._snapshot()
            if operation=='list':
                offset=int(value)
                if offset<0 or offset>4096:raise ValueError('Invalid catalog offset')
                # 每页四项、UTF8有界；完整目录不受屏幕四个槽位限制。
                page=[]
                for item in self.catalog[offset:offset+4]:
                    row={k:item[k] for k in ('id','title','project','state','ignored')}
                    row['title']=row['title'][:24]
                    while len(row['project'].encode())>48:row['project']=row['project'][:-1]
                    page.append(row)
                return {'ok':True,'total':len(self.catalog),'offset':offset,'items':page}
            if operation!='ignore' or self.followups is None:raise ValueError('Unsupported Codex action')
            if value not in self.executions:raise ValueError('Codex item no longer available')
            if self.followups.dismissed(value,self.executions[value]):return {'ok':True,'action':'ignore'}
            match=next((item for item in self.catalog if item['id']==value),None)
            if match is None:raise ValueError('Codex item no longer available')
            if match['state'] not in {'followup','overdue'}:
                LOG.info('CODEX_DISMISS_BLOCKED state=%s',match['state'])
                raise PermissionError('Codex state cannot be dismissed')
            self.followups.dismiss(value,self.executions[value])
            self._snapshot()
            return {'ok':True,'action':'ignore'}

    def _snapshot(self) -> dict[str, Any]:
        """只读生成四槽位快照；来源不可读时抛异常，调用方明确显示离线，不拿旧数据续心跳。"""
        databases = list(self.home.glob('state_*.sqlite'))
        if not databases:
            raise FileNotFoundError('Codex catalog unavailable')
        database = max(databases, key=lambda p:p.stat().st_mtime)
        with closing(sqlite3.connect(database.as_uri()+'?mode=ro', uri=True, timeout=.3)) as db:
            db.row_factory = sqlite3.Row
            rows = db.execute("SELECT t.id,t.name,t.title,t.cwd,t.updated_at,p.name AS project "
                              "FROM threads t LEFT JOIN projects p ON p.id=t.project_id "
                              "WHERE t.archived=0 AND t.agent_path IS NULL AND t.originator='Codex Desktop'").fetchall()
        unread = self.read_unread()
        if unread is None:
            raise ValueError('Ambiguous desktop read identity')
        hooks, now, tasks = self.hooks(), time.time(), []
        catalog=[];executions={}
        for row in rows:
            identity = row['id']
            state, stamp, execution = hooks.get(identity, (None, 0., ''))
            visible = state if state in {'waiting', 'running', 'review'} else (
                'review' if identity in unread else None)
            complete = state == 'complete'
            activity = f'{stamp:.6f}:{execution}'
            executions[identity]=execution
            if self.followups is not None and self.followups.dismissed(identity,execution):continue
            if self.followups is not None:
                # 旧已读结果不补发。实际看到未读变为已读时，从这次查看开始计时。
                observed = identity in self.transitions and self.transitions[identity][0] == 'review'
                allow_new = observed or working_seconds(stamp, now) < RETENTION
                visible = self.followups.choose(identity, visible, complete, activity, stamp, now,
                                                allow_new=allow_new, observed_read=observed)
            if visible is None:
                if identity in self.transitions:
                    self.transitions[identity] = ('read', now)
                continue
            previous = self.transitions.get(identity)
            if previous is None or previous[0] != visible:
                self.transitions[identity] = (visible, now-6 if previous is None else now)
            tasks.append({'id':identity, 'title':str(row['name'] or row['title'] or '未命名任务').split('\n')[0][:120],
                          'project':str(row['project'] or Path(row['cwd']).name or '未归属项目')[:120],
                          'state':visible, 'changed_at':self.transitions[identity][1], 'sort':stamp or row['updated_at']})
        catalog[:0]=[{**{k:v for k,v in item.items() if k!='sort'},'ignored':False} for item in tasks]
        self.catalog=catalog;self.executions=executions
        valid = {row['id'] for row in rows}
        if self.followups is not None:
            self.followups.finish(valid)
        self.transitions = {k:v for k,v in self.transitions.items() if k in valid}
        tasks.sort(key=lambda item:({'waiting':3,'running':2,'review':1,'overdue':0,'followup':-1}[item['state']], item['sort']), reverse=True)
        return {'schema':1, 'source':'python-hooks', 'status':'online', 'generated_at':now,
                'peck_sequence':self.followups.peck_sequence if self.followups else 0,
                'total':len(tasks), 'tasks':[{k:v for k,v in item.items() if k!='sort'} for item in tasks[:4]]}
