#pragma once
#include "goose_protocol.h"

// 独立的Codex内存协议，不使用护肤计划NVS或其事务缓冲。所有长度均有上限。
namespace GooseCodex {
constexpr size_t kTasks=4, kTitle=72, kProject=48, kMaxBytes=13+kTasks*(23+kTitle+kProject);
constexpr uint32_t kStaleMs=20000, kTransferMs=8000, kIdleGraceMs=300000;
/** 仅跟进/超30分钟状态可撤下；state为协议状态字节，未知值一律拒绝。 */
inline bool dismissible(uint8_t state){return state==4||state==5;}
struct Task { uint8_t id[16]={}; uint8_t state=0; uint32_t changed=0; char title[kTitle+1]={}, project[kProject+1]={}; };
struct Snapshot { bool online=false; uint16_t total=0; uint8_t count=0; uint32_t generated=0,peckSequence=0; bool hasPeckSequence=false; Task tasks[kTasks]; };
/** p为至少4字节的小端数；返回uint32，不分配内存，无异常。 */
inline uint32_t read32(const uint8_t *p){return uint32_t(p[0])|(uint32_t(p[1])<<8)|(uint32_t(p[2])<<16)|(uint32_t(p[3])<<24);}
/** p为至少2字节的小端数；返回uint16，不分配内存，无异常。 */
inline uint16_t read16(const uint8_t *p){return uint16_t(p[0])|(uint16_t(p[1])<<8);}
/** 检查有限长UTF8文本；p/n为字节，limit为最大字符数；拒绝控制字符/坏编码，返回bool，无异常。 */
inline bool validText(const uint8_t *p,size_t n,size_t limit){
  size_t i=0,count=0;
  while(i<n){
    uint32_t c=p[i++],minimum=0;unsigned extra=0;
    if(c<0x80){if(c<32||c==127)return false;}
    else if(c>=0xc2&&c<=0xdf){c&=31;extra=1;minimum=0x80;}
    else if(c>=0xe0&&c<=0xef){c&=15;extra=2;minimum=0x800;}
    else if(c>=0xf0&&c<=0xf4){c&=7;extra=3;minimum=0x10000;}
    else return false;
    for(unsigned j=0;j<extra;++j){if(i>=n||(p[i]&0xc0)!=0x80)return false;c=(c<<6)|(p[i++]&63);}
    if(c<minimum||c>0x10ffff||(c>=0xd800&&c<=0xdfff)||(c>=0x80&&c<=0x9f)||++count>limit)return false;
  }
  return count>0;
}
/** 解析完整快照；bytes/size为二进制，out只在全帧成功时替换；返回合法性，无异常/堆分配。 */
inline bool decode(const uint8_t *bytes,size_t size,Snapshot &out){
  if(size<9||size>kMaxBytes||(bytes[0]!=1&&bytes[0]!=2)||bytes[1]>1||bytes[4]>kTasks)return false;
  Snapshot next;next.online=bytes[1];next.total=read16(bytes+2);next.count=bytes[4];next.generated=read32(bytes+5);
  if(next.total<next.count||(!next.online&&(next.count||next.total)))return false;
  if(bytes[0]==2){if(size<13)return false;next.peckSequence=read32(bytes+9);next.hasPeckSequence=true;}
  size_t at=next.hasPeckSequence?13:9;
  for(unsigned i=0;i<next.count;++i){
    if(at+23>size)return false;
    Task &t=next.tasks[i];memcpy(t.id,bytes+at,16);t.state=bytes[at+16];t.changed=read32(bytes+at+17);
    const size_t title=bytes[at+21],project=bytes[at+22];at+=23;
    if(t.state<1||t.state>5||title>kTitle||project>kProject||at+title+project>size||
       !validText(bytes+at,title,24)||!validText(bytes+at+title,project,48))return false;
    for(unsigned j=0;j<i;++j)if(!memcmp(t.id,next.tasks[j].id,16))return false;
    memcpy(t.title,bytes+at,title);memcpy(t.project,bytes+at+title,project);at+=title+project;
  }
  if(at!=size)return false;
  out=next;return true;
}
struct Reply {uint32_t sequence=0;uint16_t used=0;const char *code="READY";uint32_t hash=0;};
class Receiver {
  uint8_t pending[kMaxBytes]={};uint16_t length=0,used=0;
  uint32_t sequence=0,expected=0,updated=0,received=0,committed=0,committedHash=0,idleSince=0;
  bool idleWatching=false,peckSeen=false; uint32_t peckSequence=0,peckPending=0,peckConsumed=0;
 public:
  /** 消费一次跨30分钟事件；队列独立于四个显示槽，重复心跳/排序不会重复消费。 */
  bool takePeck(){if(!peckPending)return false;--peckPending;++peckConsumed;return true;}
  /** 用NVS已消费序号建立基线；sequence来自私有配置，无IO，重连后的历史积压合并为一次提醒。 */
  void seedPecks(uint32_t sequence){peckSequence=peckConsumed=sequence;peckSeen=true;}
  /** 返回已领取序号；调用方只在动画开始时保存，不因每五秒心跳写Flash。 */
  uint32_t consumedPecks()const{return peckConsumed;}
  Snapshot snapshot; bool hasSnapshot=false; uint32_t revision=0;
  /** 取消半包事务；无参数/返回值，完整快照保留到TTL，不修改NVS，无异常。 */
  void cancel(){length=used=0;}
  /** now为设备millis；返回当前快照是否在线，20秒超时按离线处理，无异常。 */
  bool online(uint32_t now)const{return hasSnapshot&&snapshot.online&&uint32_t(now-received)<kStaleMs;}
  /** now为millis；只有持续在线零任务满5分钟才催工，断线/新任务重置；返回bool，无异常。 */
  bool showIdlePrompt(uint32_t now)const{return online(now)&&idleWatching&&uint32_t(now-idleSince)>=kIdleGraceMs;}
  /** 接收单个<=20字节分片；p/n为字节、now为millis，返回应用层回执；失败不替换完整快照。 */
  Reply accept(const uint8_t *p,size_t n,uint32_t now){
    Reply r;if(n<5||n>20){r.code="ERR_SIZE";return r;}r.sequence=read32(p+1);
    if(!r.sequence){r.code="ERR_SEQ";return r;}
    if(length&&uint32_t(now-updated)>=kTransferMs)cancel();
    if(p[0]==1&&n==11){
      const uint16_t wanted=read16(p+5);
      if(wanted<9||wanted>kMaxBytes){r.code="ERR_SIZE";return r;}
      sequence=r.sequence;length=wanted;expected=read32(p+7);used=0;updated=now;r.code="OPEN";return r;
    }
    if(p[0]==3&&n==5&&!length&&r.sequence==committed){r.used=0;r.code="DONE";r.hash=committedHash;return r;}
    if(!length||r.sequence!=sequence){r.code="ERR_SEQ";return r;}
    r.used=used;
    if(p[0]==2&&n>=8){
      if(read16(p+5)!=used||used+n-7>length){r.code="ERR_OFFSET";return r;}
      memcpy(pending+used,p+7,n-7);used+=n-7;updated=now;r.used=used;r.code="OPEN";return r;
    }
    if(p[0]==3&&n==5){
      Snapshot candidate;
      if(used!=length||GooseProtocol::hash(pending,length)!=expected||!decode(pending,length,candidate)){
        cancel();r.code="ERR_FRAME";return r;
      }
      // 空任务心跳不能不断把空闲起点推迟；过期断连后的新快照必须重新等待。
      const bool wasOnline=online(now);
      const bool continuous=idleWatching&&wasOnline;
      idleWatching=candidate.online&&candidate.total==0&&candidate.count==0;
      if(idleWatching&&!continuous)idleSince=now;
      if(candidate.online&&candidate.hasPeckSequence){
        // 首帧只建立基线，避免开机或长时间断线后重放旧提醒。
        if(peckSeen&&wasOnline){const uint32_t delta=candidate.peckSequence-peckSequence;
          if(delta && delta<0x80000000u){
            // 跳到最新事件前一位；领取一次即持久化最新序号，重启也不会补播旧队列。
            peckPending=1;peckConsumed=candidate.peckSequence-1;
          }
          else if(delta){peckPending=0;peckConsumed=candidate.peckSequence;}
        }else{
          peckPending=0;
          peckConsumed=candidate.peckSequence;
        }
        peckSeen=true;peckSequence=candidate.peckSequence;
      }else if(!candidate.online)peckPending=0;
      snapshot=candidate;hasSnapshot=true;received=now;++revision;committed=sequence;committedHash=expected;
      cancel();r.used=0;r.code="DONE";r.hash=committedHash;return r;
    }
    r.code="ERR_COMMAND";return r;
  }
};
}
