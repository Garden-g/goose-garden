#pragma once
#include "goose_codex_protocol.h"

namespace GooseCodexPhone {
// 一个在途请求、一个2KB结果缓冲；只搬元数据，不联网、不缓存Codex正文。
constexpr size_t kResult=2048;
class Bridge {
  uint32_t token=0,started=0,expected=0;uint16_t wanted=0,used=0;
 public:
  bool pending=false,ready=false;uint8_t result[kResult]={};
  char operation[8]={},value[40]={};
  /** operation为list/ignore/restore，value为偏移/UUID；now为millis，返回新token，忙/过长返回0。 */
  uint32_t start(const char *op,const char *arg,uint32_t now){
    if(pending||strlen(op)>=sizeof(operation)||strlen(arg)>=sizeof(value))return 0;
    if(++token==0)++token;strcpy(operation,op);strcpy(value,arg);started=now;pending=true;ready=false;wanted=used=0;return token;
  }
  /** 返回当前请求号；用于手机轮询与Mac分片校验，无参数/副作用。 */
  uint32_t id()const{return token;}
  /** 返回完成结果字节数；未提交前返回0，不暴露半包。 */
  uint16_t size()const{return ready?used:0;}
  /** 仅取消半包；Mac重连仍可重传同一请求，手机连接更换由调用者清理整个请求。 */
  void cancelTransfer(){wanted=used=0;}
  /** 超过30秒清除待处理请求；now为millis，返回是否发生超时，主循环不阻塞。 */
  bool expire(uint32_t now){if(pending&&uint32_t(now-started)>=30000){pending=false;ready=false;wanted=used=0;return true;}return false;}
  /** 手机断线/换代后放弃请求；无参数/返回值，不撤回Mac已持久化的幂等操作。 */
  void abandon(){pending=ready=false;wanted=used=0;}
  /** 接收Mac16/17/18三步结果事务；p/n为<=20字节包，返回与快照通道一致的GC1回执。 */
  GooseCodex::Reply accept(const uint8_t *p,size_t n){
    GooseCodex::Reply r;
    if(n<5||n>20){r.code="ERR_SIZE";return r;}r.sequence=GooseCodex::read32(p+1);
    if(r.sequence!=token){r.code="ERR_SEQ";return r;}
    if(p[0]==18&&n==5&&ready){r.code="DONE";r.hash=expected;return r;}
    if(!pending){r.code="ERR_SEQ";return r;}
    if(p[0]==16&&n==11){const auto length=GooseCodex::read16(p+5);
      if(!length||length>kResult){r.code="ERR_SIZE";return r;}
      wanted=length;used=0;expected=GooseCodex::read32(p+7);r.code="OPEN";return r;}
    r.used=used;
    if(p[0]==17&&n>=8&&wanted){
      if(GooseCodex::read16(p+5)!=used||used+n-7>wanted){r.code="ERR_OFFSET";return r;}
      memcpy(result+used,p+7,n-7);used+=n-7;r.used=used;r.code="OPEN";return r;}
    if(p[0]==18&&n==5&&wanted){
      if(used!=wanted||GooseProtocol::hash(result,used)!=expected){cancelTransfer();r.code="ERR_FRAME";return r;}
      pending=false;ready=true;r.used=0;r.code="DONE";r.hash=expected;return r;}
    r.code="ERR_COMMAND";return r;
  }
};
}
