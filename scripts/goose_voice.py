"""大鹅 USB 语音中转：仅使用项目 .env；识别问句后按设备当天计划播报。"""
from __future__ import annotations

import argparse
import asyncio
import base64
import gzip
import json
import logging
from pathlib import Path
from concurrent.futures import ThreadPoolExecutor, Future
import re
import shlex
import struct
import time
import urllib.request
import uuid
import wave

import serial
from serial.tools import list_ports
from websockets.asyncio.client import connect

ROOT = Path(__file__).resolve().parents[1]
LOG = logging.getLogger("goose.voice")
MAX_RECORD_BYTES = 16000 * 2 * 7
MAX_PLAY_BYTES = 16000 * 2 * 25


def device_port(explicit: str | None) -> str:
    """解析指定串口或唯一Espressif USB口；返回路径，未插入/多设备时抛ValueError，不猜端口。"""
    if explicit:
        return explicit
    ports = [p.device for p in list_ports.comports() if (p.vid, p.pid) == (0x303A, 0x1001)]
    if len(ports) != 1:
        raise ValueError("请连接唯一的大鹅USB设备，或通过 --port 指定串口")
    return ports[0]


def project_key() -> str:
    """从项目.env独立读取语音Key，无参数，返回字符串；缺失/引号不合法抛ValueError，不读取全局环境。"""
    config: dict[str, str] = {}
    for line in (ROOT / ".env").read_text().splitlines():
        match = re.match(r"^\s*(?:export\s+)?([A-Za-z_][A-Za-z0-9_]*)\s*=\s*(.*)$", line)
        if match:
            values = shlex.split(match[2], comments=True)
            config[match[1]] = values[0] if values else ""
    key = config.get("GOOSE_SPEECH_API_KEY", "")
    if not key:
        raise ValueError("项目 .env 缺少 GOOSE_SPEECH_API_KEY")
    return key


def asr_packet(kind: int, payload: bytes, *, last: bool = False) -> bytes:
    """编码火山二进制包；kind为1/2、payload为原文，last标记尾音频；返回gzip包，无预期异常。"""
    compressed = gzip.compress(payload)
    return bytes((0x11, (kind << 4) | (2 if last else 0), 0x11 if kind == 1 else 0x01, 0)) + struct.pack(">I", len(compressed)) + compressed


def asr_response(raw: bytes) -> tuple[dict, bool]:
    """解析二进制响应与结束标志；raw为服务端帧，返回JSON/是否最终帧，坏包或业务错误抛ValueError。"""
    if len(raw) < 8:
        raise ValueError("ASR响应太短")
    kind, flags = raw[1] >> 4, raw[1] & 15
    pos = (raw[0] & 15) * 4
    if kind == 15:
        code = struct.unpack_from(">I", raw, pos)[0]
        raise ValueError(f"ASR业务错误 code={code}")
    if kind != 9:
        raise ValueError(f"不支持的ASR响应类型 {kind}")
    if flags & 1:
        pos += 4  # 含序号的服务端帧，先跳过有符号序号。
    size = struct.unpack_from(">I", raw, pos)[0]
    payload = raw[pos + 4:]
    if size != len(payload):
        raise ValueError("ASR响应长度不匹配")
    if raw[2] & 15 == 1:
        payload = gzip.decompress(payload)
    data = json.loads(payload)
    if data.get("code", 20000000) not in (0, 1000, 20000000):
        raise ValueError(f"ASR业务错误 code={data.get('code')}")
    return data, bool(flags & 2)


