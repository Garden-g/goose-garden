"""上传已编译的大鹅固件并同步当前时间；默认只检查文件，显式 --flash 才操作设备。"""
from __future__ import annotations

import argparse
import hashlib
import logging
from pathlib import Path
import subprocess
import time

ROOT = Path(__file__).resolve().parents[1]
FQBN = "esp32:esp32:esp32s3:USBMode=default,CDCOnBoot=cdc,FlashSize=16M,PSRAM=opi,PartitionScheme=app3M_fat9M_16MB"


def sync_clock(port: str) -> None:
    """向指定串口发送当前 UTC 秒并核对回执；返回 None，串口失败或无回执时抛出异常。"""
    import serial
    connection = serial.Serial()
    connection.port, connection.baudrate, connection.timeout = port, 115200, 0.5
    connection.dtr = True
    connection.rts = True
    connection.open()
    try:
        deadline = time.monotonic() + 15
        next_send = 0.0
        while time.monotonic() < deadline:
            # 可能比固件启动早打开串口，周期重试校时，收到成功回执立即结束。
            if time.monotonic() >= next_send:
                connection.write(f"TIME {int(time.time())}\n".encode())
                connection.flush()
                next_send = time.monotonic() + 2
            line = connection.readline().decode(errors="replace").strip()
            if line:
                logging.info("SERIAL %s", line)
                if "TIME_SYNC epoch=" in line:
                    return
        raise TimeoutError("Firmware did not acknowledge clock sync")
    finally:
        connection.close()


def main() -> None:
    """检查或上传固件；参数由 argparse 读取，无返回值，下载/写入/校时错误会抛出。"""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--flash", action="store_true", help="显式执行刷写并重启设备")
    parser.add_argument("--port", help="已核实的开发板串口；刷写时必须明确指定")
    parser.add_argument("--build-dir", type=Path, default=ROOT / "build/goose_garden", help="已编译产物目录")
    parser.add_argument("--expected-sha256", help="可选：刷写前核验镜像，避免误刷旧版")
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s",
                        handlers=[logging.FileHandler(ROOT / "logs/upload-goose.log"), logging.StreamHandler()])
    build_dir = args.build_dir.resolve()
    binary = build_dir / "goose_garden.ino.bin"
    data = binary.read_bytes()
    digest = hashlib.sha256(data).hexdigest()
    if args.expected_sha256 and digest != args.expected_sha256:
        raise ValueError("Firmware hash mismatch; no device operation performed")
    logging.info("READY bytes=%d sha256=%s", len(data), digest)
    if not args.flash:
        logging.info("PREPARED ONLY: no serial access, no reset, no upload")
        return
    if not args.port:
        raise ValueError("Specify the verified device port before flashing")
    logging.info("FLASH START port=%s build=%s", args.port, build_dir)
    command = [str(ROOT / ".tools/bin/arduino-cli"), "upload", "--config-dir", str(ROOT / ".tools/arduino-config"),
               "--fqbn", FQBN, "--port", args.port, "--input-dir", str(build_dir),
               str(ROOT / "firmware/goose_garden")]
    with (ROOT / "logs/flash-goose-garden.log").open("w") as log:
        subprocess.run(command, cwd=ROOT, stdout=log, stderr=subprocess.STDOUT, check=True)
    logging.info("FLASH END; syncing clock")
    # HWCDC切到USB-OTG后系统可能分配新端口；只接受唯一Espressif设备，避免给别的板子发指令。
    from serial.tools import list_ports
    candidates = [p.device for p in list_ports.comports() if (p.vid, p.pid) == (0x303A, 0x1001)]
    if args.port not in candidates and len(candidates) == 1:
        logging.info("USB PORT CHANGED port=%s", candidates[0])
        sync_clock(candidates[0])
    else:
        sync_clock(args.port)
    logging.info("CLOCK SYNC END; physical appearance still requires user verification")


if __name__ == "__main__":
    main()
