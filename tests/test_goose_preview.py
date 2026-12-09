"""测试本机观察器协议与断线降级；不修改Codex或启动模型任务。"""
import importlib.util
import json
import time
import unittest
from pathlib import Path
from unittest.mock import patch

SPEC = importlib.util.spec_from_file_location('goose_preview', Path(__file__).parents[1] / 'scripts/goose_preview.py')
preview = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(preview)


class StatusTests(unittest.TestCase):
    """验证元数据白名单、坏帧及失去心跳时不残留任务。"""
    def frame(self, **changes):
        """changes覆盖测试协议字段；返回新字典，无外部副作用/预期异常。"""
        value = {'schema': 1, 'status': 'online', 'generated_at': time.time(), 'total': 1,
                 'tasks': [{'id': 'thread', 'title': 'task', 'project': 'hardware',
                            'state': 'running', 'changed_at': time.time()}]}
        return {**value, **changes}

    def test_metadata_only_and_independent_states(self):
        """四任务独立状态且额外正文/目录不会被HTTP缓存导出。"""
        feed = preview.StatusFeed()
        data = self.frame()
        data['tasks'] = [{**data['tasks'][0], 'id': str(i), 'state': 'review' if i % 2 else 'running',
                          'transcript': 'secret', 'cwd': '/private'} for i in range(4)]
        data['total'] = 6
        feed.receive(json.dumps(data))
        result = feed.snapshot()
        self.assertEqual([x['state'] for x in result['tasks']], ['running','review','running','review'])
        self.assertEqual(result['total'], 6)
        self.assertNotIn('secret', json.dumps(result))
        self.assertNotIn('/private', json.dumps(result))
        result['tasks'].clear()
        self.assertEqual(len(feed.snapshot()['tasks']), 4)

    def test_offline_and_expired_heartbeat_clear_tasks(self):
        """失去上游或八秒未收到新帧就清空；不能给旧状态续写当前时间。"""
        feed = preview.StatusFeed()
        frame = self.frame()
        feed.receive(json.dumps(frame))
        with patch.object(preview.time, 'time', return_value=frame['generated_at'] + 9):
            self.assertEqual(feed.snapshot()['status'], 'offline')
            self.assertEqual(feed.snapshot()['tasks'], [])
        feed.receive(json.dumps(self.frame(status='offline')))
        self.assertEqual(feed.snapshot()['tasks'], [])
        self.assertEqual(feed.snapshot()['total'], 0)

    def test_invalid_and_stale_input_rejected(self):
        """未知状态、旧快照、超过四槽位和错误任务结构均拒绝。"""
        feed = preview.StatusFeed()
        bad = [self.frame(status='guessing'), self.frame(generated_at=time.time()-20),
               self.frame(tasks=[{}]), self.frame(tasks=[{}]*5, total=5), self.frame(total=-1)]
        for frame in bad:
            with self.subTest(frame=frame), self.assertRaises(ValueError):
                feed.receive(json.dumps(frame))


if __name__ == '__main__':
    unittest.main()