async def recognize(pcm: bytes, key: str) -> str:
    """识别16k单声道PCM；pcm为音频，key仅作请求头；返回文字，网络/业务失败抛异常。"""
    if not pcm or len(pcm) > MAX_RECORD_BYTES or len(pcm) % 2:
        raise ValueError("录音长度非法")
    rid = str(uuid.uuid4())
    headers = {"X-Api-Key": key, "X-Api-Resource-Id": "volc.seedasr.sauc.duration", "X-Api-Request-Id": rid}
    request = {"user": {"uid": "goose-garden"}, "audio": {"format": "pcm", "codec": "raw", "rate": 16000, "bits": 16, "channel": 1},
               "request": {"model_name": "bigmodel", "enable_itn": True, "enable_punc": True, "show_utterances": True,
                           "corpus": {"context": json.dumps({"hotwords": [{"word": "今天涂啥"}, {"word": "今天涂什么"}, {"word": "护肤"}]}, ensure_ascii=False)}}}
    LOG.info("ASR_START request_id=%s audio_bytes=%d", rid, len(pcm))
    async with asyncio.timeout(30):
        async with connect("wss://openspeech.bytedance.com/api/v3/sauc/bigmodel_nostream", additional_headers=headers, open_timeout=15, max_size=2**20) as ws:
            await ws.send(asr_packet(1, json.dumps(request).encode()))
            initial, _ = asr_response(await ws.recv())
            LOG.info("ASR_ACCEPTED request_id=%s", rid)
            # 每包200ms，以小包提交避免单包过大；尾包显式结束本句。
            for pos in range(0, len(pcm), 6400):
                await ws.send(asr_packet(2, pcm[pos:pos + 6400], last=pos + 6400 >= len(pcm)))
                await asyncio.sleep(0.01)
            text = ""
            while True:
                data, final = asr_response(await ws.recv())
                result = data.get("result", {})
                if isinstance(result, dict):
                    text = result.get("text", text)
                if final:
                    LOG.info("ASR_DONE request_id=%s text=%s", rid, text)
                    return text


def synthesize(text: str, key: str, audio_format: str = "pcm") -> bytes:
    """合成16k音频；text为播报、key为项目凭证、audio_format为pcm或mp3；返回音频，网络/参数错误抛异常。"""
    if audio_format not in {"pcm", "mp3"}:
        raise ValueError("不支持的合成音频格式")
    rid = str(uuid.uuid4())
    body = {"user": {"uid": "goose-garden"}, "req_params": {"text": text, "speaker": "zh_female_vv_uranus_bigtts",
            "audio_params": {"format": audio_format, "sample_rate": 16000}}}
    request = urllib.request.Request("https://openspeech.bytedance.com/api/v3/tts/unidirectional", data=json.dumps(body).encode(),
        headers={"Content-Type": "application/json", "X-Api-Key": key, "X-Api-Resource-Id": "seed-tts-2.0", "X-Api-Request-Id": rid})
    LOG.info("TTS_START request_id=%s characters=%d", rid, len(text))
    output = bytearray()
    finished = False
    with urllib.request.urlopen(request, timeout=30) as response:
        for raw in response:
            raw = raw.strip()
            if raw.startswith(b"data:"):
                raw = raw[5:].strip()
            if not raw:
                continue
            data = json.loads(raw)
            code = data.get("code")
            if code not in (0, 20000000):
                raise ValueError(f"TTS业务错误 code={code}")
            if data.get("data"):
                output.extend(base64.b64decode(data["data"], validate=True))
            if len(output) > MAX_PLAY_BYTES:
                raise ValueError("播报超过25秒限制")
            finished |= code == 20000000
    if not output or not finished or (audio_format == "pcm" and len(output) % 2):
        raise ValueError("TTS未返回完整有效音频")
    LOG.info("TTS_DONE request_id=%s audio_bytes=%d", rid, len(output))
    return bytes(output)


def skincare_reply(question: str, epoch: int, steps: list[str]) -> str | None:
    """将问句映射为设备当前计划；epoch=0代表未校时，steps有序；返回播报或None，不生成护肤建议。"""
    compact = re.sub(r"[\W_]", "", question)
    if any(word in compact for word in ("明天", "后天", "昨天", "周一", "周二", "周三", "周四", "周五", "周六", "周日")):
        return "嘎，我现在只会查询今天的护肤计划。" if any(w in compact for w in ("涂", "护肤", "抹", "擦")) else None
    # 仅纠正常见的整句同音误识别，不把任意含“今天”的闲聊当作护肤指令。
    compact = re.sub(r"(今天|今晚)图(啥|什么)", r"\1涂\2", compact)
    if not any(word in compact for word in ("今天", "今晚", "护肤", "涂啥", "涂什么", "抹什么", "擦什么")):
        return None
    if not any(word in compact for word in ("涂", "抹", "擦", "护肤", "用什么")):
        return None
    if epoch < 1577836800:
        return "嘎，我的日期还没校准，请先连接手机。"
    if not steps:
        return "嘎，今天没有安排护肤步骤。"
    return "嘎，今晚按这个顺序来：" + "，然后".join(steps) + "。"


