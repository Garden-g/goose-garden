"""轻量Python任务源：Hooks事件＋只读目录/未读状态＋有界生命周期日志校对；不订阅对话快照。"""
from __future__ import annotations

from contextlib import closing
from datetime import datetime
import json
import logging
import re
from pathlib import Path
import sqlite3
import time
import threading
from typing import Any

from goose_followup import FollowUpStore, RETENTION, working_seconds

LOG = logging.getLogger('goose.codex.source')
ROOT = Path(__file__).resolve().parents[1]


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
    """维护有界文件位置与状态；只在日志变动时读取增量，启动最多回看每线程1MB。"""
    def __init__(self, home: Path | None = None, store: Path | None = None, waiting_since: float | None = None, followups: FollowUpStore | None = None) -> None:
        """home为Codex目录、store为Hook库、waiting_since为提问启用时间秒；followups可选跟进策略；只初始化，坏配置抛ValueError/IO异常。"""
        self.home = home or Path.home()/'.codex'
        self.store = store or ROOT/'build/goose-hooks.sqlite'
        self.followups = followups
        self.lock=threading.RLock()
        self.catalog:list[dict[str,Any]]=[]
        self.executions:dict[str,str]={}
        # 固定启用边界，不使用目录updated_at：打开/重命名旧对话也会改那个时间。
        # 重启仍读取同一个边界，因此既不复活旧问题，也不丢掉启用后真正未答的问题。
        self.waiting_since = (float(waiting_since) if waiting_since is not None else
                              float(json.loads((ROOT/'build/goose-waiting-since.json').read_text())['since']))
        self.files: dict[str, dict] = {}
        self.transitions: dict[str, tuple[str, float]] = {}
        self.unread_signature = None
        self.unread_cache: set[str] | None = None
        self.ui_buffer = bytearray()

    def lifecycle(self, identity: str, path: Path) -> tuple[str | None, float, str]:
        """identity为线程ID，path为目录表给出的日志；返回最后生命周期/时间/turn，IO错误向上抛出。"""
        stat = path.stat()
        old = self.files.get(identity)
        continuing = bool(old and old['path'] == str(path) and old['inode'] == stat.st_ino and stat.st_size >= old['offset'])
        if continuing:
            start, partial, state = old['offset'], old['partial'], old['state']
            pending = {key:set(value) for key,value in old.get('pending', {}).items()}
            started=old.get('started',0.)
        else:
            start, partial, state = max(0, stat.st_size - 1024*1024), b'', (None, 0., '')
            pending = {}
            started=0.
        if start == stat.st_size and old:
            return state
        with path.open('rb') as stream:
            stream.seek(start)
            if start and not continuing:
                stream.readline()  # 启动尾读的首行可能被截断，不能当完整JSON。
            # 每轮最多1MB；很忙的日志分多轮追赶，不把整份对话塞入内存。
            raw = partial + stream.read(1024*1024)
            offset = stream.tell()
        lines = raw.split(b'\n')
        partial = lines.pop()
        if len(partial) > 1024*1024:
            partial = b''
        for line in lines:
            # 提问/回答只提取call ID与题目下标；问题和答案正文都不进入缓存。
            lifecycle_line = b'"event_msg"' in line and any(x in line for x in
                (b'"task_started"', b'"task_complete"', b'"turn_aborted"'))
            question_line = b'"response_item"' in line and (b'request_user_input' in line or
                b'"function_call_output"' in line or (b'"role"' in line and b'"user"' in line))
            if not lifecycle_line and not question_line:
                continue
            try:
                data = json.loads(line)
                event = data.get('payload', {})
                if data.get('type') == 'response_item':
                    if event.get('type') == 'function_call':
                        asked_at = datetime.fromisoformat(data['timestamp'].replace('Z', '+00:00')).timestamp()
                        if asked_at < self.waiting_since:
                            continue
                    self.question_event(event, pending)
                    continue
                if data.get('type') != 'event_msg' or event.get('type') not in {'task_started','task_complete','turn_aborted'}:
                    continue
                stamp = datetime.fromisoformat(data['timestamp'].replace('Z', '+00:00')).timestamp()
                kind = {'task_started':'running','task_complete':'complete','turn_aborted':'aborted'}[event['type']]
                if event['type'] == 'task_started':started=max(started,stamp)
                if event['type'] == 'turn_aborted':
                    pending.clear()
                if stamp >= state[1]:
                    state = kind, stamp, str(event.get('turn_id', ''))
            except (ValueError, KeyError, TypeError):
                continue
        self.files[identity] = {'path':str(path), 'inode':stat.st_ino, 'offset':offset,
                                'partial':partial, 'state':state, 'pending':pending, 'started':started}
        return state

    @staticmethod
    def question_event(event: dict, pending: dict[str, set[int]]) -> None:
        """event为日志response_item，pending为可变call→题号集合；就地合并提问/回答，无返回值，坏JSON忽略。"""
        kind = event.get('type')
        name = str(event.get('name', '')).rsplit('.', 1)[-1]
        if kind == 'function_call' and name in {'request_user_input','request_user_input_async'}:
            try:
                arguments = json.loads(event.get('arguments', '{}'))
                count = len(arguments.get('questions', []))
            except (ValueError, TypeError, AttributeError):
                return
            call = event.get('call_id')
            if isinstance(call, str) and 0 < count <= 16 and len(pending) < 16:
                # sync输出关闭同一个ID；async的accepted输出不代表用户已经回答。
                pending[call] = set(range(count)) if name.endswith('_async') else {-1}
        elif kind == 'function_call_output':
            call = event.get('call_id')
            if call in pending:
                if pending[call] == {-1}:
                    pending.pop(call, None)
                else:
                    # async工具被拒绝/失败时不保留一个实际上没出现的问题。
                    output = event.get('output', '')
                    try:
                        result = json.loads(output) if isinstance(output, str) else output
                        if isinstance(result, dict) and (result.get('accepted') is False or result.get('isError') is True):
                            pending.pop(call, None)
                    except (ValueError, TypeError):
                        pass
        elif kind == 'message' and event.get('role') == 'user':
            texts = [part.get('text','') for part in event.get('content',[]) if isinstance(part,dict)]
            marker = '<send_user_message_question_reply>'
            replies = [text for text in texts if marker in text]
            if not replies:
                # 用户直接发文字也可能是回答或新指令；旧问题不再强行占住等待状态。
                pending.clear()
            for text in replies:
                try:
                    answers = json.loads(text.split(marker,1)[1].split('</send_user_message_question_reply>',1)[0])
                    for answer in answers:
                        key = json.loads(answer.get('questionItemId','null'))
                        if isinstance(key,list) and len(key)==3 and key[0]=='request_user_input_async' and key[1] in pending:
                            pending[key[1]].discard(key[2])
                            if not pending[key[1]]:
                                pending.pop(key[1], None)
                except (ValueError, TypeError, AttributeError):
                    continue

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

    def read_projected_turns(self, identities: list[str]) -> dict[str, tuple[str, float, str]]:
        """从当前 Codex 历史库读每个聊天的最后一轮状态，只取生命周期元数据。"""
        path = self.home/'thread_history_1.sqlite'
        if not path.exists():
            return {}
        statuses = {'inProgress': 'running', 'completed': 'complete',
                    'interrupted': 'aborted', 'failed': 'aborted'}
        turns = {}
        with closing(sqlite3.connect(path.as_uri()+'?mode=ro', uri=True, timeout=.3)) as db:
            for identity in identities:
                row = db.execute(
                    'SELECT status, coalesce(completed_at, started_at), turn_id FROM thread_turns '
                    'WHERE thread_id=? ORDER BY rollout_ordinal DESC LIMIT 1', (identity,)
                ).fetchone()
                if row and row[0] in statuses and row[1] is not None:
                    turns[identity] = (statuses[row[0]], float(row[1]), row[2])
        return turns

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
            rows = db.execute("SELECT t.id,t.name,t.title,t.cwd,t.updated_at,t.rollout_path,p.name AS project "
                              "FROM threads t LEFT JOIN projects p ON p.id=t.project_id "
                              "WHERE t.archived=0 AND t.agent_path IS NULL AND t.originator='Codex Desktop'").fetchall()
        unread = self.read_unread()
        if unread is None:
            raise ValueError('Ambiguous desktop read identity')
        hooks, now, tasks = self.hooks(), time.time(), []
        projected = self.read_projected_turns([row['id'] for row in rows])
        catalog=[];executions={}
        for row in rows:
            identity = row['id']
            try:
                state, stamp, turn = self.lifecycle(identity, Path(row['rollout_path']))
            except FileNotFoundError:
                # 历史目录可能保留已经清理的日志；仍允许UI未读显示，不猜运行状态。
                self.files.pop(identity, None)
                state, stamp, turn = None, 0., ''
            stored = projected.get(identity)
            # SQLite 可能滞后几轮，旧记录不能覆盖 JSONL 的新进度。
            # 同一轮在同一秒内状态不同时，用 SQLite 的结束状态；它只记录到整秒。
            if stored and (state, turn) != (stored[0], stored[2]):
                stored_state, stored_stamp, stored_turn = stored
                ended_same_second = (turn and turn == stored_turn
                                     and stored_state in {'complete', 'aborted'}
                                     and stored_stamp == int(stamp))
                if stored_stamp > stamp or ended_same_second:
                    state, stamp, turn = stored
            complete = state == 'complete'
            completed_at = stamp
            activity = f'{stamp:.6f}:{turn}'
            hook = hooks.get(identity)
            if hook and hook[1] > stamp:
                # 结束旧turn后延迟到达的旧事件不能把新turn标回运行。
                same_turn = bool(turn and hook[2] == turn)
                terminal = state in {'complete', 'aborted'}
                orphaned = state is None and now - hook[1] > 120
                late = terminal and (stored is not None or same_turn)
                other_turn = state == 'running' and turn and hook[2] and not same_turn
                if not orphaned and not late and not other_turn:
                    state, stamp, turn = hook
            waiting = bool(self.files.get(identity, {}).get('pending'))
            if stored and state in {'complete', 'aborted'}:
                waiting = False
            # 只使用桌面当前的未读标记。历史库的阅读回执会保留已在桌面清除的轮次。
            visible = 'waiting' if waiting else 'running' if state == 'running' else 'review' if state == 'review' or identity in unread else None
            # 执行ID跨running→complete保持稳定；缺ID时用task_started时间，不用打开时间。
            execution=turn or ('started:'+str(self.files.get(identity,{}).get('started',0.)))
            executions[identity]=execution
            if self.followups is not None and self.followups.dismissed(identity,execution):continue
            if self.followups is not None:
                # 启动时发现的远期已读结果不是刚读。真正观察到的未读→已读仍按原规则计时。
                observed = identity in self.transitions and self.transitions[identity][0] == 'review'
                allow_new = stored is None or observed or working_seconds(completed_at, now) < RETENTION
                visible = self.followups.choose(identity, visible, complete, activity, completed_at, now,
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
        self.files = {k:v for k,v in self.files.items() if k in valid}
        self.transitions = {k:v for k,v in self.transitions.items() if k in valid}
        tasks.sort(key=lambda item:({'waiting':3,'running':2,'review':1,'overdue':0,'followup':-1}[item['state']], item['sort']), reverse=True)
        return {'schema':1, 'source':'python-hooks', 'status':'online', 'generated_at':now,
                'peck_sequence':self.followups.peck_sequence if self.followups else 0,
                'total':len(tasks), 'tasks':[{k:v for k,v in item.items() if k!='sort'} for item in tasks[:4]]}
