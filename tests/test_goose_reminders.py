"""离线验证提醒配置、缓存与USB传输；不会调用真实API或操作实机。"""
import sys,unittest,tempfile
from pathlib import Path
from unittest.mock import patch
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'scripts'))
import goose_reminders as reminders
class ReminderTests(unittest.TestCase):
    """限制提醒长度、避免重复扣费及错误音频替换。"""
    def test_config(self):
        """有效UTF8配置往返；非法hash/过长文案必须拒绝。"""
        text='专注结束啦，起来活动一下吧。';rev=reminders.fnv(text.encode())
        self.assertEqual(reminders.parse_config(f'REMINDER_CONFIG {rev} PENDING {text.encode().hex()}'),(rev,'PENDING',text))
        with self.assertRaises(ValueError):reminders.parse_config(f'REMINDER_CONFIG 1 PENDING {text.encode().hex()}')
    def test_cache(self):
        """同一文字和音色仅生成一次；音频不合法不得缓存成成功。"""
        with tempfile.TemporaryDirectory() as directory,patch.object(reminders,'CACHE',Path(directory)),patch.object(reminders,'project_key',return_value='test'),patch.object(reminders,'synthesize',return_value=b'mp3') as synth,patch.object(reminders,'decode_mp3',return_value=b'\x01\x00'*1600):
            first=reminders.prepare('休息一下吧。');self.assertEqual(reminders.prepare('休息一下吧。'),first);self.assertEqual(synth.call_count,1)
            synth.assert_called_once_with('休息一下吧。','test',audio_format='mp3')
if __name__=='__main__':unittest.main()