class VoiceBridge:
    """维护唯一USB串口与音频传输；密钥只保存在本进程内。"""

    def __init__(self, port: str, key: str, volume: int = 80, enable_audio: bool = False) -> None:
        """打开port串口并校时；enable_audio为旧参数，不再自动开麦；串口/校时失败抛异常。"""
        self.session_id = 0
        self.session_state = "IDLE"
        self.last_status: dict[str, str] = {}
        self.last_rx = time.monotonic()
        self.prepared_id: int | None = None
        self.armed_id: int | None = None
        self.key = key
        self.volume = volume
        self.link = serial.Serial()
        self.link.port, self.link.baudrate, self.link.timeout = port, 115200, 0.25
        self.link.dtr = self.link.rts = True
        self.link.open()
        self.link.write_timeout = 3
        self.partial = bytearray()
        self.heartbeat = 0.0
        self.probe_at = 0.0
        # USB拔插可能令RTC完整性标志失效；每次连接用Mac当前时间校准，避免读错星期。
        deadline, next_send = time.monotonic() + 12, 0.0
        requested = 0
        while time.monotonic() < deadline:
            if time.monotonic() >= next_send:
                requested = int(time.time())
                self.send(f"TIME {requested}")
                next_send = time.monotonic() + 1
            if self.read().startswith(f"[INFO] TIME_SYNC epoch={requested} "):
                LOG.info("DEVICE_CLOCK_SYNCED")
                break
        else:
            self.link.close()
            raise TimeoutError("设备未确认自动校时")
        # 启动中转只建立主机租约；只有手机V|start才允许设备单次收音。
        self.send("VOICE_OFF")
        # 不能只凭Mac写成功就宣布可收音：必须先确认设备→Mac的回传方向也通。
        self.probe_at = self.heartbeat = 0.0
        deadline = time.monotonic() + 5
        while time.monotonic() < deadline:
            self.read()
            if self.heartbeat:
                LOG.info("DEVICE_DUPLEX_CONFIRMED")
                break
        else:
            self.link.close()
            raise TimeoutError("USB双向状态未确认，未开启收音")

    def send(self, line: str) -> None:
        """发送ASCII命令line，无返回值；断开/超时抛串口异常，不记录音频/凭证。"""
        self.link.write((line + "\n").encode("ascii"))

    def reconnect_usb(self, reason: str) -> None:
        """仅重开Mac串口会话；reason用于安全日志，不发OFF/不校时/不重启板子，失败抛串口异常。"""
        LOG.warning("USB_SESSION_REOPEN reason=%s frame_before=%s", reason, self.last_status.get("frame", "unknown"))
        self.link.close()
        self.link.open()
        self.partial.clear()
        self.probe_at = self.heartbeat = 0.0
        self.last_rx = time.monotonic()

    def prepare_turn(self, confirmed_status: bool) -> None:
        """单次开麦前更新USB会话并核对新回执；只对同编号STARTING发送ARM，其它状态不录音。"""
        if self.session_state != "STARTING" or self.armed_id == self.session_id:
            return
        if self.prepared_id != self.session_id:
            self.prepared_id = self.session_id
            self.reconnect_usb("prepare_turn")
            return
        if confirmed_status:
            # 这条status来自重开后的USB往返，才允许设备在本次用户点击范围内收音。
            self.send(f"VOICE_ARM {self.session_id}")
            self.armed_id = self.session_id
            LOG.info("TURN_ARMED id=%d", self.session_id)

    def read(self) -> str:
        """收一条USB行；每3秒请求状态，仅收到回执才续设备租约；断线抛串口异常。"""
        if time.monotonic()-self.last_rx > 6:
            self.reconnect_usb("rx_stalled")
        if time.monotonic() - self.probe_at > 3:
            # 周期往返也避免USB长时间只有OUT流量；不传音频，不初始化麦克风。
            self.send("VOICE_STATUS")
            self.probe_at = time.monotonic()
        raw = self.link.read_until(b"\n", 4096)
        self.partial.extend(raw)
        if len(self.partial) > 4096:
            self.partial.clear()
            raise ValueError("USB行过长")
        if not self.partial.endswith(b"\n"):
            return ""
        line = self.partial.decode("ascii", errors="replace").strip()
        self.partial.clear()
        self.last_rx = time.monotonic()
        match = re.match(r"\[INFO\] VOICE_STATE id=(\d+) state=(\w+)$", line)
        if match:
            self.session_id, self.session_state = int(match[1]), match[2]
            self.prepare_turn(False)
        if line.startswith("[INFO] VOICE_STATUS ready="):
            status = dict(re.findall(r"(\w+)=(\w+)", line))
            if (status.get("id", "").isdigit() and status.get("state") in {
                "IDLE", "STARTING", "LISTENING", "THINKING", "PLAYING", "DONE",
                "NO_SPEECH", "UNRELATED", "CANCELLED", "TIMEOUT", "ERROR",
            }):
                self.session_id, self.session_state = int(status["id"]), status["state"]
                self.last_status = status
                self.send("VOICE_HOST")
                self.heartbeat = time.monotonic()
                self.prepare_turn(True)
        if line.startswith(("[INFO]", "[WARN]", "[ERROR]")):
            LOG.info("DEVICE %s", line)
        return line

    def expect(self, expected: str, timeout: float = 5) -> None:
        """等待exact字符串expected，timeout单位秒；无返回值，超时抛TimeoutError。"""
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            if self.read() == expected:
                return
        raise TimeoutError(f"设备未确认 {expected.split()[0]}")

    def play(self, pcm: bytes, turn_id: int) -> None:
        """播放当前turn_id的PCM；每包等确认并维持心跳，取消/超时抛异常，不触发录音。"""
        if not pcm or len(pcm) % 2 or len(pcm) > MAX_PLAY_BYTES:
            raise ValueError("播放长度非法")
        self.send(f"VOICE_VOLUME {self.volume}")
        self.send(f"VOICE_PLAY {turn_id} {len(pcm)}")
        self.expect("VOICE_PLAY_READY")
        for pos in range(0, len(pcm), 480):
            if self.session_id != turn_id or self.session_state != "THINKING":
                raise ValueError("播放所属会话已取消")
            chunk = pcm[pos:pos + 480]
            self.send("VOICE_PCM " + base64.b64encode(chunk).decode())
            self.expect(f"VOICE_ACK {pos + len(chunk)}")
        self.send("VOICE_PLAY_END")
        self.expect(f"[INFO] VOICE_STATE id={turn_id} state=DONE", len(pcm) / 32000 + 8)
        LOG.info("PLAYBACK_CONFIRMED id=%d audio_bytes=%d", turn_id, len(pcm))

    def answer(self, pcm: bytes, epoch: int, steps: list[str]) -> bytes | None:
        """后台线程处理一条已结束的问句；不访问串口，返回播报PCM或None，API失败抛异常。"""
        question = asyncio.run(recognize(pcm, self.key))
        reply = skincare_reply(question, epoch, steps)
        if reply is None:
            return None
        LOG.info("ANSWER_FROM_DEVICE_PLAN steps=%d", len(steps))
        return synthesize(reply, self.key)

    def run(self) -> None:
        """等待App单次收音；云端在单worker执行，主线程持续读串口/续租，旧会话结果不播放。"""
        audio = bytearray()
        expected, epoch, clip_id, steps = 0, 0, 0, []
        started = 0.0
        pending: tuple[int, Future] | None = None
        executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="goose-cloud")
        LOG.info("BRIDGE_READY transport=USB mode=app_one_shot microphone=off_until_click")
        try:
            while True:
                try:
                    line = self.read()
                    # read()持续运行，30秒网络等待不会阻塞心跳，也能及时看见App取消。
                    if pending and pending[1].done():
                        turn_id, task = pending
                        pending = None
                        if self.session_id == turn_id and self.session_state == "THINKING":
                            pcm = task.result()
                            if pcm:
                                self.play(pcm, turn_id)
                            else:
                                self.send(f"VOICE_RESULT {turn_id} UNRELATED")
                        else:
                            # 消费异常但不输出其内容，不让旧回答串到下一轮。
                            try:
                                task.result()
                            except Exception:
                                pass
                            LOG.info("STALE_ANSWER_DROPPED id=%d", turn_id)
                    if expected and time.monotonic() - started > 30:
                        raise TimeoutError("录音传输超时")
                    if line.startswith("VOICE_START "):
                        fields = line.split(" ", 4)
                        expected, epoch, clip_id = int(fields[1]), int(fields[2]), int(fields[3])
                        if not 0 < expected <= MAX_RECORD_BYTES or expected % 2:
                            raise ValueError("录音长度非法")
                        steps = [bytes.fromhex(s).decode("utf-8") for s in (fields[4].split(",") if len(fields) > 4 and fields[4] else [])]
                        if len(steps) > 6 or any(len(s) > 16 for s in steps):
                            raise ValueError("计划快照非法")
                        audio.clear()
                        started = time.monotonic()
                    elif line.startswith("VOICE_DATA ") and expected:
                        audio.extend(base64.b64decode(line[11:], validate=True))
                        if len(audio) > expected:
                            raise ValueError("录音超过声明长度")
                    elif line == "VOICE_ABORT":
                        expected = 0
                        audio.clear()
                        LOG.warning("DEVICE_UPLOAD_CANCELLED")
                    elif line == "VOICE_END" and expected:
                        if len(audio) != expected:
                            raise ValueError("录音不完整")
                        expected = 0
                        if pending is not None:
                            # 一次最多一个云端任务；取消后的慢请求不会积压成无界队列。
                            self.send(f"VOICE_RESULT {clip_id} ERROR")
                            LOG.warning("CLOUD_BUSY id=%d", clip_id)
                        elif self.session_id == clip_id and self.session_state == "THINKING":
                            pending = (clip_id, executor.submit(self.answer, bytes(audio), epoch, steps))
                        audio.clear()
                except serial.SerialException:
                    raise
                except Exception as error:
                    LOG.error("VOICE_TURN_FAILED type=%s", type(error).__name__)
                    expected = 0
                    audio.clear()
                    self.send(f"VOICE_RESULT {self.session_id} ERROR")
        finally:
            executor.shutdown(wait=False, cancel_futures=True)


