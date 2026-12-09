// 主机上运行真实固件解析器：不链接Arduino，不接串口，不使用蓝牙。
#include "../firmware/goose_garden/goose_codex_protocol.h"
#include "../firmware/goose_garden/goose_ble_session.h"
#include "../firmware/goose_garden/goose_codex_phone.h"
#include <assert.h>
#include <fstream>
#include <iterator>
#include <vector>
#include <stdio.h>
using Bytes=std::vector<uint8_t>;
/** v/out为32位数与目标字节序列；小端追加，无返回值，内存不足抛bad_alloc。 */
static void append32(uint32_t v,Bytes &out){for(int i=0;i<4;i++)out.push_back(uint8_t(v>>(i*8)));}
/** 构造begin；data为帧、seq为事务号、bad控制坏校验，返回包，内存不足抛bad_alloc。 */
static Bytes begin(const Bytes &data,uint32_t seq,bool bad=false){
  Bytes p={1};append32(seq,p);p.push_back(data.size()&255);p.push_back(data.size()>>8);
  append32(GooseProtocol::hash(data.data(),data.size())+(bad?1:0),p);return p;
}
/** 构造data；data/seq/offset为帧/事务/偏移，返回<=20字节包，内存不足抛bad_alloc。 */
static Bytes chunk(const Bytes &data,uint32_t seq,size_t offset){
  Bytes p={2};append32(seq,p);p.push_back(offset&255);p.push_back(offset>>8);
  for(size_t i=offset;i<data.size()&&i<offset+13;i++)p.push_back(data[i]);return p;
}
/** 构造commit；seq为事务号，返回5字节包，内存不足抛bad_alloc。 */
static Bytes commit(uint32_t seq){Bytes p={3};append32(seq,p);return p;}
/** 将包交给真正接收器；r/p/now分别为接收器/包/时钟，返回真实回执，无其他副作用。 */
static GooseCodex::Reply send(GooseCodex::Receiver &r,const Bytes &p,uint32_t now){return r.accept(p.data(),p.size(),now);}
/** 执行完整传输；data为Python生成帧，receiver为固件接收器，seq/now为事务/时钟，返回最后回执。 */
static GooseCodex::Reply transfer(GooseCodex::Receiver &receiver,const Bytes &data,uint32_t seq,uint32_t now,bool bad=false){
  assert(!strcmp(send(receiver,begin(data,seq,bad),now).code,"OPEN"));
  for(size_t offset=0;offset<data.size();offset+=13){auto reply=send(receiver,chunk(data,seq,offset),now);assert(!strcmp(reply.code,"OPEN"));}
  return send(receiver,commit(seq),now);
}
/** argv[1]为Python四任务最大帧；返回0表示所有真实固件断言通过；缺失参数返回2，无设备操作。 */
int main(int argc,char **argv){
  if(argc!=2)return 2;
  GooseBleSession::Owner phone,mac;
  assert(phone.claim(1));const auto phoneGeneration=phone.generation;
  assert(mac.claim(2));assert(phone.generation==phoneGeneration);
  assert(!phone.claim(2)&&!mac.claim(1)); // 连接不能串通道占用者。
  const auto oldMac=mac.generation;assert(mac.release(2));
  assert(phone.connection==1&&phone.generation==phoneGeneration); // Mac断开保留手机半包。
  assert(mac.claim(2)&&mac.generation!=oldMac); // 连接句柄重用也不能恢复旧包。
  const auto macGeneration=mac.generation;assert(phone.release(1));
  assert(mac.connection==2&&mac.generation==macGeneration);assert(!mac.release(1));
  std::ifstream file(argv[1],std::ios::binary);Bytes frame((std::istreambuf_iterator<char>(file)),{});
  // 逐包接收Python真正生成的线格式，而非只测试同语言构造器。
  std::ifstream wire(std::string(argv[1])+".packets",std::ios::binary);
  GooseCodex::Receiver fromPython;char packetSize;GooseCodex::Reply last;
  while(wire.get(packetSize)){Bytes packet(static_cast<uint8_t>(packetSize));wire.read(reinterpret_cast<char*>(packet.data()),packet.size());
    assert(wire);last=send(fromPython,packet,10);assert(!strncmp(last.code,"OPEN",4)||!strcmp(last.code,"DONE"));}
  assert(!strcmp(last.code,"DONE")&&fromPython.snapshot.count==4);
  GooseCodex::Snapshot snap;assert(frame.size()==GooseCodex::kMaxBytes-4);
  assert(GooseCodex::decode(frame.data(),frame.size(),snap));assert(snap.count==4&&snap.total==7&&snap.online);
  for(int i=0;i<4;i++){assert(snap.tasks[i].state==(i%2?2:1));assert(snap.tasks[i].id[15]==i+1);
    assert(strlen(snap.tasks[i].title)==72&&strlen(snap.tasks[i].project)==48);}
  // 新增state=3不增加协议长度；5仍拒绝，避免坏状态被当作运行。
  Bytes waiting=frame;waiting[9+16]=3;assert(GooseCodex::decode(waiting.data(),waiting.size(),snap));assert(snap.tasks[0].state==3);
  waiting[9+16]=4;assert(GooseCodex::decode(waiting.data(),waiting.size(),snap));assert(snap.tasks[0].state==4);
  waiting[9+16]=5;assert(GooseCodex::decode(waiting.data(),waiting.size(),snap));
  waiting[9+16]=6;assert(!GooseCodex::decode(waiting.data(),waiting.size(),snap));assert(GooseCodex::decode(frame.data(),frame.size(),snap));
  // 项目48字节缓冲保持不变，ASCII不再被16个字符这一旧限制截断。
  Bytes longProject=frame;memset(longProject.data()+9+23+72,'p',48);
  assert(GooseCodex::decode(longProject.data(),longProject.size(),snap));assert(strlen(snap.tasks[0].project)==48);
  assert(GooseCodex::decode(frame.data(),frame.size(),snap));
  for(size_t i=0;i<frame.size();i++){assert(!GooseCodex::decode(frame.data(),i,snap));assert(snap.count==4);}
  Bytes duplicate=frame;memcpy(duplicate.data()+9+143,duplicate.data()+9,16);assert(!GooseCodex::decode(duplicate.data(),duplicate.size(),snap));
  Bytes corrupt=frame;corrupt[9+23]=0xff;assert(!GooseCodex::decode(corrupt.data(),corrupt.size(),snap));
  GooseCodex::Receiver receiver;
  assert(!strcmp(transfer(receiver,frame,1,100).code,"DONE"));assert(receiver.revision==1&&receiver.online(101));
  assert(!receiver.online(20100));
  send(receiver,begin(frame,2),200);auto wrong=chunk(frame,2,13);assert(!strcmp(send(receiver,wrong,201).code,"ERR_OFFSET"));
  assert(receiver.revision==1&&receiver.snapshot.count==4);receiver.cancel();
  assert(!strcmp(transfer(receiver,frame,3,300,true).code,"ERR_FRAME"));assert(receiver.revision==1);
  send(receiver,begin(frame,4),400);assert(!strcmp(send(receiver,chunk(frame,4,0),8400).code,"ERR_SEQ"));
  send(receiver,begin(frame,5),500);receiver.cancel();assert(!strcmp(send(receiver,chunk(frame,5,0),501).code,"ERR_SEQ"));
  assert(!strcmp(transfer(receiver,frame,6,0xfffffff0).code,"DONE"));assert(receiver.online(20));
  assert(!strcmp(send(receiver,commit(6),21).code,"DONE"));assert(receiver.revision==2); // 重复提交不重复提醒或续TTL。
  assert(!receiver.online(uint32_t(0xfffffff0u+20000u)));
  Bytes offline={1,0,0,0,0,0,0,0,0};assert(!strcmp(transfer(receiver,offline,7,1000).code,"DONE"));
  assert(!receiver.online(1001)&&receiver.snapshot.count==0);
  Bytes zero={1,1,0,0,0,0,0,0,0};
  transfer(receiver,zero,8,2000);assert(!receiver.showIdlePrompt(2000));
  // 心跳持续零任务不能重置起点；未满五分钟不催工，满五分钟才触发。
  uint32_t seq=9;
  for(uint32_t now=7000;now<=302000;now+=5000){transfer(receiver,zero,seq++,now);if(now<302000)assert(!receiver.showIdlePrompt(now));}
  assert(receiver.showIdlePrompt(302000));
  transfer(receiver,frame,seq++,303000);assert(!receiver.showIdlePrompt(303000));
  transfer(receiver,zero,seq++,304000);assert(!receiver.showIdlePrompt(304001));
  // 超过TTL的连接缺口不计入连续空闲；重连重新等待。
  transfer(receiver,zero,seq++,330000);assert(!receiver.showIdlePrompt(330001));
  // v2事件与显示槽分离：连续提交、重复包、重连都不能重复触发。
  Bytes v2=frame;v2[0]=2;v2.insert(v2.begin()+9,{10,0,0,0});
  GooseCodex::Receiver events;transfer(events,v2,1,100);assert(!events.takePeck());
  v2[9]=12;transfer(events,v2,2,200);assert(events.takePeck());assert(events.consumedPecks()==12);assert(!events.takePeck());
  transfer(events,v2,3,300);assert(!events.takePeck());
  transfer(events,offline,4,400);transfer(events,v2,5,500);assert(!events.takePeck());
  v2[9]=13;transfer(events,v2,6,600);assert(events.takePeck());assert(!events.takePeck());
  GooseCodex::Receiver reboot;reboot.seedPecks(12);transfer(reboot,v2,1,100);
  assert(!reboot.takePeck()&&reboot.consumedPecks()==13);
  // 首帧跳过全部旧提醒，连续在线期间的新事件合并一次。
  GooseCodex::Receiver backlog;backlog.seedPecks(0);v2[9]=66;transfer(backlog,v2,1,100);
  assert(!backlog.takePeck()&&backlog.consumedPecks()==66);
  v2[9]=120;transfer(backlog,v2,2,200);
  assert(backlog.takePeck()&&backlog.consumedPecks()==120);assert(!backlog.takePeck());
  v2[9]=121;transfer(backlog,v2,3,33000);assert(!backlog.takePeck());
  v2[9]=66;
  GooseCodex::Receiver resumed;resumed.seedPecks(66);transfer(resumed,v2,1,100);assert(!resumed.takePeck());
  v2[9]=67;transfer(resumed,v2,2,200);assert(resumed.takePeck());assert(!resumed.takePeck());
  v2[9]=13;
  GooseCodex::Receiver rebootAgain;rebootAgain.seedPecks(13);transfer(rebootAgain,v2,1,100);assert(!rebootAgain.takePeck());
  for(uint8_t state=0;state<7;++state)assert(GooseCodex::dismissible(state)==(state==4||state==5));
  GooseCodexPhone::Bridge bridge;
  auto job=bridge.start("list","0",100);assert(job&&!bridge.start("ignore","x",101));
  Bytes result={'{','"','o','k','"',':','t','r','u','e','}'};
  auto start=begin(result,job);start[0]=16;
  assert(!strcmp(bridge.accept(start.data(),start.size()).code,"OPEN"));
  auto data=chunk(result,job,0);data[0]=17;
  assert(!strcmp(bridge.accept(data.data(),data.size()).code,"OPEN"));
  auto done=commit(job);done[0]=18;
  assert(!strcmp(bridge.accept(done.data(),done.size()).code,"DONE")&&bridge.ready&&!bridge.pending);
  assert(bridge.size()==result.size()&&!memcmp(bridge.result,result.data(),result.size()));
  assert(!strcmp(bridge.accept(done.data(),done.size()).code,"DONE"));
  auto timeout=bridge.start("ignore","11111111-1111-4111-8111-111111111111",200);
  assert(timeout&&!bridge.expire(30199)&&bridge.expire(30200)&&!bridge.ready);
  bridge.start("list","0",40000);bridge.abandon();assert(!bridge.pending&&!bridge.ready);
  printf("PASS cross-language max581/four-tasks/all-truncations/UTF8/duplicate/offset/hash/timeout/disconnect/rollover/replay/offline/two-client-session-isolation/5min-idle-grace receiver_bytes=%zu\n",sizeof(receiver));
}
