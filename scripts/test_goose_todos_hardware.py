"""真实BLE待办事务测试；独占手机通道，测试后恢复原始清单，不操作Codex/护肤/音频。"""
from __future__ import annotations
import asyncio
import logging
from pathlib import Path
from test_goose_ble import BleakClient, Protocol, TX, checksum
ROOT=Path(__file__).resolve().parents[1]
DEVICE='8C661B6D-10B4-3FB5-13FD-9CABB06E09C5'


def encode(names: list[str]) -> bytes:
    """编码测试清单；参数为未完成名称数组，返回版本1字节帧，非法UTF8由编码器抛异常。"""
    data=bytearray([1,len(names)])
    for name in names:
        value=name.encode();data.extend(len(value).to_bytes(2,'little'));data.extend(value)
    return bytes(data)


async def read(p: Protocol) -> bytes:
    """读取元数据及全部分片；p为已连接客户端，返回核验偏移/长度/hash后的完整数据。"""
    meta=await p.command('O|meta');assert meta[:2]==['TODO','1']
    length=int(meta[2]);data=bytearray()
    while len(data)<length:
        reply=await p.command(f'O|read|{len(data)}');assert reply[:2]==['TODO_BYTES',str(len(data))]
        part=bytes.fromhex(reply[2]);assert part;data.extend(part)
    assert len(data)==length and checksum(data)==int(meta[3]);return bytes(data)


async def write(p: Protocol,data: bytes) -> None:
    """原子写入并逐字节回读；p/data为连接与快照，失败抛异常且由main恢复原始数据。"""
    assert await p.command(f'O|begin|{len(data)}|{checksum(data)}')==['TODO_BEGIN']
    for at in range(0,len(data),80):
        end=min(at+80,len(data));assert await p.command(f'O|data|{at}|{data[at:end].hex()}')==['TODO_DATA',str(end)]
    assert await p.command('O|commit')==['TODO_SAVED',str(checksum(data))]
    assert await read(p)==data


async def main() -> None:
    """测试新增/改名/完成/坏包/断线，finally恢复原帧；独占通道前应退出手机App，失败保留恢复文件。"""
    logging.basicConfig(level=logging.INFO,format='%(asctime)s %(message)s',handlers=[logging.FileHandler(ROOT/'logs/test-goose-todos-hardware.log'),logging.StreamHandler()])
    original=None;renamed=encode(['蓝牙待办改名测试'])
    try:
        async with BleakClient(DEVICE,timeout=15) as client:
            p=Protocol(client);await client.start_notify(TX,p.notification)
            original=await read(p);(ROOT/'build/goose-todo-hardware-baseline.bin').write_bytes(original)
            await write(p,encode(['蓝牙待办测试']));logging.info('PASS real BLE add + persisted readback')
            await write(p,renamed);logging.info('PASS real BLE rename')
            await write(p,encode([]));logging.info('PASS real BLE complete all clears screen data')
            await write(p,renamed)
            empty=encode([])
            await p.command(f'O|begin|{len(empty)}|{checksum(empty)^1}')
            await p.command(f'O|data|0|{empty.hex()}')
            assert await p.command('O|commit',expect_error=True)==['TODO_INVALID']
            assert await read(p)==renamed;logging.info('PASS bad checksum preserves last list')
            await p.command(f'O|begin|{len(renamed)}|{checksum(renamed)}')
            await p.command(f'O|data|0|{renamed[:4].hex()}')
        async with BleakClient(DEVICE,timeout=15) as client:
            p=Protocol(client);await client.start_notify(TX,p.notification)
            assert await read(p)==renamed;logging.info('PASS disconnect mid-transfer preserves committed list')
    finally:
        if original is not None:
            async with BleakClient(DEVICE,timeout=15) as client:
                p=Protocol(client);await client.start_notify(TX,p.notification)
                await write(p,original);logging.info('ORIGINAL_TODOS_RESTORED count=%d',original[1])
    logging.info('PASS actual BLE todo transactions; Android UI acceptance is separate')

if __name__=='__main__':asyncio.run(main())
