"""验证无Node任务源的生命周期、未读、Hook及增量读取；只写临时目录。"""
import json
from pathlib import Path
import sqlite3
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]/'scripts'))
from goose_codex_hooks import record_event
from goose_codex_source import HookSource

ID = '11111111-1111-4111-8111-111111111111'


class SourceTests(unittest.TestCase):
    """真实临时SQLite/日志驱动，不依赖用户任务或蓝牙。"""
    def setUp(self):
        """创建最小真实目录表与日志；无参数/返回值，文件异常由测试框架报告。"""
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.home = Path(self.temp.name)
        self.rollout = self.home/'rollout.jsonl'
        self.rollout.touch()
        with sqlite3.connect(self.home/'state_5.sqlite') as db:
            db.executescript('CREATE TABLE projects(id TEXT,name TEXT);CREATE TABLE threads('
                'id TEXT,name TEXT,title TEXT,cwd TEXT,updated_at INTEGER,rollout_path TEXT,project_id TEXT,'
                'archived INTEGER,agent_path TEXT,originator TEXT);')
            db.execute('INSERT INTO threads VALUES(?,?,?,?,?,?,?,0,NULL,?)',
                       (ID,'task','title','/test',1,str(self.rollout),None,'Codex Desktop'))
        self.set_unread([])
        self.store = self.home/'hooks.sqlite'
        self.source = HookSource(self.home,self.store,waiting_since=0)

    def set_unread(self, ids):
        """ids为本机未读列表；写临时UI文件，无返回值，IO错误上抛。"""
        (self.home/'.codex-global-state.json').write_text(json.dumps({
            'electron-thread-read-state-v1':{'unreadByIdentity':{'account':{'local:mac':ids}}}}))

    def event(self, kind, second):
        """kind为生命周期事件、second为秒；追加完整日志行，IO错误上抛。"""
        with self.rollout.open('a') as f:
            f.write(json.dumps({'timestamp':f'2026-10-21T03:00:{second:02d}Z','type':'event_msg',
                                'payload':{'type':kind,'turn_id':'turn'}})+'\n')

    def test_lifecycle_and_manual_unread(self):
        """启动显示运行，完成后仅真实未读显示待查看，已读清除，重新未读仍识别。"""
        self.event('task_started',1)
        self.assertEqual(self.source.snapshot()['tasks'][0]['state'],'running')
        self.set_unread([ID])
        self.event('task_complete',2)
        self.assertEqual(self.source.snapshot()['tasks'][0]['state'],'review')
        self.set_unread([])
        self.assertEqual(self.source.snapshot()['total'],0)
        self.set_unread([ID])
        self.assertEqual(self.source.snapshot()['tasks'][0]['state'],'review')

    def test_migrated_history_and_live_unread_replace_stale_hooks_and_json(self):
        """历史已移动到 SQLite 时，不能靠旧工具事件和旧未读文件推断运行中。"""
        from goose_followup import FollowUpStore
        import time

        now = int(time.time())
        self.rollout.unlink()
        self.set_unread([ID])
        record_event({'session_id':ID,'hook_event_name':'PostToolUse','turn_id':'old'},self.store,now)
        current_ui = {'unreadByIdentity': {'account': {'local:mac': []}}}
        with sqlite3.connect(self.home/'.codex-global-state.sqlite') as db:
            db.execute('CREATE TABLE settings(scope,key,value)')
            db.execute('INSERT INTO settings VALUES(?,?,?)', ('global','electron-thread-read-state-v1',json.dumps(current_ui)))
        history = self.home/'thread_history_1.sqlite'
        with sqlite3.connect(history) as db:
            db.execute('CREATE TABLE thread_turns(thread_id,rollout_ordinal,status,completed_at,started_at,turn_id)')
            db.execute('INSERT INTO thread_turns VALUES(?,?,?,?,?,?)', (ID,1,'completed',now-86400,now-86500,'old'))
        with sqlite3.connect(self.home/'state_5.sqlite') as db:
            db.execute('CREATE TABLE thread_read_receipts(thread_id,first_unread_turn)')
            db.execute('INSERT INTO thread_read_receipts VALUES(?,?)', (ID,'old'))
        followups = FollowUpStore(self.home/'followup.json',now-172800)
        source = HookSource(self.home,self.store,waiting_since=0,followups=followups)
        self.assertEqual(source.snapshot()['total'],0)
        self.assertFalse(followups.entries)
        with sqlite3.connect(self.home/'state_5.sqlite') as db:
            db.execute('UPDATE thread_read_receipts SET first_unread_turn=NULL')
        current_ui['unreadByIdentity']['account']['local:mac'] = [ID]
        with sqlite3.connect(self.home/'.codex-global-state.sqlite') as db:
            db.execute('UPDATE settings SET value=?', (json.dumps(current_ui),))
        self.assertEqual(source.snapshot()['tasks'][0]['state'],'review')
        with sqlite3.connect(history) as db:
            db.execute('INSERT INTO thread_turns VALUES(?,?,?,?,?,?)', (ID,2,'inProgress',None,now,'new'))
        self.assertEqual(source.snapshot()['tasks'][0]['state'],'running')

    def test_recent_rollout_wins_over_stale_interrupted_projection(self):
        """等 SQLite 补入最新一轮之前，运行和已读后的跟进都应以新日志为准。"""
        from goose_followup import FollowUpStore
        from unittest.mock import patch

        moment = 1792551600
        with sqlite3.connect(self.home/'thread_history_1.sqlite') as db:
            db.execute('CREATE TABLE thread_turns(thread_id,rollout_ordinal,status,completed_at,started_at,turn_id)')
            db.execute('INSERT INTO thread_turns VALUES(?,?,?,?,?,?)',
                       (ID,1,'interrupted',moment,moment-5,'old'))
        self.source.followups = FollowUpStore(self.home/'followup.json',moment)
        self.event('task_started',1)
        with patch('goose_codex_source.time.time',return_value=moment+2):
            self.assertEqual([t['state'] for t in self.source.snapshot()['tasks']],['running'])
        self.set_unread([ID])
        self.event('task_complete',3)
        with patch('goose_codex_source.time.time',return_value=moment+4):
            self.assertEqual([t['state'] for t in self.source.snapshot()['tasks']],['review'])
        self.set_unread([])
        with patch('goose_codex_source.time.time',return_value=moment+5):
            snapshot = self.source.snapshot()
            self.assertEqual([t['state'] for t in snapshot['tasks']],['followup'])
            self.assertEqual(snapshot['peck_sequence'],0)

    def test_stop_is_not_completion_and_terminal_wins(self):
        """Stop不结束任务；日志完成覆盖更早Hook，后续新请求能再次开始。"""
        self.event('task_started',1)
        record_event({'session_id':ID,'hook_event_name':'Stop'},self.store)
        self.assertFalse(self.store.exists())
        record_event({'session_id':ID,'hook_event_name':'PermissionRequest','turn_id':'turn'},self.store,1792551602)
        self.assertEqual(self.source.snapshot()['tasks'][0]['state'],'review')
        self.event('task_complete',3)
        self.assertEqual(self.source.snapshot()['total'],0)
        record_event({'session_id':ID,'hook_event_name':'PostToolUse','turn_id':'turn'},self.store,1792551603.5)
        self.assertEqual(self.source.snapshot()['total'],0)  # 旧turn迟到的Hook不能复活已完成任务。
        record_event({'session_id':ID,'hook_event_name':'UserPromptSubmit','turn_id':'next'},self.store,1792551604)
        self.assertEqual(self.source.snapshot()['tasks'][0]['state'],'running')

    def test_partial_missing_and_ambiguous(self):
        """半行不解析，下轮完整后才生效；丢失日志仍保留未读，账号含糊则拒绝假在线。"""
        self.event('task_started',1)
        raw=self.rollout.read_bytes(); self.rollout.write_bytes(raw[:-3])
        self.assertEqual(self.source.snapshot()['total'],0)
        with self.rollout.open('ab') as f:f.write(raw[-3:])
        self.assertEqual(self.source.snapshot()['tasks'][0]['state'],'running')
        self.rollout.unlink(); self.set_unread([ID])
        self.assertEqual(self.source.snapshot()['tasks'][0]['state'],'review')
        (self.home/'.codex-global-state.json').write_text('{}')
        with self.assertRaises(ValueError):self.source.snapshot()

    def response(self, item):
        """item为模拟真实response_item；追加日志用于端到端解析，无返回值，IO错误上抛。"""
        with self.rollout.open('a') as stream:
            stream.write(json.dumps({'type':'response_item','timestamp':'2026-10-21T03:00:02Z','payload':item})+'\n')

    def test_async_waiting_survives_background_work_and_partial_answers(self):
        """异步提问两题：accepted/其他工具/完成不能冲掉等待，回答一题仍等待，答完恢复原状态。"""
        self.event('task_started',1)
        self.response({'type':'function_call','name':'request_user_input_async','call_id':'ask',
                       'arguments':json.dumps({'questions':[{'title':'a'},{'title':'b'}]})})
        self.response({'type':'function_call_output','call_id':'ask','output':'{"accepted":true}'})
        record_event({'session_id':ID,'hook_event_name':'PostToolUse','turn_id':'turn'},self.store,1792551604)
        self.assertEqual(self.source.snapshot()['tasks'][0]['state'],'waiting')
        # 重建源也必须恢复待回答状态，不能只依赖进程内标记。
        self.assertEqual(HookSource(self.home,self.store,waiting_since=0).snapshot()['tasks'][0]['state'],'waiting')
        self.event('task_complete',3)
        self.assertEqual(self.source.snapshot()['tasks'][0]['state'],'waiting')
        for index in range(2):
            answer=[{'questionItemId':json.dumps(['request_user_input_async','ask',index]),'answer':'yes'}]
            self.response({'type':'message','role':'user','content':[{'type':'input_text','text':
                '<send_user_message_question_reply>'+json.dumps(answer)+'</send_user_message_question_reply>'}]})
            self.assertEqual(self.source.snapshot()['total'],1 if index==0 else 0)
        self.assertNotIn('yes',str(self.source.files))

    def test_sync_question_and_direct_message_clear(self):
        """同步提问待工具输出后恢复；直接发送普通消息可取代旧异步问题，中断也清除等待。"""
        self.event('task_started',1)
        self.response({'type':'function_call','name':'functions.request_user_input','call_id':'sync',
                       'arguments':'{"questions":[{}]}'})
        self.assertEqual(self.source.snapshot()['tasks'][0]['state'],'waiting')
        self.response({'type':'function_call_output','call_id':'sync','output':'{"answers":{}}'})
        self.assertEqual(self.source.snapshot()['tasks'][0]['state'],'running')
        question={'type':'function_call','name':'request_user_input_async','call_id':'async','arguments':'{"questions":[{}]}'}
        self.response(question)
        self.assertEqual(self.source.snapshot()['tasks'][0]['state'],'waiting')
        self.response({'type':'message','role':'user','content':[{'type':'input_text','text':'skip it'}]})
        self.assertEqual(self.source.snapshot()['tasks'][0]['state'],'running')
        self.response(question);self.event('turn_aborted',5)
        self.assertEqual(self.source.snapshot()['total'],0)

    def test_historical_question_never_revived_but_new_one_survives_restart(self):
        """功能启用前的问题即使未回答也不恢复；启用后的问题重启后保留，不能靠更新时间猜。"""
        self.event('task_started',1)
        old={'type':'function_call','name':'request_user_input_async','call_id':'old','arguments':'{"questions":[{}]}'}
        self.response(old)  # timestamp=03:00:02，在启用时间之前。
        self.event('task_complete',3)
        cutoff=1792551604
        source=HookSource(self.home,self.store,waiting_since=cutoff)
        self.assertEqual(source.snapshot()['total'],0)
        with self.rollout.open('a') as stream:
            stream.write(json.dumps({'timestamp':'2026-10-21T03:00:05Z','type':'response_item',
                'payload':{**old,'call_id':'new'}})+'\n')
        self.assertEqual(source.snapshot()['tasks'][0]['state'],'waiting')
        restored=HookSource(self.home,self.store,waiting_since=cutoff)
        self.assertEqual(restored.snapshot()['tasks'][0]['state'],'waiting')
        self.assertNotIn('old',restored.files[ID]['pending'])

    def test_read_to_followup_does_not_touch_unread_flags_or_revive_history(self):
        """源端已读→待跟进的真实日志/SQLite集成；重启与重复打开不续期，30分钟后隐藏。"""
        from goose_followup import FollowUpStore
        from unittest.mock import patch
        moment=1792551600.0  # 北京时间11点。
        store=FollowUpStore(self.home/'followup.json',moment)
        source=HookSource(self.home,self.store,waiting_since=0,followups=store)
        self.event('task_started',1)
        self.set_unread([ID]);self.event('task_complete',3)
        with patch('goose_codex_source.time.time',return_value=moment+4):
            self.assertEqual(source.snapshot()['tasks'][0]['state'],'review')
        self.set_unread([])
        with patch('goose_codex_source.time.time',return_value=moment+5):
            self.assertEqual(source.snapshot()['tasks'][0]['state'],'followup')
        restored=HookSource(self.home,self.store,waiting_since=0,followups=FollowUpStore(self.home/'followup.json'))
        with patch('goose_codex_source.time.time',return_value=moment+1804):
            self.assertEqual(restored.snapshot()['tasks'][0]['state'],'followup')
        with patch('goose_codex_source.time.time',return_value=moment+1805):
            payload=restored.snapshot()
            self.assertEqual(payload['tasks'][0]['state'],'overdue')
            self.assertEqual(payload['peck_sequence'],1)
        self.assertEqual(restored.read_unread(),set())

    def test_dismiss_survives_completion_open_restart_and_new_turn(self):
        """撤下不改Codex；同轮完成/已读/重启均不再出现，真实新执行才解除，无历史列表。"""
        from goose_followup import FollowUpStore
        followups=FollowUpStore(self.home/'followup.json',0)
        source=HookSource(self.home,self.store,waiting_since=0,followups=followups)
        self.event('task_started',1)
        self.event('task_complete',2)
        self.assertEqual(source.control('list','0')['total'],1)
        ui=(self.home/'.codex-global-state.json').read_bytes()
        self.assertTrue(source.control('ignore',ID)['ok'])
        self.assertEqual(source.snapshot()['total'],0)
        self.assertEqual(source.control('list','0')['items'],[])
        self.assertTrue(source.control('ignore',ID)['ok']) # 回执丢失后的重试也幂等。
        self.event('task_complete',3)
        restored=HookSource(self.home,self.store,waiting_since=0,followups=FollowUpStore(self.home/'followup.json'))
        self.assertEqual(restored.snapshot()['total'],0)
        self.assertEqual((self.home/'.codex-global-state.json').read_bytes(),ui)
        with self.rollout.open('a') as f:
            f.write(json.dumps({'timestamp':'2026-10-21T03:00:05Z','type':'event_msg','payload':{'type':'task_started','turn_id':'new-turn'}})+'\n')
        self.assertEqual(restored.snapshot()['tasks'][0]['state'],'running')
        self.assertEqual(restored.control('list','0')['total'],1)
        self.assertNotIn('dismissed_turn',restored.followups.entries[ID])

    def test_phone_catalog_includes_items_beyond_four_screen_slots(self):
        """同一个真实源生成全部Codex目录和四槽，手机可撤下第五项，不能只读屏幕四槽。"""
        from goose_followup import FollowUpStore
        with sqlite3.connect(self.home/'state_5.sqlite') as db:
            for i in range(2,7):
                identity=f'11111111-1111-4111-8111-{i:012d}'
                db.execute('INSERT INTO threads VALUES(?,?,?,?,?,?,?,0,NULL,?)',(identity,'extra','title','/test',1,str(self.rollout),None,'Codex Desktop'))
        self.event('task_started',1)
        self.event('task_complete',2)
        source=HookSource(self.home,self.store,waiting_since=0,followups=FollowUpStore(self.home/'followup.json',0))
        self.assertEqual(len(source.snapshot()['tasks']),4)
        first=source.control('list','0');second=source.control('list','4')
        self.assertEqual(first['total'],6);self.assertEqual(len(second['items']),2)
        self.assertTrue(source.control('ignore',second['items'][0]['id'])['ok'])
        self.assertEqual(source.snapshot()['total'],5)
        self.assertEqual(source.followups.peck_sequence,0)

    def test_active_states_cannot_be_dismissed_even_from_stale_phone(self):
        """源端刷新后再判断：运行/待查看/待回答均拒绝，不写终止标记；只有跟进允许。"""
        from goose_followup import FollowUpStore
        source=HookSource(self.home,self.store,waiting_since=0,followups=FollowUpStore(self.home/'followup.json',0))
        self.event('task_started',1)
        with self.assertRaises(PermissionError):source.control('ignore',ID)
        self.event('task_complete',2);self.set_unread([ID])
        with self.assertRaises(PermissionError):source.control('ignore',ID)
        self.set_unread([])
        self.assertEqual(source.control('list','0')['items'][0]['state'],'followup')
        # 刚读完目录立刻出现问题，旧手机里的可点击按钮也必须被新状态挡住。
        self.response({'type':'function_call','name':'request_user_input_async','call_id':'guard',
            'arguments':'{"questions":[{}]}'})
        with self.assertRaises(PermissionError):source.control('ignore',ID)
        self.assertNotEqual(source.followups.entries[ID]['mode'],'dismissed')

    def test_hook_payload_is_metadata_only(self):
        """Hook正文、prompt与工具参数不能落入数据库，延迟旧事件不能倒退状态。"""
        record_event({'session_id':ID,'hook_event_name':'PostToolUse','prompt':'PRIVATE'},self.store,20)
        record_event({'session_id':ID,'hook_event_name':'Interrupt'},self.store,10)
        self.assertEqual(self.source.hooks()[ID][0],'running')
        self.assertNotIn(b'PRIVATE',self.store.read_bytes())


if __name__ == '__main__':unittest.main()
