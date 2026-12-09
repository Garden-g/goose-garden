"""准备/发送四任务Codex快照；默认仅dry-run，显式--watch/--once才连接蓝牙，不刷固件。"""
from __future__ import annotations

import argparse
from contextlib import nullcontext, asynccontextmanager
import asyncio
import json
import logging
import math
import secrets
import struct
import sys
import time
import unicodedata
import urllib.request
import uuid
from pathlib import Path
from typing import Any, Awaitable, AsyncIterator

ROOT = Path(__file__).resolve().parents[1]
LOG = logging.getLogger('goose.codex.sync')
SERVICE = 'f06c0001-8f8c-4b98-a1d0-0d8a33ef00a1'
RX = 'f06c0004-8f8c-4b98-a1d0-0d8a33ef00a1'
ACK = 'f06c0005-8f8c-4b98-a1d0-0d8a33ef00a1'
PHONE_REQUEST = 'f06c0006-8f8c-4b98-a1d0-0d8a33ef00a1'
SOURCE = 'http://127.0.0.1:8765/api/codex/status'
MAX_BYTES = 585
IO_TIMEOUT = 3.0
CONNECT_TIMEOUT = 15.0
DISCONNECT_TIMEOUT = 4.0
FRAME_TIMEOUT = 12.0


def checksum(data: bytes) -> int:
    """data为原始bytes；返回与固件一致的32位FNV-1a，无异常/外部副作用。"""
    value = 2166136261
    for byte in data:
        value = ((value ^ byte) * 16777619) & 0xffffffff
    return value


def compact_text(value: str, chars: int, byte_limit: int) -> bytes:
    """清理并截短UTF8；value为文本、chars/byte_limit为上限；返回非空bytes，错误类型抛ValueError。"""
    if not isinstance(value, str):
        raise ValueError('Invalid task text')
    cleaned = ''.join(' ' if c.isspace() else c for c in value if not unicodedata.category(c).startswith('C') or c.isspace()).strip()
    cleaned = cleaned[:chars] or '—'
    while len(cleaned.encode('utf-8')) > byte_limit:
        cleaned = cleaned[:-1]
    return cleaned.encode('utf-8')


def encode_snapshot(data: dict[str, Any], now: float | None = None, project_chars: int = 48) -> bytes:
    """校验真实API快照并编码为<=585字节；now为测试时钟秒，坏结构/旧快照抛ValueError，不触碰蓝牙。"""
    now = time.time() if now is None else now
    stamp = data.get('generated_at')
    if (data.get('schema') != 1 or data.get('status') not in {'online', 'offline'}
            or not isinstance(stamp, (float, int)) or not math.isfinite(stamp) or abs(now-stamp) > 8):
        raise ValueError('Codex source stale or unsupported')
    tasks, total = data.get('tasks'), data.get('total')
    if (not isinstance(tasks, list) or len(tasks) > 4 or not isinstance(total, int)
            or not 0 <= total <= 65535 or total < len(tasks)):
        raise ValueError('Invalid task count')
    online = data['status'] == 'online'
    if not online:
        tasks, total = [], 0
    event=data.get('peck_sequence')
    if event is not None and (type(event) is not int or not 0<=event<=0xffffffff):raise ValueError('Invalid peck sequence')
    payload = bytearray(struct.pack('<BBHBI', 2 if event is not None else 1, int(online), total, len(tasks), int(now)))
    if event is not None:payload.extend(struct.pack('<I',event))
    seen = set()
    for task in tasks:
        try:
            identity = uuid.UUID(task['id']).bytes
            state = {'running': 1, 'review': 2, 'waiting': 3, 'followup': 4, 'overdue': 5}[task['state']]
            changed = task['changed_at']
            if not isinstance(changed, (int, float)) or not math.isfinite(changed) or not 0 <= changed <= now+8:
                raise ValueError('Invalid state timestamp')
            title = compact_text(task['title'], 24, 72)
            project = compact_text(task['project'], project_chars, 48)
        except (KeyError, TypeError, AttributeError) as error:
            raise ValueError('Invalid task metadata') from error
        if identity in seen:
            raise ValueError('Duplicate task identity')
        seen.add(identity)
        payload.extend(identity + struct.pack('<BIBB', state, int(changed), len(title), len(project)) + title + project)
    if len(payload) > MAX_BYTES:
        raise ValueError('Frame too large')
    return bytes(payload)


