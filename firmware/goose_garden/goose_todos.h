#pragma once
#include "goose_todo_protocol.h"

// 手机保存完整待办/完成状态，板端仅缓存未完成文本。按实际字节数分配PSRAM，不增加大块静态RAM。
static uint8_t *todoSaved=nullptr,*todoPending=nullptr;
static size_t todoSavedLength=2,todoPendingLength=0,todoPendingUsed=0;
static uint32_t todoPendingHash=0,todoPendingAt=0;
static GooseTodo::View todoView;
static const uint8_t todoEmpty[]={1,0};
static uint32_t todoRevision=0;

/** 获取已保存原始字节；无参数，空列表返回常量，无分配/异常。 */
static const uint8_t *todoBytes(){return todoSaved?todoSaved:todoEmpty;}
/** 释放未完成事务；无参数，不触碰已提交数据或NVS。 */
static void abortTodoTransfer(){if(todoPending)free(todoPending);todoPending=nullptr;todoPendingLength=todoPendingUsed=0;}
/** 启动读取板端缓存；NVS与UTF8校验失败保留空态，不写入或生成示例。 */
static void beginGooseTodos(){
  const size_t length=planPrefs.getBytesLength("todos");if(length<2||length>GooseTodo::kMaxBytes)return;
  auto *buffer=static_cast<uint8_t*>(ps_malloc(length));GooseTodo::View candidate;
  if(!buffer){gooseLog("[ERROR] TODO_LOAD memory");return;}
  if(planPrefs.getBytes("todos",buffer,length)==length&&GooseTodo::decode(buffer,length,candidate)){
    todoSaved=buffer;todoSavedLength=length;todoView=candidate;gooseLog("[INFO] TODO_LOAD count=%u bytes=%u",todoView.count,unsigned(length));
  }else{free(buffer);gooseLog("[WARN] TODO_LOAD invalid; showing empty");}
}
/** 手机O协议；op为meta/begin/data/commit/read/abort，a/b为参数；完整CRC/存储确认后才替换显示，无异常。 */
static String gooseTodoControl(const char *op,const char *a,const char *b){
  uint32_t first=0,second=0;
  if(!strcmp(op,"meta"))return "OK|TODO|1|"+String(todoSavedLength)+"|"+String(GooseProtocol::hash(todoBytes(),todoSavedLength))+"|"+String(todoView.count);
  if(!strcmp(op,"abort")){abortTodoTransfer();return "OK|TODO_ABORTED";}
  if(!strcmp(op,"begin")){
    if(!unsignedNumber(a,first)||!unsignedNumber(b,second)||first<2||first>GooseTodo::kMaxBytes)return "ERR|TODO_LENGTH";
    abortTodoTransfer();todoPending=static_cast<uint8_t*>(ps_malloc(first));if(!todoPending)return "ERR|TODO_MEMORY";
    todoPendingLength=first;todoPendingHash=second;todoPendingAt=millis();return "OK|TODO_BEGIN";
  }
  if(!strcmp(op,"data")){
    if(!todoPending||!unsignedNumber(a,first)||first!=todoPendingUsed||!b)return "ERR|TODO_OFFSET";
    const size_t n=strlen(b);if(!n||n%2||n>160||todoPendingUsed+n/2>todoPendingLength)return "ERR|TODO_LENGTH";
    for(size_t i=0;i<n;++i)if(hexDigit(b[i])<0)return "ERR|TODO_HEX";
    for(size_t i=0;i<n;i+=2)todoPending[todoPendingUsed++]=(hexDigit(b[i])<<4)|hexDigit(b[i+1]);
    todoPendingAt=millis();return "OK|TODO_DATA|"+String(todoPendingUsed);
  }
  if(!strcmp(op,"commit")){
    GooseTodo::View candidate;
    if(!todoPending||todoPendingUsed!=todoPendingLength||GooseProtocol::hash(todoPending,todoPendingLength)!=todoPendingHash||!GooseTodo::decode(todoPending,todoPendingLength,candidate)){
      abortTodoTransfer();return "ERR|TODO_INVALID";
    }
    // 相同内容重试不重复写Flash；NVS单blob原子提交，失败始终保留旧显示。
    const bool same=todoSavedLength==todoPendingLength&&!memcmp(todoBytes(),todoPending,todoSavedLength);
    if(!same&&planPrefs.putBytes("todos",todoPending,todoPendingLength)!=todoPendingLength){abortTodoTransfer();return "ERR|TODO_STORAGE";}
    if(todoSaved)free(todoSaved);todoSaved=todoPending;todoSavedLength=todoPendingLength;todoPending=nullptr;todoPendingLength=todoPendingUsed=0;
    todoView=candidate;++todoRevision;gooseLog("[INFO] TODO_SAVED count=%u bytes=%u hash=%lu",todoView.count,unsigned(todoSavedLength),static_cast<unsigned long>(todoPendingHash));
    return "OK|TODO_SAVED|"+String(todoPendingHash);
  }
  if(!strcmp(op,"read")){
    if(!unsignedNumber(a,first)||first>=todoSavedLength)return "ERR|TODO_OFFSET";
    String hex;const size_t end=min(todoSavedLength,size_t(first+80));const char *digits="0123456789abcdef";
    for(size_t i=first;i<end;++i){const uint8_t value=todoBytes()[i];hex+=digits[value>>4];hex+=digits[value&15];}
    return "OK|TODO_BYTES|"+String(first)+"|"+hex;
  }
  return "ERR|TODO_COMMAND";
}
