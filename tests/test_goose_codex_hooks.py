"""钩子、只读桌面目录与任务列表的集成测试。"""
import json
from datetime import datetime
from pathlib import Path
import sqlite3
import sys
import tempfile
from threading import Thread
import unittest
from unittest.mock import patch
import urllib.error
import urllib.request

sys.path.insert(0, str(Path(__file__).resolve().parents[1]/'scripts'))
from goose_codex_hooks import EVENT_PATH, deliver_event, event_metadata, write_event
from goose_codex_source import HookSource
from goose_followup import FollowUpStore
from goose_preview import StatusFeed, ThreadingHTTPServer, handler_for

ID = '11111111-1111-4111-8111-111111111111'
MOMENT = datetime.fromisoformat('2026-10-21T09:00:00+08:00').timestamp()


class SourceTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.home = Path(self.temp.name)
        self.store = self.home/'hooks.sqlite'
        self.catalog = self.home/'state_5.sqlite'
        with sqlite3.connect(self.catalog) as db:
            db.executescript('CREATE TABLE projects(id TEXT,name TEXT);CREATE TABLE threads('
                'id TEXT,name TEXT,title TEXT,cwd TEXT,updated_at INTEGER,project_id TEXT,'
                'archived INTEGER,agent_path TEXT,originator TEXT);')
        self.add_chat(ID)
        self.set_unread([])
        self.source = HookSource(self.home, self.store)

    def add_chat(self, identity, archived=0, agent=None, origin='Codex Desktop'):
        with sqlite3.connect(self.catalog) as db:
            db.execute('INSERT INTO threads VALUES(?,?,?,?,?,?,?,?,?)',
                       (identity, 'task', 'title', '/test', 1, None, archived, agent, origin))

    def set_unread(self, ids):
        (self.home/'.codex-global-state.json').write_text(json.dumps({
            'electron-thread-read-state-v1': {'unreadByIdentity': {'account': {'local:mac': ids}}}}))

    def event(self, name, second, turn='turn', **extra):
        raw = {'session_id': ID, 'hook_event_name': name, 'turn_id': turn, **extra}
        event = event_metadata(raw)
        self.assertIsNotNone(event)
        event['stamp'] = MOMENT + second
        return write_event(event, self.store)

    def states(self, second=10):
        with patch('goose_codex_source.time.time', return_value=MOMENT + second):
            return [t['state'] for t in self.source.snapshot()['tasks']]

    def enable_followups(self):
        self.source.followups = FollowUpStore(self.home/'followup.json', MOMENT)

    def test_stop_ends_current_turn_and_late_hooks_do_not_restart_it(self):
        self.event('UserPromptSubmit', 1)
        self.assertEqual(self.states(), ['running'])
        self.event('PermissionRequest', 2)
        self.assertEqual(self.states(), ['review'])
        self.set_unread([ID])
        self.event('Stop', 3)
        self.assertFalse(self.event('PostToolUse', 4))
        self.assertFalse(self.event('Stop', 5))
        self.assertEqual(self.states(), ['review'])
        self.set_unread([])
        self.assertEqual(self.states(), [])
        self.set_unread([ID])
        self.assertEqual(self.states(), ['review'])
        self.event('UserPromptSubmit', 6, turn='next')
        self.assertFalse(self.event('Stop', 7))
        self.assertEqual(self.states(), ['running'])

    def test_interrupt_clears_active_without_followup(self):
        self.enable_followups()
        self.event('UserPromptSubmit', 1)
        self.event('Interrupt', 2)
        self.assertFalse(self.event('Stop', 3))
        self.assertEqual(self.states(), [])

    def test_pending_question_waits_for_answer(self):
        self.event('UserPromptSubmit', 1)
        self.event('PreToolUse', 2, tool_name='request_user_input')
        self.assertFalse(self.event('PostToolUse', 3, tool_name='Bash'))
        self.assertEqual(self.states(), ['waiting'])
        self.event('PostToolUse', 4, tool_name='request_user_input')
        self.assertEqual(self.states(), ['running'])
        self.event('PostToolUse', 5, tool_name='mcp__functions__request_user_input_async')
        self.assertEqual(self.states(), ['waiting'])
        self.event('UserPromptSubmit', 6, turn='next')
        self.assertEqual(self.states(), ['running'])

    def test_stop_read_followup_and_timer_survive_restart(self):
        self.enable_followups()
        self.event('UserPromptSubmit', 1)
        self.event('Stop', 3)
        self.set_unread([ID])
        self.assertEqual(self.states(4), ['review'])
        self.set_unread([])
        self.assertEqual(self.states(5), ['followup'])
        self.source = HookSource(self.home, self.store, FollowUpStore(self.home/'followup.json'))
        self.assertEqual(self.states(1804), ['followup'])
        self.assertEqual(self.states(1805), ['overdue'])
        self.assertEqual(self.source.followups.peck_sequence, 1)
        self.assertEqual(self.states(3605), [])

    def test_no_transcript_or_history_required_and_no_stale_replay(self):
        self.enable_followups()
        # 故意放一个无法当作 SQLite 读取的旧历史库。
        (self.home/'thread_history_1.sqlite').write_text('not a database')
        self.event('Stop', 1)
        self.assertEqual(self.states(4000), [])
        self.assertEqual(self.source.followups.peck_sequence, 0)
        self.set_unread([ID])
        self.assertEqual(self.states(4001), ['review'])
        self.set_unread([])
        self.assertEqual(self.states(4002), ['followup'])

    def test_current_desktop_unread_and_primary_chats_only(self):
        for i in range(2, 7):
            self.add_chat(f'11111111-1111-4111-8111-{i:012d}')
        archived = '11111111-1111-4111-8111-000000000007'
        child = '11111111-1111-4111-8111-000000000008'
        self.add_chat(archived, archived=1)
        self.add_chat(child, agent='child')
        ids = [ID] + [f'11111111-1111-4111-8111-{i:012d}' for i in range(2, 9)]
        self.set_unread(ids)
        result = self.source.snapshot()
        self.assertEqual(result['total'], 6)
        self.assertEqual(len(result['tasks']), 4)
        self.assertEqual(self.source.control('list','4')['total'], 6)
        self.assertEqual(len(self.source.control('list','4')['items']), 2)
        current = {'unreadByIdentity': {'account': {'local:mac': []}}}
        with sqlite3.connect(self.home/'.codex-global-state.sqlite') as db:
            db.execute('CREATE TABLE settings(scope,key,value)')
            db.execute('INSERT INTO settings VALUES(?,?,?)',
                       ('global','electron-thread-read-state-v1',json.dumps(current)))
        self.assertEqual(self.states(), [])

    def test_dismissal_is_per_turn_and_only_for_followup(self):
        self.enable_followups()
        self.event('UserPromptSubmit', 1)
        with self.assertRaises(PermissionError):
            self.source.control('ignore', ID)
        self.event('Stop', 3)
        with patch('goose_codex_source.time.time', return_value=MOMENT+4):
            self.assertTrue(self.source.control('ignore', ID)['ok'])
        self.assertEqual(self.states(), [])
        self.event('UserPromptSubmit', 5, turn='next')
        self.assertEqual(self.states(), ['running'])

    def test_http_event_refreshes_without_polling_and_filters_payload(self):
        feed = StatusFeed(self.source)
        signals = []
        feed.on_change = lambda: signals.append(feed.snapshot()['tasks'][0]['state'])
        with ThreadingHTTPServer(('127.0.0.1', 0), handler_for(feed)) as server:
            worker = Thread(target=server.serve_forever, daemon=True)
            worker.start()
            try:
                url = f'http://127.0.0.1:{server.server_port}' + EVENT_PATH
                event = event_metadata({'session_id': ID, 'hook_event_name': 'UserPromptSubmit',
                                        'turn_id': 'turn', 'prompt': 'PRIVATE', 'transcript_path': '/PRIVATE'})
                self.assertNotIn('PRIVATE', json.dumps(event))
                with patch('goose_codex_hooks.EVENT_URL', url):
                    self.assertEqual(deliver_event(event, self.store), 'http')
                    self.set_unread([ID])
                    stop = event_metadata({'session_id': ID, 'hook_event_name': 'Stop', 'turn_id': 'turn'})
                    self.assertEqual(deliver_event(stop, self.store), 'http')
                self.assertEqual(signals, ['running', 'review'])
                request = urllib.request.Request(url, data=json.dumps(event).encode(),
                    headers={'Content-Type':'application/json','X-Goose-Hook':'1','Origin':'http://example.com'})
                with self.assertRaises(urllib.error.HTTPError) as denied:
                    urllib.request.urlopen(request,timeout=1)
                self.assertEqual(denied.exception.code,403)
            finally:
                server.shutdown()
                worker.join(timeout=2)
        self.assertNotIn(b'PRIVATE', self.store.read_bytes())

    def test_offline_delivery_replays_latest_state(self):
        with ThreadingHTTPServer(('127.0.0.1', 0), handler_for(StatusFeed(self.source))) as down:
            url = f'http://127.0.0.1:{down.server_port}' + EVENT_PATH
        event = event_metadata({'session_id': ID, 'hook_event_name': 'UserPromptSubmit', 'turn_id': 'turn'})
        with patch('goose_codex_hooks.EVENT_URL', url):
            self.assertEqual(deliver_event(event, self.store), 'stored')
        self.assertEqual(self.source.snapshot()['tasks'][0]['state'], 'running')


if __name__ == '__main__':
    unittest.main()