def main() -> None:
    """CLI入口；读取--port/--self-test/--say，无返回值，配置失败或退出时关闭串口并脱敏记录。"""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", help="可选；默认自动识别唯一Espressif设备，支持换USB插口")
    parser.add_argument("--volume", type=int, default=80, choices=range(0, 91), metavar="0..90")
    parser.add_argument("--self-test", action="store_true", help="云端合成→识别测试，不访问设备")
    parser.add_argument("--say", help="仅让设备播报指定测试文字")
    parser.add_argument("--enable-audio", "--serve", dest="enable_audio", action="store_true", help="运行App单次语音中转；启动不录音，等手机点击")
    args = parser.parse_args()
    # 常驻进程只写文件，避免无人读取工具输出管道时日志反压影响串口消费。
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s",
                        handlers=[logging.FileHandler(ROOT / "logs/goose-voice.log")])
    bridge = None
    try:
        key = project_key()
        if args.self_test:
            pcm = synthesize("今天涂什么？", key)
            text = asyncio.run(recognize(pcm, key))
            if not skincare_reply(text, 1792500000, ["测试步骤"]):
                raise ValueError("合成录音未识别为护肤问句")
            LOG.info("CLOUD_ROUNDTRIP_PASSED text=%s", text)
            return
        if not args.enable_audio:
            LOG.info("AUDIO_DISABLED explicit --enable-audio required; no microphone started")
            return
        bridge = VoiceBridge(device_port(args.port), key, args.volume)
        if args.say:
            bridge.send("VOICE_PREPARE")
            deadline = time.monotonic() + 8
            while time.monotonic() < deadline:
                bridge.read()
                if bridge.session_state == "THINKING":
                    break
            else:
                raise TimeoutError("扬声器未就绪")
            # 测试播报同样保持主机心跳；不打开麦克风。
            with ThreadPoolExecutor(max_workers=1) as pool:
                future = pool.submit(synthesize, args.say, key)
                while not future.done():
                    bridge.read()
                bridge.play(future.result(), bridge.session_id)
        else:
            bridge.run()
    except KeyboardInterrupt:
        LOG.info("BRIDGE_STOP requested")
    except Exception as error:
        LOG.error("BRIDGE_FAILED type=%s", type(error).__name__)
        raise SystemExit(1) from None
    finally:
        if bridge:
            if bridge.link.is_open:
                bridge.send("VOICE_OFF")
            bridge.link.close()


if __name__ == "__main__":
    main()
