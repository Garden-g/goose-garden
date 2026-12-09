"""USB上传实机故障验证：静音数据、不初始化麦克风、不读Key、不调用云端。"""
from __future__ import annotations
import base64
import logging
import re
import time
import serial
from serial.tools import list_ports

LOG = logging.getLogger("transport.test")


def read_line(link: serial.Serial, deadline: float) -> str:
    """从link读取完整ASCII行，deadline是单调时钟秒；返回行，超时/坏行抛异常，不记录音频。"""
    line = bytearray()
    while time.monotonic() < deadline:
        line.extend(link.read_until(b"\n", 1024))
        if len(line) > 1024:
            raise ValueError("USB行超长")
        if line.endswith(b"\n"):
            return line.decode("ascii", errors="strict").strip()
    raise TimeoutError("USB读取超时")


def status(link: serial.Serial) -> dict[str, int]:
    """查询当前帧、上传阶段和音频开关；返回整数字典，缺少回执抛TimeoutError。"""
    link.write(b"VOICE_STATUS\n")
    deadline = time.monotonic() + 5
    while time.monotonic() < deadline:
        line = read_line(link, deadline)
        if line.startswith("[INFO] VOICE_STATUS ready="):
            return {key: int(value) for key, value in re.findall(r"(\w+)=(\d+)", line)}
    raise TimeoutError("状态查询无响应")


def receive_clip(link: serial.Serial) -> tuple[bytes, bool]:
    """接收一次静音诊断上传；返回音频/是否取消，长度与base64错误抛异常，不上传外网。"""
    deadline = time.monotonic() + 30
    expected = 0
    data = bytearray()
    heartbeat = 0.0
    while time.monotonic() < deadline:
        if time.monotonic()-heartbeat>2:
            link.write(b"VOICE_HOST\n")
            heartbeat=time.monotonic()
        line = read_line(link, deadline)
        if line.startswith("VOICE_START "):
            expected = int(line.split()[1])
        elif line.startswith("VOICE_DATA "):
            data.extend(base64.b64decode(line[11:], validate=True))
        elif line == "VOICE_END":
            assert len(data) == expected
            return bytes(data), False
        elif line == "VOICE_ABORT":
            return bytes(data), True
    raise TimeoutError("上传未结束")


def main() -> None:
    """依次验证串口不读、断心跳、最大包恢复与停止；无参数返回，失败抛异常并保留日志。"""
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(message)s",
                        handlers=[logging.FileHandler("logs/voice-transport-test.log"), logging.StreamHandler()])
    ports = [p.device for p in list_ports.comports() if (p.vid,p.pid)==(0x303a,0x1001)]
    assert len(ports) == 1
    link = serial.Serial();link.port=ports[0];link.baudrate=115200;link.timeout=.1;link.write_timeout=2;link.dtr=link.rts=True
    link.open()
    try:
        # 不依赖刚好读到开机日志；上传工具可能已经消费日志，直接查询可验证实际状态。
        baseline=status(link)
        assert baseline["ready"]==baseline["enabled"]==0
        # 故意不读取USB，最大静音传输应自行停止，UI帧仍持续推进。
        link.write(b"VOICE_HOST\nVOICE_DIAG_TX 224000\n")
        time.sleep(9)
        after=status(link)
        assert after["frame"]-baseline["frame"]>=15,(baseline,after)
        assert after["upload"]==0 and after["ready"]==after["enabled"]==0,after
        LOG.info("BACKPRESSURE PASS frame_delta=%s upload=idle audio=not_initialized",after["frame"]-baseline["frame"])
        # 背压取消后，能够重新完成最大音频字节回读；中间正常动画刷新仍发生。
        link.write(b"VOICE_HOST\nVOICE_DIAG_TX 224000\n")
        pcm,cancelled=receive_clip(link)
        assert not cancelled and len(pcm)==224000 and not any(pcm)
        recovered=status(link)
        assert recovered["frame"]>after["frame"]
        LOG.info("MAXIMUM_RETRY PASS bytes=%s frame_delta=%s",len(pcm),recovered["frame"]-after["frame"])
        # 传输中立即关闭，应丢弃剩余数据并保持主循环响应。
        link.write(b"VOICE_HOST\nVOICE_DIAG_TX 224000\nVOICE_OFF\n")
        stopped=status(link)
        assert stopped["upload"]==stopped["enabled"]==0
        LOG.info("EXPLICIT_OFF PASS frame=%s audio=not_initialized",stopped["frame"])
    finally:
        link.write(b"VOICE_OFF\n");link.close()


if __name__ == "__main__":
    main()