def packets(data: bytes, sequence: int, bridge: bool = False) -> list[tuple[bytes, int, str]]:
    """data为帧、sequence为非零uint32事务号；返回(<=20字节分片,预期偏移,回执状态)，越界抛ValueError。"""
    if not (1 if bridge else 9) <= len(data) <= (2048 if bridge else MAX_BYTES) or not 1 <= sequence <= 0xffffffff:
        raise ValueError('Invalid transfer')
    result = [(struct.pack('<BIHI', 1, sequence, len(data), checksum(data)), 0, 'OPEN')]
    for offset in range(0, len(data), 13):
        chunk = data[offset:offset+13]
        result.append((struct.pack('<BIH', 2, sequence, offset) + chunk, offset+len(chunk), 'OPEN'))
    result.append((struct.pack('<BI', 3, sequence), 0, 'DONE'))
    if bridge:result=[(bytes([packet[0]+15])+packet[1:],offset,status) for packet,offset,status in result]
    return result


def fetch_frame(project_chars: int = 48) -> bytes:
    """从固定本机API读取新快照；无参数，返回二进制帧；失败转成明确离线帧并记录异常类型。"""
    try:
        with urllib.request.build_opener(urllib.request.ProxyHandler({})).open(SOURCE, timeout=2) as response:
            raw = response.read(16385)
        if len(raw) > 16384:
            raise ValueError('Oversized source snapshot')
        return encode_snapshot(json.loads(raw), project_chars=project_chars)
    except Exception as error:
        LOG.warning('SOURCE_OFFLINE type=%s', type(error).__name__)
        return encode_snapshot({'schema':1,'status':'offline','generated_at':time.time(),'tasks':[],'total':0})


async def ble_call(operation: Awaitable[Any], step: str, timeout: float = IO_TIMEOUT) -> Any:
    """限时等待BLE操作；operation为协程、step为日志阶段、timeout为秒；返回操作结果，超时抛TimeoutError。"""
    try:
        # Python3.11结构化超时不会在“收到ACK同时取消”的竞争下吞掉外层取消。
        async with asyncio.timeout(timeout):
            return await operation
    except TimeoutError as error:
        LOG.warning('BLE_OPERATION_TIMEOUT step=%s', step)
        raise TimeoutError('BLE '+step+' timed out') from error


@asynccontextmanager
async def bounded_connection(client: Any) -> AsyncIterator[Any]:
    """client为Bleak上下文；连接/断开都有限时，失败也清理部分连接，异常上抛触发原退避重连。"""
    try:
        connected = await ble_call(client.__aenter__(), 'connect', CONNECT_TIMEOUT)
        yield connected
    finally:
        # CoreBluetooth断开本身也依赖系统回调，不能让清理过程卡住下一次重连。
        try:
            await ble_call(client.__aexit__(None, None, None), 'disconnect', DISCONNECT_TIMEOUT)
        except Exception as error:
            LOG.warning('BLE_CLEANUP_FAILED type=%s', type(error).__name__)


async def send_frame(client: Any, data: bytes, sequence: int, bridge: bool = False) -> None:
    """串行分片并确认设备主循环已处理；client为Bleak客户端；超时/负回执抛异常，不改护肤计划。"""
    for packet, offset, status in packets(data, sequence, bridge):
        await ble_call(client.write_gatt_char(RX, packet, response=True), 'write', IO_TIMEOUT)
        deadline = asyncio.get_running_loop().time()+2
        while True:
            reply = bytes(await ble_call(client.read_gatt_char(ACK), 'read', IO_TIMEOUT)).decode('ascii').split('|')
            if len(reply) != 5 or reply[0] != 'GC1':
                raise ValueError('Unsupported Codex acknowledgement')
            if reply[1] == str(sequence):
                if reply[3].startswith('ERR'):
                    raise ValueError('Device rejected Codex frame: '+reply[3])
                if reply[2] == str(offset) and reply[3] == status:
                    if status == 'DONE' and reply[4] != str(checksum(data)):
                        raise ValueError('Device checksum mismatch')
                    break
            if asyncio.get_running_loop().time() >= deadline:
                raise TimeoutError('Codex acknowledgement timed out')
            await asyncio.sleep(.02)


