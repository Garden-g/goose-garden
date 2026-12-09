"""真实HTTP进程验证角色隔离、幂等、二进制领取、回执和持久化，不调用云端。"""
import importlib.util
import json
import os
from pathlib import Path
import socket
import struct
import subprocess
import tempfile
import time
import unittest
import urllib.error
import urllib.request

ROOT = Path(__file__).resolve().parents[1]


class LoongServiceTest(unittest.TestCase):
    """每项测试独立数据库和进程，避免测试数据混入真实设备。"""

    def setUp(self):
        """启动只绑定本地的真实服务；等待就绪最多3秒，失败抛异常。"""
        self.temp = tempfile.TemporaryDirectory()
        with socket.socket() as sock:
            sock.bind(('127.0.0.1', 0)); port = sock.getsockname()[1]
        self.base = f'http://127.0.0.1:{port}'
        self.process = subprocess.Popen(['python3', str(ROOT/'cloud/esp32_pet/server.py')],
            env={**os.environ, 'ESP32_PET_PORT': str(port), 'ESP32_PET_DB': self.temp.name+'/db',
                 'ESP32_PET_DEVICE_TOKEN': 'device-test', 'ESP32_PET_PUBLISH_TOKEN': 'publish-test'},
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        for _ in range(60):
            try:
                self.call('/healthz'); break
            except OSError: time.sleep(.05)
        else: raise RuntimeError('test server did not start')

    def tearDown(self):
        """关闭测试进程并删除临时库；不修改真实凭证或服务器。"""
        self.process.terminate(); self.process.wait(timeout=3); self.temp.cleanup()

    def call(self, path, role=None, data=None):
        """发真实HTTP请求，返回原始字节；401/400等原样抛HTTPError供断言。"""
        headers = {'Content-Type': 'application/json'}
        if role: headers['Authorization'] = 'Bearer '+role+'-test'
        request = urllib.request.Request(self.base+path,
            data=None if data is None else json.dumps(data).encode(), headers=headers)
        with urllib.request.urlopen(request, timeout=2) as response: return response.read()

    def test_roles_ack_and_duplicate(self):
        """发送与接收凭证不可互换；显示回执只在设备带ack后为真，重复id不变更版本。"""
        value = {'id': 'test-1', 'title': 'Loong 来啦', 'text': '喝口水吧。', 'ttl_seconds': 600}
        for role in (None, 'device'):
            with self.assertRaises(urllib.error.HTTPError) as caught: self.call('/api/loong/message', role, value)
            self.assertEqual(caught.exception.code, 401)
        sent = json.loads(self.call('/api/loong/message', 'publish', value))
        again = json.loads(self.call('/api/loong/message', 'publish', value))
        self.assertTrue(again['duplicate']); self.assertEqual(sent['sequence'], again['sequence'])
        with self.assertRaises(urllib.error.HTTPError): self.call('/api/device/message', 'publish')
        raw = self.call('/api/device/message', 'device')
        version, seq, expires, title_size, body_size = struct.unpack('<BIIBH', raw[:12])
        self.assertEqual((version, seq), (1, sent['sequence']))
        self.assertEqual(len(raw), 12+title_size+body_size)
        self.assertEqual(raw[12:12+title_size].decode(), value['title'])
        raw2 = self.call('/api/device/message?v=2', 'device')
        v2, seq2, created, expires2, size2, body2 = struct.unpack('<BIIIBH', raw2[:16])
        self.assertEqual((v2, seq2, expires2, size2, body2), (2, seq, expires, title_size, body_size))
        self.assertLessEqual(abs(created-int(time.time())), 3)
        self.assertEqual(raw2[16:], raw[12:])
        self.assertEqual(self.call('/api/device/message?v=2', 'device'), raw2)
        status = json.loads(self.call('/api/loong/status', 'publish'))
        self.assertFalse(status['message']['displayed'])
        self.call('/api/device/message?ack='+str(seq), 'device')
        self.assertTrue(json.loads(self.call('/api/loong/status', 'publish'))['message']['displayed'])
        with self.assertRaises(urllib.error.HTTPError): self.call('/api/loong/message', 'publish', {**value, 'text': '变了'})

    def test_validation_and_persistence(self):
        """拒绝超长及控制字符；重开SQLite保存消息，旧TTL已过仍保留最新消息，新消息才替换。"""
        spec = importlib.util.spec_from_file_location('pet_service', ROOT/'cloud/esp32_pet/server.py')
        module = importlib.util.module_from_spec(spec); spec.loader.exec_module(module)
        path = self.temp.name+'/offline.db'; store = module.Store(path)
        first = {'id': 'one', 'title': 'a', 'text': 'b', 'ttl_seconds': 600}
        for bad in ({**first, 'text': 'x'*57}, {**first, 'text': '\n'}, {**first, 'ttl_seconds': True}):
            with self.assertRaises(ValueError): store.publish(bad)
        store.publish(first); second = store.publish({**first, 'id': 'two'})
        store.db.execute('UPDATE messages SET expires=1 WHERE seq=?', (second['seq'],)); store.db.commit(); store.db.close()
        reopened = module.Store(path)
        self.assertEqual(reopened.latest()['id'], 'two')
        raw = reopened.device_poll(0, 2)
        version, seq, created, until, title_size, body_size = struct.unpack('<BIIIBH', raw[:16])
        self.assertEqual((version, seq, until), (2, second['seq'], 0xffffffff))
        self.assertEqual(raw[16:], b'ab')
        self.assertTrue(reopened.status()['message']['active'])
        self.assertIsNone(reopened.status()['message']['expires_at'])
        self.assertEqual(reopened.status()['message']['retention'], 'until_replaced')
        newest = reopened.publish({**first, 'id': 'three', 'text': 'new'})
        self.assertEqual(struct.unpack('<BIIIBH', reopened.device_poll(0, 2)[:16])[1], newest['seq'])
        reopened.db.close()


if __name__ == '__main__': unittest.main()
