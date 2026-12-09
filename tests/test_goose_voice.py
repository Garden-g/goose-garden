"""验证语音问句不会编造计划，以及ASR二进制响应/坏包处理。"""
import gzip
import importlib.util
import json
from pathlib import Path
import struct
import unittest

SPEC = importlib.util.spec_from_file_location("voice", Path(__file__).resolve().parents[1] / "scripts/goose_voice.py")
voice = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(voice)


class VoiceTests(unittest.TestCase):
    """计划问句、未校时和协议边界的回归检查。"""

    def test_plan_is_authoritative(self) -> None:
        """原样保留设备名称和顺序，无参数/返回值，断言失败抛AssertionError。"""
        self.assertEqual(voice.skincare_reply("今天涂啥？", 1792500000, ["自定义甲", "PM乳"]), "嘎，今晚按这个顺序来：自定义甲，然后PM乳。")
        self.assertEqual(voice.skincare_reply("今天图什么", 1792500000, []), "嘎，今天没有安排护肤步骤。")
        self.assertIn("校准", voice.skincare_reply("今天涂啥", 0, ["旧步骤"]))
        self.assertIsNone(voice.skincare_reply("今天吃什么", 1792500000, ["不能读出来"]))
        self.assertNotIn("旧步骤", voice.skincare_reply("明天涂啥", 1792500000, ["旧步骤"]))

    def test_server_frame(self) -> None:
        """确认含负序号尾帧和gzip解码，无参数/返回值，断言失败抛AssertionError。"""
        payload = gzip.compress(json.dumps({"result": {"text": "今天涂啥"}}).encode())
        raw = bytes((0x11, 0x93, 0x11, 0)) + struct.pack(">iI", -1, len(payload)) + payload
        result, final = voice.asr_response(raw)
        self.assertEqual(result["result"]["text"], "今天涂啥")
        self.assertTrue(final)
        with self.assertRaises(ValueError):
            voice.asr_response(raw[:-1])

    def test_client_final_packet(self) -> None:
        """确认最后音频标志、长度及内容，无参数/返回值，断言失败抛AssertionError。"""
        packet = voice.asr_packet(2, b"\0\0" * 320, last=True)
        self.assertEqual(packet[:4], b"\x11\x22\x01\0")
        self.assertEqual(struct.unpack(">I", packet[4:8])[0], len(packet) - 8)
        self.assertEqual(gzip.decompress(packet[8:]), b"\0\0" * 320)