async def wait_for_update(wake: asyncio.Event | None, timeout: float) -> bool:
    """等待新的任务状态，或在规定时间后继续发送心跳。"""
    if wake is None:
        await asyncio.sleep(timeout)
        return False
    try:
        await asyncio.wait_for(wake.wait(), timeout)
    except TimeoutError:
        return False
    return True


async def run(args: argparse.Namespace) -> None:
    """按显式CLI模式工作；默认只编码不连BLE，args为解析参数，失败抛异常供入口记日志。"""
    if not args.scan and not args.once and not args.watch:
        frame = await asyncio.to_thread(fetch_frame, getattr(args, 'project_chars', 48))
        report = {'mode':'dry-run','online':bool(frame[1]),'tasks':frame[4],
                  'bytes':len(frame),'chunks':len(packets(frame,1)),'hash':checksum(frame)}
        if args.output:
            args.output.write_bytes(frame)
        print(json.dumps(report, ensure_ascii=False))
        LOG.info('DRY_RUN bytes=%d tasks=%d online=%d',len(frame),frame[4],frame[1])
        return
    # 仅真实传输/扫描才加载蓝牙库；运行单元测试和默认dry-run不可能意外操作蓝牙。
    from bleak import BleakClient, BleakScanner
    if args.scan:
        devices = await BleakScanner.discover(timeout=5, service_uuids=[SERVICE], return_adv=True)
        for device, advertisement in devices.values():
            if SERVICE in [u.lower() for u in advertisement.service_uuids]:
                print(f'{device.address}  {advertisement.local_name or "GooseGarden"}')
        return
    if not args.device:
        raise ValueError('Use --scan and choose --device explicitly')
    # CLI asyncio不经过Cocoa应用事件循环；定期释放CoreBluetooth临时对象，避免原生RSS积累。
    if sys.platform == 'darwin':
        from objc import autorelease_pool
    else:
        autorelease_pool = nullcontext
    delay = 2
    while True:
        try:
            async with bounded_connection(BleakClient(args.device, timeout=10)) as client:
                if client.services.get_characteristic(RX) is None or client.services.get_characteristic(ACK) is None:
                    raise ValueError('Firmware lacks Codex channel; no writes performed')
                capability = bytes(await ble_call(client.read_gatt_char(ACK), 'read', IO_TIMEOUT))
                if not capability.startswith(b'GC1|'):
                    raise ValueError('Unsupported Codex channel')
                LOG.info('BLE_CODEX_CONNECTED')
                delay = 2
                last_commit = time.time()
                phone_cache=None
                phone_supported=getattr(args,'codex_control',None) is not None and client.services.get_characteristic(PHONE_REQUEST) is not None
                wake = getattr(args, 'wake', None)
                while client.is_connected:
                    if time.time() - last_commit > 20:
                        # 睡眠导致的墙钟间隙：丢弃旧连接/服务句柄，不相信系统残留的is_connected。
                        LOG.warning('BLE_RESUME_GAP_RECONNECT')
                        raise ConnectionError('BLE heartbeat interrupted by sleep or stall')
                    with autorelease_pool():
                        phone_result=None
                        if phone_supported:
                            request=bytes(await ble_call(client.read_gatt_char(PHONE_REQUEST),'phone request')).decode('ascii')
                            parts=request.split('|')
                            if len(parts)==4 and parts[0]=='GQ1' and parts[1].isdigit() and 0<int(parts[1])<=0xffffffff:
                                if phone_cache is None or phone_cache[0]!=request:
                                    try:
                                        if parts[2] not in {'list','ignore'}:raise ValueError('Invalid phone action')
                                        result=await asyncio.to_thread(args.codex_control,parts[2],parts[3])
                                    except PermissionError:
                                        result={'ok':False,'error':'正在运行、等你回答和待查看的对话不能撤下，请刷新状态'}
                                    except Exception as error:
                                        LOG.warning('CODEX_PHONE_FAILED type=%s',type(error).__name__)
                                        result={'ok':False,'error':'Macbook 暂未完成，请刷新后重试'}
                                    raw=json.dumps(result,ensure_ascii=False,separators=(',',':')).encode()
                                    if len(raw)>2048:raw=b'{"ok":false,"error":"Catalog page too large"}'
                                    phone_cache=(request,int(parts[1]),raw)
                                phone_result=phone_cache
                        if wake is not None:
                            wake.clear()
                        frame = await asyncio.to_thread(fetch_frame, getattr(args, 'project_chars', 48))
                        await ble_call(send_frame(client, frame, secrets.randbelow(0xffffffff)+1), 'frame', FRAME_TIMEOUT)
                        last_commit = time.time()
                        # 必须先确认新四槽已落到板端，才提交手机的操作成功结果。
                        if phone_result:
                            await ble_call(send_frame(client,phone_result[2],phone_result[1],bridge=True),'phone result',FRAME_TIMEOUT)
                            LOG.info('CODEX_PHONE_COMMITTED bytes=%d',len(phone_result[2]))
                        # 仅记录状态码，不打印任务名/正文；用于核对实机已接收新状态。
                        states, offset = [], 13 if frame[0]==2 else 9
                        for _ in range(frame[4]):
                            states.append(frame[offset+16])
                            offset += 23 + frame[offset+21] + frame[offset+22]
                        LOG.info('BLE_CODEX_COMMITTED bytes=%d tasks=%d online=%d states=%s',len(frame),frame[4],frame[1],states)
                        if args.once:
                            return
                        # 状态变化立即发送。空闲时保留五秒心跳，板端TTL为20秒。
                        if phone_supported:
                            # 有手机操作时半秒内进入现有循环；仅读一个小特征值，不额外推送整屏。
                            for _ in range(10):
                                if await wait_for_update(wake, .5):
                                    break
                                waiting=bytes(await ble_call(client.read_gatt_char(PHONE_REQUEST),'phone pending'))
                                if waiting!=b'GQ1|0':break
                        else:
                            await wait_for_update(wake, 5)
        except asyncio.CancelledError:
            raise
        except Exception as error:
            LOG.warning('BLE_CODEX_RETRY type=%s',type(error).__name__)
            if args.once:
                raise
        await asyncio.sleep(delay)
        delay = min(delay*2,30)


