"""隔离测试Mac发送器：fake BLE和临时帧文件；绝不扫描、连接或刷写真实设备。"""
import asyncio
import importlib.util
import json
import struct
import subprocess
import sys
from types import SimpleNamespace
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT=Path(__file__).resolve().parents[1]
SPEC=importlib.util.spec_from_file_location('sync',ROOT/'scripts/goose_codex_sync.py')
sync=importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(sync)


class FakeBle:
    """模拟延后一轮才可读的应用回执，确保发送器等待主循环确认而非仅相信GATT写成功。"""
    def __init__(self, fail=False):
        """fail控制提交坏校验测试，返回None，无外部副作用。"""
        self.writes=[];self.reply=b'GC1|0|0|READY|0';self.next=self.reply;self.fail=fail;self.hash=0
    async def write_gatt_char(self, char, data, response):
        """记录待写数据，char/data/response与Bleak一致；设置下一次回执，不返回数据。"""
        self.writes.append((char,data));assert response and char==sync.RX
        op,seq=struct.unpack('<BI',data[:5])
        if op==1:
            self.hash=struct.unpack('<I',data[7:])[0];offset,status=0,'OPEN'
        elif op==2:
            offset=struct.unpack('<H',data[5:7])[0]+len(data)-7;status='OPEN'
        else:
            offset,status=0,'DONE'
        self.next=f'GC1|{seq}|{offset}|{status}|{self.hash+(1 if self.fail else 0)}'.encode()
    async def read_gatt_char(self, char):
        """char必须为独立ACK；先返回旧回执再发布新回执，返回bytes，无异常。"""
        assert char==sync.ACK
        old=self.reply;self.reply=self.next;return old


