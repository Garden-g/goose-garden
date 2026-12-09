"""实机单次语音生命周期验证：本地收音/取消/断主机；不读密钥、不调用云端。"""
from __future__ import annotations
import asyncio
import json
import logging
from pathlib import Path
import re
import time
import serial
from serial.tools import list_ports
from test_goose_ble import SERVICE, TX, Protocol, checksum, BleakClient, BleakScanner

LOG = logging.getLogger('voice.click.test')


async def main() -> None:
    """模拟App蓝牙点击，验证终止与UI进展、计划保留；硬件异常抛出并记录，不触发云端。"""
    logging.basicConfig(level=logging.INFO, format='%(asctime)s %(message)s',
                        handlers=[logging.FileHandler('logs/voice-click-test.log'), logging.StreamHandler()])
    ports = [p.device for p in list_ports.comports() if (p.vid,p.pid)==(0x303a,0x1001)]
    assert len(ports)==1
    link=serial.Serial();link.port=ports[0];link.baudrate=115200;link.timeout=0;link.write_timeout=1;link.dtr=link.rts=True;link.open()
    partial=bytearray();last_host=0.0;host=False;latest={};states=[]

    async def pump(seconds: float) -> None:
        """持续seconds秒读USB；可选维持租约，提取状态，不保存音频载荷，无返回值。"""
        nonlocal last_host,partial,latest
        deadline=time.monotonic()+seconds
        while time.monotonic()<deadline:
            if host and time.monotonic()-last_host>1:
                link.write(b'VOICE_HOST\n');last_host=time.monotonic()
            partial.extend(link.read(8192))
            while b'\n' in partial:
                raw,_,partial=partial.partition(b'\n');line=raw.decode(errors='replace').strip()
                if line.startswith('[INFO] VOICE_STATUS ready='):
                    latest=dict(re.findall(r'(\w+)=([\w]+)',line))
                if 'VOICE_STATE id=' in line:
                    states.append(line);LOG.info('%s',line)
            await asyncio.sleep(.01)

    async def status() -> dict[str,str]:
        """查询USB运行状态，返回键值字典；超时断言失败。"""
        nonlocal latest
        latest={};link.write(b'VOICE_STATUS\n');await pump(.5);assert latest;return latest.copy()

    try:
        await pump(1)
        baseline=await status()
        assert baseline['enabled']=='0'
        device=await BleakScanner.find_device_by_filter(lambda _d,a:SERVICE in a.service_uuids,timeout=12,service_uuids=[SERVICE])
        assert device
        async with BleakClient(device) as client:
            p=Protocol(client);await client.start_notify(TX,p.notification)
            hello=await p.command('H');original=await p.read_plan(int(hello[5]));record=json.loads(Path('build/voice-click-baseline.json').read_text())
            assert record=={'bytes':len(original),'hash':checksum(original)}
            assert await p.command('V|start',expect_error=True)==['VOICE_HOST_OFFLINE']
            LOG.info('NO_HOST_REJECTED PASS audio=off')
            host=True;await pump(.2)
            first=await p.command('V|start');assert first[0]=='VOICE'
            assert await p.command('V|start',expect_error=True)==['VOICE_BUSY']
            await pump(1.5)
            before=await status()
            await p.command('V|cancel');await pump(1.5)
            after=await status()
            assert after['state']=='CANCELLED' and after['worker_idle']=='1' and after['mic']=='0'
            assert int(after['frame'])>int(before['frame'])
            LOG.info('CANCEL PASS frames=%d microphone_processing=stopped',int(after['frame'])-int(before['frame']))
            # 无论房间静音、背景声音被当成句子，最长18秒后都必须结束收音，不再自动重启。
            await p.command('V|start');await pump(18)
            after=await status()
            assert after['state'] in ('NO_SPEECH','THINKING') and after['worker_idle']=='1' and after['mic']=='0',after
            assert int(after['frame'])-int(before['frame'])>=25
            LOG.info('SINGLE_CAPTURE_END PASS state=%s worker_idle=1 frame=%s heap=%s psram=%s',after['state'],after['frame'],after['heap'],after['psram'])
            if after['state']=='THINKING':
                link.write(f"VOICE_RESULT {after['id']} UNRELATED\n".encode());await pump(.3)
            # 验证主机消失：设备自己停止，不依赖App收到取消回执。
            await p.command('V|start');host=False;await pump(12)
            after=await status();assert after['state'] in ('CANCELLED','NO_SPEECH') and after['worker_idle']=='1' and after['mic']=='0',after
            LOG.info('HOST_LOSS PASS state=%s frame=%s',after['state'],after['frame'])
            host=True;await pump(.3);await p.command('V|start');await pump(.3)
            # 取消前后老会话的播报头必须被拒绝，不得发VOICE_PLAY_READY。
            old=(await status())['id'];await p.command('V|cancel');await pump(1.2)
            link.write(f'VOICE_PLAY {old} 2\n'.encode());await pump(.5)
            assert (await status())['state']=='CANCELLED'
            assert await p.read_plan(len(original))==original
            LOG.info('STALE_PLAYBACK_IGNORED + PLAN_PRESERVED PASS bytes=%d hash=%d',len(original),checksum(original))
    finally:
        link.write(b'VOICE_OFF\n');await pump(.2);link.close()


if __name__=='__main__':
    asyncio.run(main())
