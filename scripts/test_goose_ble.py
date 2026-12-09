"""用电脑实测真实 BLE 协议；临时测试计划结束会恢复设备原计划，不代替安卓真机验收。"""
from __future__ import annotations
import asyncio
import logging
from pathlib import Path
from bleak import BleakScanner, BleakClient

SERVICE = 'f06c0001-8f8c-4b98-a1d0-0d8a33ef00a1'
RX = 'f06c0002-8f8c-4b98-a1d0-0d8a33ef00a1'
TX = 'f06c0003-8f8c-4b98-a1d0-0d8a33ef00a1'
ROOT = Path(__file__).resolve().parents[1]


def checksum(data: bytes) -> int:
    """计算与固件一致的 FNV-1a；参数为 bytes，返回 uint32，不抛预期异常。"""
    value = 2166136261
    for byte in data:
        value = ((value ^ byte) * 16777619) & 0xffffffff
    return value


class Protocol:
    """BLE 分片请求/回执测试客户端，所有请求严格串行。"""
    def __init__(self, client: BleakClient) -> None:
        """保存客户端并初始化响应缓冲；不建立连接，无异常。"""
        self.client, self.buffer, self.number = client, bytearray(), 0
        self.pending: dict[str, asyncio.Future[list[str]]] = {}

    def notification(self, _sender: object, value: bytearray) -> None:
        """组装通知并完成对应 Future；断片保留到下一条通知，无返回值。"""
        self.buffer.extend(value)
        while b'\n' in self.buffer:
            line, _, self.buffer = self.buffer.partition(b'\n')
            parts = line.decode('ascii').split('|')
            future = self.pending.pop(parts[1], None) if len(parts) >= 4 else None
            if future is not None and not future.done():
                future.set_result(parts[2:])

    async def command(self, command: str, expect_error: bool = False) -> list[str]:
        """发送命令并验证回执；超时或状态不符抛异常，返回业务字段。"""
        self.number += 1
        op, _, args = command.partition('|')
        key = str(self.number)
        future = asyncio.get_running_loop().create_future()
        self.pending[key] = future
        data = f'{op}|{key}{"|" + args if args else ""}\n'.encode('ascii')
        # 故意使用最小MTU分包，覆盖手机未协商大MTU的情况。
        for start in range(0, len(data), 20):
            await self.client.write_gatt_char(RX, data[start:start + 20], response=True)
        reply = await asyncio.wait_for(future, timeout=12)
        assert (reply[0] == 'ERR') if expect_error else (reply[0] == 'OK'), reply
        return reply[1:]

    async def read_plan(self, size: int) -> bytes:
        """回读指定字节数；偏移/空块错误抛 AssertionError，返回 bytes。"""
        data = bytearray()
        while len(data) < size:
            reply = await self.command(f'G|{len(data)}')
            assert reply[0] == 'PLAN' and int(reply[1]) == len(data)
            chunk = bytes.fromhex(reply[2])
            assert chunk
            data.extend(chunk)
        assert len(data) == size
        return bytes(data)

    async def write_plan(self, data: bytes) -> None:
        """事务写入并逐字节回读；失败抛异常，不记录产品名称。"""
        await self.command(f'B|{len(data)}|{checksum(data)}')
        for start in range(0, len(data), 80):
            end = min(start + 80, len(data))
            reply = await self.command(f'D|{start}|{data[start:end].hex()}')
            assert reply == ['DATA', str(end)]
        reply = await self.command('C')
        assert reply == ['SAVED', str(checksum(data))]
        assert await self.read_plan(len(data)) == data


async def main() -> None:
    """实测握手、坏事务、动作和保存回读；尽可能恢复原计划，硬件错误抛异常并留日志。"""
    logging.basicConfig(level=logging.INFO, format='%(asctime)s %(message)s', handlers=[logging.FileHandler(ROOT / 'logs/ble-hardware-test.log'), logging.StreamHandler()])
    logging.info('BLE scan start')
    device = await BleakScanner.find_device_by_filter(lambda _d, ad: SERVICE in ad.service_uuids, timeout=15, service_uuids=[SERVICE])
    if device is None:
        raise RuntimeError('GooseGarden BLE peripheral not found')
    async with BleakClient(device) as client:
        protocol = Protocol(client)
        await client.start_notify(TX, protocol.notification)
        hello = await protocol.command('H')
        assert hello[:2] == ['HELLO', '1']
        size = int(hello[5]); original = await protocol.read_plan(size) if size else None
        logging.info('HELLO protocol=1 battery=%s saved_bytes=%d', hello[2], size)
        # 在首次配置时建立已明确标识为初始值的原示例周计划，供用户安装后编辑。
        sample = bytearray([1])
        for _day in range(7):
            sample.append(3)
            for name in ['优色林', 'A醇', 'PM乳']:
                encoded = name.encode('utf-8'); sample.append(len(encoded)); sample.extend(encoded)
        baseline = original if original is not None else bytes(sample)
        await protocol.write_plan(baseline)
        logging.info('PLAN write and exact readback PASS bytes=%d', len(baseline))
        # 真实 BLE 覆盖最大包/空计划，测试后无论成功失败都尝试恢复基线。
        try:
            maximum = bytearray([1])
            for _day in range(7):
                maximum.append(6)
                for _step in range(6):
                    name = ('鹅' * 16).encode('utf-8'); maximum.append(len(name)); maximum.extend(name)
            await protocol.write_plan(bytes(maximum))
            await protocol.write_plan(bytes([1, 0, 0, 0, 0, 0, 0, 0]))
            invalid = bytes([2, 0, 0, 0, 0, 0, 0, 0])
            await protocol.command(f'B|8|{checksum(invalid)}')
            await protocol.command(f'D|0|{invalid.hex()}')
            await protocol.command('C', expect_error=True)
            assert await protocol.read_plan(8) == bytes([1, 0, 0, 0, 0, 0, 0, 0])
            logging.info('MAXIMUM 2066-byte plan, empty week, invalid semantic plan PASS')
        finally:
            await protocol.write_plan(baseline)
            logging.info('Baseline plan restored and verified')
        # 校验失败及越序数据必须拒绝，并保持已提交计划不变。
        await protocol.command(f'B|8|0')
        await protocol.command('D|1|00', expect_error=True)
        await protocol.command('D|0|0100000000000000')
        await protocol.command('C', expect_error=True)
        assert await protocol.read_plan(len(baseline)) == baseline
        logging.info('BAD hash and wrong offset preserve plan PASS')
        for action in ['wing', 'bow', 'walk', 'idle']:
            assert await protocol.command(f'A|{action}') == ['ACTION']
        await protocol.command('A|bad', expect_error=True)
        logging.info('PET fixed commands and invalid action PASS')
        # 未提交事务掉线后，重新连接仍应回到上次完整计划。
        await protocol.command('B|8|0')
        await protocol.command('D|0|01')
    await asyncio.sleep(1)
    async with BleakClient(device) as client:
        protocol = Protocol(client); await client.start_notify(TX, protocol.notification)
        assert await protocol.read_plan(len(baseline)) == baseline
        await protocol.command('C', expect_error=True)
        logging.info('RECONNECT incomplete transaction discarded, saved plan retained PASS')
    logging.info('BLE HARDWARE TEST PASS; Android phone not tested')


if __name__ == '__main__':
    asyncio.run(main())