class BridgeLifecycleTests(unittest.TestCase):
    """慢云端调用期间USB心跳仍有进展，取消的会话不会播放迟到回答。"""

    def test_arm_waits_for_fresh_reply_and_never_arms_cancelled_turn(self) -> None:
        """点击后先重建会话，新回执才ARM；重复状态不重复收音，取消状态永不开麦。"""
        b = voice.VoiceBridge.__new__(voice.VoiceBridge)
        b.session_id, b.session_state = 12, 'STARTING'
        b.prepared_id = b.armed_id = None
        commands = []
        b.send = commands.append
        b.reconnect_usb = lambda reason: commands.append('REOPEN ' + reason)
        b.prepare_turn(False)
        self.assertEqual(commands, ['REOPEN prepare_turn'])
        b.prepare_turn(True)
        b.prepare_turn(True)
        self.assertEqual(commands, ['REOPEN prepare_turn', 'VOICE_ARM 12'])
        b.session_id, b.session_state = 13, 'CANCELLED'
        b.prepare_turn(True)
        self.assertEqual(len(commands), 2)

    def test_host_lease_requires_device_reply(self) -> None:
        """USB只写得进去不代表录音能回传；只有收到状态回执才续设备租约，无API/硬件。"""
        from unittest.mock import patch

        class Link:
            """模拟USB单向故障后恢复，不读取配置或真实设备。"""
            def __init__(self) -> None:
                """建立空响应和命令记录，无异常。"""
                self.writes = []
                self.response = b''

            def write(self, data: bytes) -> None:
                """记录写入，无返回值。"""
                self.writes.append(data)

            def read_until(self, *_args) -> bytes:
                """返回预置的一行或超时空串，无异常。"""
                return self.response

        b = voice.VoiceBridge.__new__(voice.VoiceBridge)
        b.link = Link()
        b.partial = bytearray()
        b.heartbeat = b.probe_at = 0.0
        b.session_id, b.session_state = 0, 'IDLE'
        b.last_rx = 10.0
        b.prepared_id = b.armed_id = None
        b.last_status = {}
        with patch.object(voice.time, 'monotonic', return_value=10.0):
            b.read()
            self.assertNotIn(b'VOICE_HOST\n', b.link.writes)
            self.assertIn(b'VOICE_STATUS\n', b.link.writes)
            b.link.response = b'[INFO] VOICE_STATUS ready=0 enabled=0 upload=0 frame=22 epoch=1792510357 id=0 state=IDLE worker_idle=1 mic=0 heap=200000 psram=8000000\n'
            b.read()
            self.assertEqual(b.link.writes[-1], b'VOICE_HOST\n')

    def test_cloud_wait_does_not_block_host_and_cancel_drops_answer(self) -> None:
        """模拟两轮慢请求及取消；不读配置、不接设备、不调API，失败抛AssertionError。"""
        from unittest.mock import patch
        import threading
        import time as real_time

        for cancelled in (False, True):
            released = threading.Event()
            finished = threading.Event()
            played = []
            clock = [0.0]

            def now() -> float:
                """返回受控单调时间，模拟数秒等待而无需真实网络。"""
                clock[0] += 0.15
                return clock[0]

            def answer(_pcm: bytes, _epoch: int, _steps: list[str]) -> bytes:
                """阻塞模拟云端worker；主线程必须仍能继续读取并解除阻塞。"""
                released.wait(timeout=2)
                finished.set()
                return b'\0\0'

            class Link:
                """最小USB替身，只提供测试行与写入记录，不访问本机串口。"""
                count = 0
                writes: list[bytes]

                def __init__(self) -> None:
                    """建立独立命令记录，无参数/返回值。"""
                    self.writes = []

                def write(self, data: bytes) -> None:
                    """记录待发送数据，无返回值、无异常。"""
                    self.writes.append(data)

                def read_until(self, *_args) -> bytes:
                    """按顺序模拟收音、取消和迟到结果，末尾断线结束run。"""
                    self.count += 1
                    initial = [b'[INFO] VOICE_STATE id=9 state=THINKING\n',
                               b'VOICE_START 2 1792500000 9 \n',
                               b'VOICE_DATA AAA=\n', b'VOICE_END\n']
                    if self.count <= len(initial):
                        return initial[self.count - 1]
                    if self.count == 10 and cancelled:
                        return b'[INFO] VOICE_STATE id=9 state=CANCELLED\n'
                    if self.count == 40:
                        released.set()
                    if self.count > 45 and finished.is_set():
                        raise voice.serial.SerialException('test complete')
                    real_time.sleep(.001)
                    if self.count % 6 == 0:
                        state = 'CANCELLED' if cancelled and self.count >= 10 else 'THINKING'
                        return f'[INFO] VOICE_STATUS ready=1 id=9 state={state}\n'.encode()
                    return b''

            bridge = voice.VoiceBridge.__new__(voice.VoiceBridge)
            bridge.link = Link()
            bridge.partial = bytearray()
            bridge.heartbeat = 0.0
            bridge.probe_at = 0.0
            bridge.session_id = 0
            bridge.session_state = 'IDLE'
            bridge.last_rx = 0.0
            bridge.prepared_id = bridge.armed_id = None
            bridge.last_status = {}
            bridge.answer = answer
            bridge.play = lambda pcm, turn: played.append(turn)
            try:
                with patch.object(voice.time, 'monotonic', now):
                    with self.assertRaises(voice.serial.SerialException):
                        bridge.run()
                self.assertGreaterEqual(bridge.link.writes.count(b'VOICE_HOST\n'), 2)
                self.assertEqual(played, [] if cancelled else [9])
            finally:
                released.set()


if __name__ == "__main__":
    unittest.main()
