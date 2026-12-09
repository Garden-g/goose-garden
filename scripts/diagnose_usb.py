"""USB停收现场诊断：不开麦、不读密钥，经BLE读取硬件状态，结束后可用python -i保留串口。"""
from __future__ import annotations
import asyncio
import logging
import time
from goose_voice import VoiceBridge, device_port
from test_goose_ble import SERVICE, TX, Protocol, BleakClient, BleakScanner

LOG = logging.getLogger('usb.diagnostic')
bridge: VoiceBridge | None = None


async def diagnose() -> None:
    """保留USB描述符并检查150秒，失联时由BLE抓取USB状态；失败抛异常，不自动重置设备。"""
    global bridge
    bridge = VoiceBridge(device_port(None), '')
    running = True
    last_rx = time.monotonic()
    count = 0

    async def pump() -> None:
        """唯一USB消费者，只统计回执，异常输出类型后重抛，不记录音频或密钥。"""
        nonlocal last_rx, count
        try:
            while running:
                line = bridge.read()
                if line:
                    last_rx = time.monotonic()
                if 'VOICE_STATUS ready=' in line:
                    count += 1
                await asyncio.sleep(.001)
        except Exception as error:
            LOG.error('PUMP_FAILED type=%s', type(error).__name__)
            raise

    task = asyncio.create_task(pump())
    began = time.monotonic()
    try:
        d = await BleakScanner.find_device_by_filter(lambda _d, a: SERVICE in a.service_uuids,
                                                    timeout=12, service_uuids=[SERVICE])
        assert d
        async with BleakClient(d) as client:
            p = Protocol(client)
            await client.start_notify(TX, p.notification)
            while time.monotonic() - began < 150:
                await asyncio.sleep(2)
                health = await p.command('Q')
                LOG.info('USB_HEALTH elapsed=%.1f replies=%s rx_age=%.2f fields=%s',
                         time.monotonic()-began, count, time.monotonic()-last_rx, health)
                if task.done():
                    task.result()
                # 桥接在6秒无回执时重开USB会话；留恢复窗口，超过12秒才判失败。
                if time.monotonic()-last_rx > 12:
                    LOG.error('STALL_CAPTURED fields=%s', health)
                    break
            else:
                LOG.info('IDLE_CHECK_PASS replies=%s', count)
        running = False
        await task
        # 暂不关闭串口；交互式入口保留bridge，进一步探测不会因为重开串口丢失现场。
        LOG.info('PORT_PRESERVED ready_for_manual_probe')
    finally:
        running = False
        if not task.done():
            task.cancel()


if __name__ == '__main__':
    logging.basicConfig(level=logging.INFO, format='%(asctime)s %(message)s',
                        handlers=[logging.FileHandler('logs/usb-register-diagnostic.log')])
    asyncio.run(diagnose())
