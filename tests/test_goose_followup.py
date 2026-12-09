"""测试真实持久化跟进策略和午休边界；使用虚拟时钟，不等待半小时，不连接硬件。"""
from datetime import datetime
from pathlib import Path
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]/'scripts'))
from goose_followup import FollowUpStore, working_seconds


def at(value: str) -> float:
    """value为北京时间ISO日期时间；返回epoch秒，坏格式抛ValueError，无IO。"""
    return datetime.fromisoformat(value+'+08:00').timestamp()


class FollowUpTests(unittest.TestCase):
    """覆盖累计时间、边界、重启、历史不复活和新活动续期。"""
    def setUp(self):
        """创建隔离持久化文件；无参数/返回值，IO错误交测试框架报告。"""
        self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup)
        self.path=Path(self.temp.name)/'followup.json'
        self.since=at('2026-10-21T08:00:00')
        self.store=FollowUpStore(self.path, self.since)

    def choose(self, now, base=None, activity='turn1', completed=None):
        """now为北京时间、base为基础状态、activity为结果标识；返回显示状态并落临时文件，坏时间上抛。"""
        result=self.store.choose('task',base,True,activity,self.since+1 if completed is None else completed,at(now))
        self.store.finish({'task'})
        return result

    def test_expiry_and_reopening_does_not_extend(self):
        """普通时段恰好30分钟过期；重复观察或重启不能续期，过期后午休也不复活。"""
        self.assertEqual(self.choose('2026-10-21T10:00:00'),'followup')
        self.assertEqual(self.choose('2026-10-21T10:29:59'),'followup')
        self.store=FollowUpStore(self.path,at('2026-10-21T10:29:59'))
        self.assertEqual(self.choose('2026-10-21T10:30:00'),'overdue')
        self.assertEqual(self.store.peck_sequence,1)
        self.assertEqual(self.choose('2026-10-21T10:59:59'),'overdue')
        self.assertIsNone(self.choose('2026-10-21T11:00:00'))
        self.assertIsNone(self.choose('2026-10-21T13:00:00'))
        self.store=FollowUpStore(self.path)
        self.assertIsNone(self.choose('2026-10-22T09:00:00'))

    def test_lunch_carries_remaining_twenty_minutes(self):
        """11:50进入跟进，午休冻结，14:20精确过期。"""
        self.assertEqual(self.choose('2026-10-21T11:50:00'),'followup')
        self.store=FollowUpStore(self.path)  # 午休期间重启仍保留原计时起点。
        for clock in ['12:00:00','13:59:59','14:00:00','14:19:59']:
            self.assertEqual(self.choose('2026-10-21T'+clock),'followup')
        self.assertEqual(self.choose('2026-10-21T14:20:00'),'overdue')
        self.assertEqual(self.store.peck_sequence,1)
        self.assertEqual(self.choose('2026-10-21T14:49:59'),'overdue')
        self.assertIsNone(self.choose('2026-10-21T14:50:00'))

    def test_started_during_lunch_and_noon_threshold(self):
        """午休新进入者14:30过期；恰好12点到阈值仍在午休内保留，14点退出。"""
        self.assertEqual(self.choose('2026-10-21T13:00:00'),'followup')
        self.assertEqual(self.choose('2026-10-21T14:29:59'),'followup')
        self.assertEqual(self.choose('2026-10-21T14:30:00'),'overdue')
        self.store=FollowUpStore(Path(self.temp.name)/'noon.json',self.since)
        self.assertEqual(self.choose('2026-10-21T11:30:00'),'followup')
        self.assertEqual(self.choose('2026-10-21T12:00:00'),'followup')
        self.assertEqual(self.choose('2026-10-21T13:59:59'),'followup')
        self.assertEqual(self.choose('2026-10-21T14:00:00'),'overdue')

    def test_new_work_resets_and_active_states_do_not_expire(self):
        """运行/待答/未读不按跟进时间过期；真正新结果重新开始30分钟。"""
        self.choose('2026-10-21T09:00:00')
        self.assertEqual(self.choose('2026-10-21T09:30:00'),'overdue')
        for state in ['running','waiting','review']:
            self.assertEqual(self.choose('2026-10-22T09:00:00',state,'newturn'),state)
        self.assertEqual(self.choose('2026-10-22T09:01:00',activity='newresult'),'followup')
        self.assertEqual(self.choose('2026-10-22T09:30:59',activity='newresult'),'followup')
        self.assertEqual(self.choose('2026-10-22T09:31:00',activity='newresult'),'overdue')
        self.assertEqual(self.store.peck_sequence,2)

    def test_overdue_restart_lunch_and_old_expired_migration(self):
        """30分钟只发一个序号，第二段午休同样暂停；旧版本隐藏的结果在60分钟内恢复一次。"""
        self.choose('2026-10-21T11:00:00')
        self.assertEqual(self.choose('2026-10-21T11:30:00'),'overdue')
        self.store=FollowUpStore(self.path)
        for clock in ['11:59:59','12:00:00','13:59:59']:
            self.assertEqual(self.choose('2026-10-21T'+clock),'overdue')
            self.assertEqual(self.store.peck_sequence,1)
        self.assertIsNone(self.choose('2026-10-21T14:00:00'))
        self.assertEqual(self.store.peck_sequence,1)
        self.store.remember('task',{'activity':'turn1','mode':'expired','started':at('2026-10-21T15:00:00')})
        self.assertEqual(self.choose('2026-10-21T15:31:00'),'overdue')
        self.assertEqual(self.store.peck_sequence,2)
        self.store=FollowUpStore(self.path)
        self.assertEqual(self.choose('2026-10-21T15:59:59'),'overdue')
        self.assertEqual(self.store.peck_sequence,2)
        self.assertIsNone(self.choose('2026-10-21T16:00:00'))

    def test_no_historical_resurrection_and_no_clock_drift(self):
        """旧已读结果不恢复，已观察的活动在读后保留；跨日扣除每天午休，时钟倒退不负计时。"""
        self.assertIsNone(self.choose('2026-10-21T09:00:00',completed=self.since-1))
        self.choose('2026-10-21T09:01:00','review',completed=self.since-1)
        self.assertEqual(self.choose('2026-10-21T09:02:00',completed=self.since-1),'followup')
        self.assertEqual(working_seconds(at('2026-10-21T11:50:00'),at('2026-10-21T14:20:00')),1800)
        self.assertEqual(working_seconds(at('2026-10-21T00:00:00'),at('2026-10-23T00:00:00')),44*3600)
        self.assertEqual(working_seconds(100,99),0)


if __name__=='__main__':unittest.main()
