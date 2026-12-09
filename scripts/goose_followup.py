"""待跟进状态：30分钟提醒一次，再保留30个有效分钟，北京时间12–14点不计时；仅Mac处理，不加板端任务。"""
from __future__ import annotations

import json
import logging
import math
from pathlib import Path
import time
from typing import Any

LOG = logging.getLogger('goose.followup')
LIMIT = 30 * 60
RETENTION = 60 * 60
DAY = 86400
LUNCH_START, LUNCH_END = 12 * 3600, 14 * 3600


def working_seconds(start: float, end: float) -> float:
    """start/end为UTC epoch秒；返回区间内排除每日中国午休的秒数，倒退返回0，无IO/预期异常。"""
    def accumulated(stamp: float) -> float:
        """stamp为epoch秒；返回固定UTC+8时间轴上的累计非午休秒，不依赖Mac系统时区。"""
        local = stamp + 8 * 3600
        days = math.floor(local / DAY)
        seconds = local - days * DAY
        return days * (DAY - 7200) + seconds - min(7200, max(0, seconds - LUNCH_START))
    return max(0., accumulated(end) - accumulated(start))


def in_lunch(now: float) -> bool:
    """now为UTC epoch秒；返回北京时间是否位于[12:00,14:00)，无IO/预期异常。"""
    local_seconds = (now + 8 * 3600) % DAY
    return LUNCH_START <= local_seconds < LUNCH_END


class FollowUpStore:
    """持久化少量任务状态；过期不删除记录，防止重新打开或重启时同一结果复活。"""
    def __init__(self, path: Path, now: float | None = None) -> None:
        """path为本项目私有状态文件，now供测试；创建/读元数据，IO/坏JSON抛异常，不读取Codex正文。"""
        self.path = path
        self.dirty = False
        self.peck_sequence = 0
        if path.exists():
            value = json.loads(path.read_text())
            if value.get('schema') != 1 or not isinstance(value.get('entries'), dict):
                raise ValueError('Invalid followup store')
            self.peck_sequence = int(value.get('peck_sequence', 0))
            if not 0 <= self.peck_sequence <= 0xffffffff:raise ValueError('Invalid peck sequence')
            self.since = float(value['since'])
            self.entries: dict[str, dict[str, Any]] = value['entries']
            if not math.isfinite(self.since):
                raise ValueError('Invalid followup epoch')
            for entry in self.entries.values():
                if (not isinstance(entry, dict) or not isinstance(entry.get('activity'), str)
                        or entry.get('mode') not in {'active','followup','overdue','expired','dismissed'}
                        or (entry.get('started') is not None and
                            (not isinstance(entry['started'], (int,float)) or not math.isfinite(entry['started'])))):
                    raise ValueError('Invalid followup entry')
        else:
            self.since = time.time() if now is None else now
            self.entries = {}
            self.dirty = True
            self.flush()
            LOG.info('FOLLOWUP_ENABLED limit_seconds=%d lunch=12:00-14:00 timezone=UTC+8', LIMIT)

    def remember(self, identity: str, entry: dict[str, Any]) -> None:
        """identity为线程ID、entry为元数据；仅真实变化时标脏，无返回值/预期异常。"""
        if self.entries.get(identity) != entry:
            self.entries[identity] = entry
            self.dirty = True

    def dismissed(self,identity:str,execution:str)->bool:
        """检查本轮是否已撤下；只用ID/执行轮次，新执行清除标记，打开同轮次不会恢复。"""
        old=self.entries.get(identity)
        if not old or old['mode']!='dismissed':return False
        if execution and old.get('dismissed_turn') and old['dismissed_turn']!=execution:
            self.remember(identity,{'activity':'new-execution','mode':'active','started':None})
            LOG.info('CODEX_DISMISS_RELEASE new_execution=1')
            return False
        return True

    def dismiss(self,identity:str,execution:str)->None:
        """撤下当前轮次；复用原有跟进状态，仅存ID/轮次/终止标记，不另建历史列表或修改Codex。"""
        self.remember(identity,{'activity':'dismissed','mode':'dismissed','started':None,'dismissed_turn':execution})
        self.flush();LOG.info('CODEX_DISMISSED')

    def choose(self, identity: str, base: str | None, complete: bool,
               activity: str, completed_at: float, now: float, *, allow_new: bool = True,
               observed_read: bool = False) -> str | None:
        """合并基础状态与待跟进：活动/未读优先，已读计时；参数仅ID/状态/完成标识/时间，返回显示状态。"""
        old = self.entries.get(identity)
        if old and old['mode']=='dismissed':return None
        if base is not None:
            # 新消息/执行/结果会离开跟进计时；只是打开同一条已读对话，base仍是None，不走这里。
            self.remember(identity, {'activity':activity, 'mode':'active', 'started':None})
            return base
        if not complete:
            # 被中断不是一个新结果；不把取消后的任务伪造成待跟进。
            return None
        if old is None and completed_at < self.since:
            return None  # 首次启用不能把所有历史已读结果都翻出来。
        if not allow_new and not (old and old['activity'] == activity and old.get('observed_read')):
            return None
        if old is None or old['activity'] != activity or old['mode'] == 'active':
            old = {'activity':activity, 'mode':'followup', 'started':now}
            if observed_read:
                old['observed_read'] = True
            self.remember(identity, old)
            LOG.info('FOLLOWUP_ENTER')
        elapsed = working_seconds(float(old['started']), now)
        # 兼容旧版已经隐藏的任务：只恢复仍处于第二个30分钟内的那一条结果。
        if elapsed >= RETENTION and (old['mode'] == 'expired' or not in_lunch(now)):
            # 恢复后已经超过整段保留时间的提醒直接到期，不能制造积压动画。
            self.remember(identity, {**old, 'mode':'expired'})
            return None
        if not in_lunch(now) and elapsed >= LIMIT and old['mode'] != 'overdue':
            self.peck_sequence = (self.peck_sequence + 1) & 0xffffffff
            old = {**old, 'mode':'overdue'}
            self.remember(identity, old)
            LOG.info('FOLLOWUP_OVERDUE peck_sequence=%d', self.peck_sequence)
        return 'overdue' if old['mode'] == 'overdue' else 'followup' 

    def finish(self, valid_ids: set[str]) -> None:
        """valid_ids为未归档主任务ID；清理已删除/归档记录，再按需一次落盘，IO错误向上传递。"""
        stale = set(self.entries) - valid_ids
        for identity in stale:
            self.entries.pop(identity)
        self.dirty |= bool(stale)
        self.flush()

    def flush(self) -> None:
        """仅脏状态写原子JSON；只含ID/活动标识/起点，不写标题/问题/答案，文件错误抛OSError。"""
        if not self.dirty:
            return
        self.path.parent.mkdir(parents=True, exist_ok=True)
        temporary = self.path.with_suffix('.tmp')
        temporary.write_text(json.dumps({'schema':1,'since':self.since,'peck_sequence':self.peck_sequence,'entries':self.entries}, separators=(',',':'))+'\n')
        temporary.chmod(0o600)
        temporary.replace(self.path)
        self.dirty = False