def main() -> None:
    """CLI入口；无参数/返回值，默认不连接硬件，运行状态写项目日志，Ctrl-C停止自有连接。"""
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument('--dry-run', action='store_true')
    mode.add_argument('--scan', action='store_true')
    mode.add_argument('--once', action='store_true')
    mode.add_argument('--watch', action='store_true')
    parser.add_argument('--device', help='扫描返回的准确设备ID；macOS通常是UUID，不是MAC地址')
    parser.add_argument('--output', type=Path, help='仅dry-run写二进制文件，供离线跨语言验证')
    parser.add_argument('--project-chars', type=int, choices=(16,48), default=16, help='旧板16；新版排版固件刷入后可选48')
    args = parser.parse_args()
    (ROOT/'logs').mkdir(exist_ok=True)
    logging.basicConfig(level=logging.INFO,format='%(asctime)s %(levelname)s %(message)s',
        handlers=[logging.FileHandler(ROOT/'logs/goose-codex-sync.log'),logging.StreamHandler()])
    LOG.info('CODEX_SYNC_START mode=%s','watch' if args.watch else 'once' if args.once else 'scan' if args.scan else 'dry-run')
    try:
        asyncio.run(run(args))
    except KeyboardInterrupt:
        LOG.info('CODEX_SYNC_STOPPED')


if __name__ == '__main__':
    main()