class CodecTests(unittest.TestCase):
    """覆盖有界编码、过期数据、兼容MTU与固件事务一致性。"""
    def sample(self, count=4):
        """count为0..4任务数，返回固定测试时钟下最大中文文本快照，无副作用。"""
        return {'schema':1,'status':'online','generated_at':1000,'total':7,'tasks':[
            {'id':f'00000000-0000-0000-0000-{i+1:012d}','title':'鹅'*24,'project':'院'*16,
             'state':'review' if i%2 else 'running','changed_at':999} for i in range(count)]}
    def test_v2_global_peck_event_not_limited_to_visible_tasks(self):
        """四槽之外的事件也带全局序号；未知/负数拒绝，线上版本与固件长度一致。"""
        data=self.sample();data['peck_sequence']=17;data['tasks'][0]['state']='overdue'
        frame=sync.encode_snapshot(data,1000)
        self.assertEqual(len(frame),585);self.assertEqual(frame[0],2)
        self.assertEqual(struct.unpack('<I',frame[9:13])[0],17)
        self.assertEqual(frame[13+16],5)
        for bad in [-1,2**32,'17',True]:
            data['peck_sequence']=bad
            with self.assertRaises(ValueError):sync.encode_snapshot(data,1000)

    def test_project_name_not_cut_at_sixteen_ascii_characters(self):
        """project完整保留19字符项目名，仍受原48字节上限限制，不增加最大581字节帧。"""
        data=self.sample(1);data['tasks'][0]['project']='lsou-plugin-project'
        frame=sync.encode_snapshot(data,1000)
        start=9+23+frame[9+21]
        self.assertEqual(frame[start:].decode(),'lsou-plugin-project')
        data['tasks'][0]['project']='x'*60
        self.assertEqual(sync.encode_snapshot(data,1000)[9+22],48)

    def test_followup_uses_existing_state_byte(self):
        """待跟进只占已有状态字节4，包大小不变。"""
        value=self.sample(1);before=sync.encode_snapshot(value,1000)
        value['tasks'][0]['state']='followup';after=sync.encode_snapshot(value,1000)
        self.assertEqual(len(before),len(after));self.assertEqual(after[9+16],4)

    def test_waiting_state_encoded_without_changing_frame_size(self):
        """待回答使用现有单字节state=3，保持MTU/最大帧大小，未知状态拒绝。"""
        value=self.sample(1);value['tasks'][0]['state']='waiting'
        frame=sync.encode_snapshot(value,1000)
        self.assertEqual(frame[9+16],3)
        value['tasks'][0]['state']='unknown'
        with self.assertRaises((ValueError,KeyError)):sync.encode_snapshot(value,1000)

    def test_maximum_and_utf8_bounds(self):
        """四任务上限581字节；包含非BMP字符也不切断UTF8，空白和控制字符被清理。"""
        frame=sync.encode_snapshot(self.sample(),now=1000)
        self.assertEqual(len(frame),581)
        self.assertEqual(sync.compact_text('你\n好\x00',24,72).decode(),'你 好')
        emoji=sync.compact_text('😀'*40,24,72)
        self.assertEqual(len(emoji),72);self.assertEqual(len(emoji.decode()),18)
    def test_stale_duplicate_and_malformed_rejected(self):
        """旧来源、未知状态、重复ID和坏时间不能被编成在线数据。"""
        data=self.sample()
        with self.assertRaises(ValueError):sync.encode_snapshot(data,now=1020)
        for field,value in [('state','idle'),('changed_at',float('nan')),('title',None)]:
            data=self.sample();data['tasks'][0][field]=value
            with self.subTest(field=field),self.assertRaises(ValueError):sync.encode_snapshot(data,now=1000)
        data=self.sample();data['tasks'][1]['id']=data['tasks'][0]['id']
        with self.assertRaises(ValueError):sync.encode_snapshot(data,now=1000)
    def test_fragment_ack_and_bad_commit(self):
        """每包<=20字节；等待偏移确认且只用新通道；错误提交校验必须失败。"""
        data=sync.encode_snapshot(self.sample(),now=1000)
        chunks=sync.packets(data,42)
        self.assertTrue(all(len(packet)<=20 for packet,_,_ in chunks))
        client=FakeBle();asyncio.run(sync.send_frame(client,data,42));self.assertEqual(len(client.writes),len(chunks))
        with self.assertRaises(ValueError):asyncio.run(sync.send_frame(FakeBle(True),data,43))
    def test_hung_gatt_read_and_write_have_own_timeout(self):
        """模拟休眠后CoreBluetooth不回调；读/写必须自行超时，不能靠外层取消才退出。"""
        class Hung(FakeBle):
            """控制底层哪一步永远没有回调。"""
            def __init__(self, operation):
                """operation为read/write；只初始化模拟客户端，无副作用。"""
                super().__init__();self.operation=operation
            async def write_gatt_char(self,*args,**kwargs):
                """指定write故障时一直等待，否则使用正常假客户端。"""
                if self.operation=='write':await asyncio.Future()
                else:await super().write_gatt_char(*args,**kwargs)
            async def read_gatt_char(self,*args,**kwargs):
                """指定read故障时一直等待，否则使用正常假客户端。"""
                if self.operation=='read':await asyncio.Future()
                return await super().read_gatt_char(*args,**kwargs)
        for operation in ['read','write']:
            started=time.monotonic()
            with self.subTest(operation=operation),patch.object(sync,'IO_TIMEOUT',.02,create=True):
                with self.assertRaises(TimeoutError):
                    asyncio.run(asyncio.wait_for(sync.send_frame(Hung(operation),sync.encode_snapshot(self.sample(0),1000),1),.3))
                self.assertLess(time.monotonic()-started,.18)

    def test_hung_disconnect_cannot_block_successful_once(self):
        """已经完成提交后断开也可能不回调；必须限时清理并允许once结束。"""
        class HungExit(FakeBle):
            """写入/回执正常，断开永久等待的设备。"""
            services=SimpleNamespace(get_characteristic=lambda _:object())
            is_connected=True
            async def __aenter__(self):
                """返回已连接客户端，无外部副作用。"""
                return self
            async def __aexit__(self,*args):
                """模拟系统断开回调丢失，等待被超时取消。"""
                await asyncio.Future()
        client=HungExit();fake=SimpleNamespace(BleakClient=lambda *a,**kw:client,BleakScanner=None)
        args=SimpleNamespace(scan=False,once=True,watch=False,device='fixture')
        started=time.monotonic()
        with patch.object(sync.sys,'platform','test'),patch.dict(sys.modules,{'bleak':fake}),patch.object(sync,'DISCONNECT_TIMEOUT',.02,create=True),patch.object(sync,'fetch_frame',return_value=sync.encode_snapshot(self.sample(0),1000)):
            asyncio.run(asyncio.wait_for(sync.run(args),.3))
        self.assertLess(time.monotonic()-started,.2)

    def test_watch_reconnects_after_lost_corebluetooth_callback(self):
        """首个连接的能力读取丢失回调，watch应自动换连接并完成提交，不用用户重启程序。"""
        class Client(FakeBle):
            """模拟首连接休眠失效、后续连接正常。"""
            services=SimpleNamespace(get_characteristic=lambda _:object())
            is_connected=True
            def __init__(self, broken, done):
                """broken控制回调丢失，done为真实DONE回执后唤醒测试的事件。"""
                super().__init__();self.broken=broken;self.done=done
            async def __aenter__(self):
                """返回当前假客户端，无外部副作用。"""
                return self
            async def __aexit__(self,*args):
                """模拟正常释放底层连接。"""
                return None
            async def read_gatt_char(self,char):
                """首连接不回调，正常连接记录实际DONE回执，返回bytes。"""
                if self.broken:await asyncio.Future()
                reply=await super().read_gatt_char(char)
                if b'|DONE|' in reply:self.done.set()
                return reply
        async def scenario():
            """运行隔离watch直到第二连接真正提交，随后取消，失败抛异常。"""
            done=asyncio.Event();clients=[];original_sleep=asyncio.sleep
            def factory(*args,**kwargs):
                """创建首坏后好的连接，参数与Bleak构造一致。"""
                client=Client(not clients,done);clients.append(client);return client
            async def quick_sleep(seconds):
                """仅缩短测试的退避和ACK轮询，真实超时仍由wait_for触发。"""
                await original_sleep(min(seconds,.001))
            fake=SimpleNamespace(BleakClient=factory,BleakScanner=None)
            args=SimpleNamespace(scan=False,once=False,watch=True,device='fixture')
            with patch.object(sync.sys,'platform','test'),patch.dict(sys.modules,{'bleak':fake}),patch.object(sync,'IO_TIMEOUT',.02),patch.object(sync.asyncio,'sleep',quick_sleep),patch.object(sync,'fetch_frame',return_value=sync.encode_snapshot(self.sample(0),1000)):
                task=asyncio.create_task(sync.run(args))
                try:
                    await asyncio.wait_for(done.wait(),.5)
                    self.assertGreaterEqual(len(clients),2)
                finally:
                    task.cancel()
                    try:await task
                    except asyncio.CancelledError:pass
        asyncio.run(scenario())

    def test_unavailable_source_becomes_offline(self):
        """来源挂掉时发送明确离线帧，不能把旧任务续租。"""
        with patch.object(sync.urllib.request,'build_opener',side_effect=OSError()):
            frame=sync.fetch_frame()
        self.assertEqual(frame[:5],bytes([1,0,0,0,0]))
    def test_legacy_firmware_is_never_written(self):
        """没有新特征值的旧固件只读能力就退出，不向护肤通道或其他特征写任何数据。"""
        class Legacy(FakeBle):
            """仅提供BLE上下文和空服务表的旧固件。"""
            services=SimpleNamespace(get_characteristic=lambda _:None)
            async def __aenter__(self):
                """返回模拟连接，无副作用/异常。"""
                return self
            async def __aexit__(self,*args):
                """模拟断开，无返回值/异常。"""
                return None
        client=Legacy()
        fake=SimpleNamespace(BleakClient=lambda *a,**kw:client,BleakScanner=None)
        args=SimpleNamespace(scan=False,once=True,watch=False,device='fixture')
        with patch.object(sync.sys,'platform','test'),patch.dict(sys.modules,{'bleak':fake}),self.assertRaises(ValueError):
            asyncio.run(sync.run(args))
        self.assertEqual(client.writes,[])

    def test_real_firmware_parser_cross_language(self):
        """实际编译并运行固件协议头，验证Python生成的最大帧和失败事务。"""
        with tempfile.TemporaryDirectory() as folder:
            fixture=Path(folder)/'frame.bin';fixture.write_bytes(sync.encode_snapshot(self.sample(),now=1000))
            Path(str(fixture)+'.packets').write_bytes(b''.join(bytes([len(p)])+p for p,_,_ in sync.packets(fixture.read_bytes(),100)))
            binary=Path(folder)/'test' 
            subprocess.run(['c++','-std=c++11','-Wall','-Wextra','-Werror','-I',str(ROOT),
                str(ROOT/'tests/goose_codex_protocol_test.cpp'),'-o',str(binary)],check=True,capture_output=True)
            result=subprocess.run([str(binary),str(fixture)],check=True,capture_output=True,text=True)
            self.assertIn('PASS cross-language',result.stdout)
            print(result.stdout.strip())


if __name__=='__main__':unittest.main()
