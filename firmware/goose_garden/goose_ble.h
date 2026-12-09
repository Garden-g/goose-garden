#pragma once
#include <BLEDevice.h>
#include <BLEServer.h>
#include <BLE2902.h>
#include "goose_protocol.h"
#include "goose_ble_session.h"

// 与 Flutter 完全一致；仅使用 BLE，不使用经典蓝牙串口。
static const char *GOOSE_SERVICE="f06c0001-8f8c-4b98-a1d0-0d8a33ef00a1";
static const char *GOOSE_RX="f06c0002-8f8c-4b98-a1d0-0d8a33ef00a1";
static const char *GOOSE_TX="f06c0003-8f8c-4b98-a1d0-0d8a33ef00a1";
static GooseProtocol::Plan weeklyPlan;
static uint8_t savedPlan[GooseProtocol::kMaxBytes], pendingPlan[GooseProtocol::kMaxBytes];
static size_t savedLength=0, pendingLength=0, pendingUsed=0;
static uint32_t pendingHash=0, pendingAt=0;
static Preferences planPrefs;
static BLECharacteristic *bleTx=nullptr;
static volatile bool bleConnected=false;
static GooseBleSession::Owner phoneSession;
// 保留语音模块旧名字，但代次只属于手机通道，Mac重连不会误取消手机请求。
static volatile uint32_t &bleGeneration=phoneSession.generation;
static uint32_t mainGeneration=0;
#include "goose_codex_ble.h"
static int manualAction=-1;
static uint32_t manualAt=0, manualUntil=0;
struct GooseCommand { uint32_t generation; char text[240]; };
static QueueHandle_t commandQueue=nullptr;

/** 发送一条应答，按20字节通知分片兼容最小MTU；不持久化、无异常。 */
static void bleReply(const String &id, const String &body) {
  const String response="R|"+id+"|"+body+"\n";
  if(!bleConnected) return;
  for(size_t i=0;i<response.length();i+=20) {
    const String chunk=response.substring(i,i+20);
    bleTx->setValue(chunk); bleTx->notify(); delay(6);
  }
}
/** BLE会话事件只更新代次；主循环据此丢弃旧连接的未完成事务，无异常。 */
class GooseServerCallbacks: public BLEServerCallbacks {
  /** 新连接保留原手机事务；server/param为库回调参数，无返回值，继续广播供第二个客户端连接。 */
  void onConnect(BLEServer *server,ble_gap_conn_desc*) override {
    bleConnected=true;
    // 库在回调之后才增加连接计数：当前0表示这是第一个客户端。
    if(server->getConnectedCount()<1)BLEDevice::startAdvertising();
  }
  /** 只清理断开客户端的事务；param为连接事件，无返回值，不让Mac断线误断手机。 */
  void onDisconnect(BLEServer *server,ble_gap_conn_desc *param) override {
    // 当前Arduino 3.3.12使用NimBLE，断开计数在回调之前已更新。
    bleConnected=server->getConnectedCount()>0;
    if(param){
      disconnectCodex(param->conn_handle);
      phoneSession.release(param->conn_handle);
    }
    BLEDevice::startAdvertising();
  }
};
/** 将带换行的写入分包拼成固定长度命令，超长整行丢弃；仅入队不操作屏幕/存储。 */
class GooseRxCallbacks: public BLECharacteristicCallbacks {
  char line[240]={}; size_t used=0; bool overflow=false; uint32_t generation=0;
  /** 旧手机协议只允许一个写入者；param提供真实连接身份，返回void，半包只属于其会话。 */
  void onWrite(BLECharacteristic *characteristic,ble_gap_conn_desc *param) override {
    if(!param)return;
    if(!phoneSession.claim(param->conn_handle))return;
    if(generation!=phoneSession.generation) { used=0; overflow=false; generation=phoneSession.generation; }
    const String data=characteristic->getValue();
    for(size_t i=0;i<data.length();++i) {
      const char c=data[i];
      if(c=='\n') {
        if(!overflow && used) { GooseCommand command={}; command.generation=generation; memcpy(command.text,line,used); xQueueSend(commandQueue,&command,0); }
        used=0; overflow=false;
      } else if(c!='\r') { if(c<32 || c>126 || used>=sizeof(line)-1) overflow=true; if(!overflow) line[used++]=c; }
    }
  }
};
/** 严格读取十进制无符号整数；输入不得为空/负数/有尾缀，返回是否成功，无异常。 */
static bool unsignedNumber(const char *text, uint32_t &out) {
  if(!text || !*text) return false;
  uint64_t n=0; for(const char *p=text;*p;++p){if(*p<'0'||*p>'9')return false;n=n*10+(*p-'0');if(n>0xffffffffu)return false;}
  out=static_cast<uint32_t>(n); return true;
}
/** 读十六进制半字节，非法字符返回-1，无异常。 */
static int hexDigit(char c) { if(c>='0'&&c<='9')return c-'0'; if(c>='a'&&c<='f')return c-'a'+10; return -1; }
// 待办事务沿用手机通道，但独立缓冲，不影响护肤/语音/Codex。
#include "goose_todos.h"
#include "goose_wifi.h"

/** 手机Codex请求入口；只建单个任务/分块取结果，不在UI线程等待Mac，无异常。 */
static String gooseCodexPhoneControl(const char *op,const char *value,const char *offset){
  const uint32_t now=millis();codexPhone.expire(now);
  if(!strcmp(op,"list")||!strcmp(op,"ignore")){
    if(!value)return "ERR|CODEX_VALUE";
    if(!codexReceiver.online(now))return "ERR|CODEX_MAC_OFFLINE";
    uint32_t page=0;
    if(!strcmp(op,"list")){if(!unsignedNumber(value,page)||page>4096)return "ERR|CODEX_PAGE";}
    else {if(strlen(value)!=36)return "ERR|CODEX_ID";
      for(unsigned i=0;i<36;i++){const bool dash=i==8||i==13||i==18||i==23;if(dash?value[i]!='-':hexDigit(value[i])<0)return "ERR|CODEX_ID";}}
    if(!strcmp(op,"ignore")){
      uint8_t identity[16]={};unsigned digit=0;
      for(unsigned i=0;i<36;++i)if(value[i]!='-'){
        const uint8_t nibble=hexDigit(value[i]);identity[digit/2]|=nibble<<(digit%2?0:4);++digit;
      }
      // 屏幕外条目交由Mac完整目录校验；当前四槽中的活动条目在板端立即拒绝。
      for(unsigned i=0;i<codexReceiver.snapshot.count;++i){const auto &task=codexReceiver.snapshot.tasks[i];
        if(!memcmp(identity,task.id,16)&&!GooseCodex::dismissible(task.state))return "ERR|CODEX_ACTIVE";
      }
    }
    const uint32_t token=codexPhone.start(op,value,now);if(!token)return "ERR|CODEX_BUSY";
    codexPhoneGeneration=phoneSession.generation;
    const String request="GQ1|"+String(token)+"|"+op+"|"+value;
    codexPhoneRequest->setValue(request.c_str());
    gooseLog("[INFO] CODEX_PHONE queued op=%s token=%lu",op,static_cast<unsigned long>(token));
    return "OK|CODEX_JOB|"+String(token);
  }
  if(!strcmp(op,"poll")){
    uint32_t token=0,at=0;if(!value||!offset||!unsignedNumber(value,token)||!unsignedNumber(offset,at)||token!=codexPhone.id())return "ERR|CODEX_JOB";
    if(codexPhone.pending)return "OK|CODEX_WAIT";
    if(!codexPhone.ready)return "ERR|CODEX_MAC_OFFLINE";
    if(at>=codexPhone.size())return "ERR|CODEX_OFFSET";
    String hex;const unsigned end=min(unsigned(codexPhone.size()),unsigned(at+48));const char *digits="0123456789abcdef";
    for(unsigned i=at;i<end;i++){hex+=digits[codexPhone.result[i]>>4];hex+=digits[codexPhone.result[i]&15];}
    return "OK|CODEX_DATA|"+String(codexPhone.size())+"|"+String(at)+"|"+hex;
  }
  return "ERR|CODEX_COMMAND";
}

/** 主循环执行单个完整命令；id匹配应答，所有校验失败都不替换已保存计划。 */
static void executeGooseCommand(char *line) {
  char *parts[7]={}; char *context=nullptr; int count=0;
  for(char *part=strtok_r(line,"|",&context);part && count<7;part=strtok_r(nullptr,"|",&context)) parts[count++]=part;
  uint32_t requestId=0;
  if(count<2 || !unsignedNumber(parts[1],requestId)) return;
  const String id(parts[1]); const String op(parts[0]);
  uint32_t first=0,second=0;
  if(op=="W"&&(count==3||count==5)){bleReply(id,gooseWifiControl(parts[2],count==5?parts[3]:nullptr,count==5?parts[4]:nullptr));return;}
  if(op=="O"&&count>=3&&count<=5){bleReply(id,gooseTodoControl(parts[2],count>=4?parts[3]:nullptr,count==5?parts[4]:nullptr));return;}
  if(op=="X" && count>=3&&count<=5){bleReply(id,gooseCodexPhoneControl(parts[2],count>=4?parts[3]:nullptr,count==5?parts[4]:nullptr));return;}
  if(op=="P" && (count==3||count==4)){bleReply(id,gooseFocusControl(parts[2],count==4?parts[3]:nullptr));return;}
  if(op=="F" && (count==3||count==4)){bleReply(id,gooseReminderControl(parts[2],count==4?parts[3]:nullptr));return;}
  if(op=="Q" && count==2){bleReply(id,gooseUsbHealth());return;}
  if(op=="V" && count==3){bleReply(id,gooseVoiceControl(parts[2]));return;}
  if(op=="H" && count==2) {
    bleReply(id,"OK|HELLO|1|"+String(batteryLevel)+"|"+String(static_cast<uint32_t>(timeSynced?time(nullptr):0))+"|"+String(GooseProtocol::hash(savedPlan,savedLength))+"|"+String(savedLength)); return;
  }
  if(op=="T" && count==3 && unsignedNumber(parts[2],first) && first>=1577836800u && first<=4102444800u) {
    setClock(static_cast<time_t>(first),true); bleReply(id,"OK|TIME"); return;
  }
  if(op=="A" && count==3) {
    const String action(parts[2]); manualAction=action=="wing"?0:action=="bow"?1:action=="walk"?2:action=="idle"?3:-1;
    if(manualAction<0){bleReply(id,"ERR|ACTION");return;}
    manualAt=millis(); manualUntil=manualAt+8000; bleReply(id,"OK|ACTION"); return;
  }
  if(op=="B" && count==4 && unsignedNumber(parts[2],first) && unsignedNumber(parts[3],second) && first>=8 && first<=sizeof(pendingPlan)) {
    pendingLength=first; pendingHash=second; pendingUsed=0; pendingAt=millis(); bleReply(id,"OK|BEGIN"); return;
  }
  if(op=="D" && count==4 && pendingLength && unsignedNumber(parts[2],first) && first==pendingUsed) {
    const size_t hexLength=strlen(parts[3]);
    if(!hexLength || hexLength%2 || hexLength>160 || pendingUsed+hexLength/2>pendingLength) {bleReply(id,"ERR|LENGTH");return;}
    for(size_t i=0;i<hexLength;++i) if(hexDigit(parts[3][i])<0){bleReply(id,"ERR|HEX");return;}
    for(size_t i=0;i<hexLength;i+=2) pendingPlan[pendingUsed++]=(hexDigit(parts[3][i])<<4)|hexDigit(parts[3][i+1]);
    pendingAt=millis(); bleReply(id,"OK|DATA|"+String(pendingUsed)); return;
  }
  if(op=="C" && count==2 && pendingLength && pendingUsed==pendingLength) {
    GooseProtocol::Plan candidate;
    if(GooseProtocol::hash(pendingPlan,pendingLength)!=pendingHash || !GooseProtocol::decode(pendingPlan,pendingLength,candidate)) {pendingLength=0;bleReply(id,"ERR|INVALID_PLAN");return;}
    // NVS 对单个 blob 原子提交；先持久化再更新正在显示的计划，失败保留旧计划。
    if(planPrefs.putBytes("week",pendingPlan,pendingLength)!=pendingLength){bleReply(id,"ERR|STORAGE");return;}
    weeklyPlan=candidate; savedLength=pendingLength; memcpy(savedPlan,pendingPlan,savedLength); pendingLength=0;
    gooseLog("[INFO] BLE PLAN_SAVED bytes=%u hash=%lu\n",unsigned(savedLength),static_cast<unsigned long>(GooseProtocol::hash(savedPlan,savedLength)));
    bleReply(id,"OK|SAVED|"+String(GooseProtocol::hash(savedPlan,savedLength))); return;
  }
  if(op=="G" && count==3 && unsignedNumber(parts[2],first) && first<savedLength) {
    String hex; const size_t end=first+80<savedLength?first+80:savedLength; const char *digits="0123456789abcdef";
    for(size_t i=first;i<end;++i){hex+=digits[savedPlan[i]>>4];hex+=digits[savedPlan[i]&15];}
    bleReply(id,"OK|PLAN|"+String(first)+"|"+hex); return;
  }
  bleReply(id,"ERR|COMMAND");
}
/** 初始化计划存储与 BLE 广播；无参数/返回值，错误写日志，不修改屏幕电压。 */
static void beginGooseBle() {
  planPrefs.begin("goose-plan",false);
  const size_t length=planPrefs.getBytesLength("week");
  if(length>=8 && length<=sizeof(savedPlan) && planPrefs.getBytes("week",savedPlan,length)==length && GooseProtocol::decode(savedPlan,length,weeklyPlan)) savedLength=length;
  beginGooseTodos();
  commandQueue=xQueueCreate(8,sizeof(GooseCommand));
  if(!commandQueue){gooseLog("[ERROR] BLE queue allocation failed");return;}
  BLEDevice::init("GooseGarden");
  BLEServer *server=BLEDevice::createServer(); server->setCallbacks(new GooseServerCallbacks());
  BLEService *service=server->createService(GOOSE_SERVICE);
  bleTx=service->createCharacteristic(GOOSE_TX,BLECharacteristic::PROPERTY_NOTIFY); bleTx->addDescriptor(new BLE2902());
  BLECharacteristic *rx=service->createCharacteristic(GOOSE_RX,BLECharacteristic::PROPERTY_WRITE); rx->setCallbacks(new GooseRxCallbacks());
  beginCodexBle(service);
  service->start(); BLEAdvertising *advertising=BLEDevice::getAdvertising(); advertising->addServiceUUID(GOOSE_SERVICE); advertising->setScanResponse(true); advertising->start();
  gooseLog("[INFO] BLE READY name=GooseGarden savedBytes=%u\n",unsigned(savedLength));
}
/** 每轮处理一个命令，超时/断线丢弃未提交缓冲；无参数/返回值、无异常。 */
static void pollGooseBle() {
  if(codexPhoneGeneration!=phoneSession.generation&&(codexPhone.pending||codexPhone.ready)){
    codexPhone.abandon();if(codexPhoneRequest)codexPhoneRequest->setValue("GQ1|0");
  }
  if(codexPhone.expire(millis())&&codexPhoneRequest)codexPhoneRequest->setValue("GQ1|0");

  if(mainGeneration!=phoneSession.generation){mainGeneration=phoneSession.generation;pendingLength=0;pendingUsed=0;abortTodoTransfer();gooseLog(bleConnected?"[INFO] BLE connected":"[INFO] BLE disconnected");}
  if(pendingLength && millis()-pendingAt>30000){pendingLength=0;gooseLog("[WARN] BLE transfer timeout; old plan retained");}
  if(todoPending&&millis()-todoPendingAt>30000){abortTodoTransfer();gooseLog("[WARN] TODO transfer timeout; old list retained");}
  pollCodexBle();
  GooseCommand command;
  if(commandQueue && xQueueReceive(commandQueue,&command,0)==pdTRUE && bleConnected && phoneSession.connection!=0xffff && command.generation==phoneSession.generation) executeGooseCommand(command.text);
}
/** 在底部单行绘制当日计划；compact保留调用兼容，按真实顺序串联、无编号/堆分配，超宽省略。 */
static void drawWeeklyPlan(bool compact=false) {
  (void)compact;
  screen->setDrawColor(0);screen->drawBox(12,278,380,20);screen->setDrawColor(1);
  screen->setFont(u8g2_font_wqy12_t_gb2312);
  char line[384]="护肤 · ";
  if(!savedLength)strcat(line,"打开手机安排这一周。");
  else if(!timeSynced)strcat(line,"请连接手机校准日期。");
  else {
    const time_t now=time(nullptr);tm local={};localtime_r(&now,&local);const int day=(local.tm_wday+6)%7;
    if(!weeklyPlan.counts[day])strcat(line,"今晚没有安排。");
    for(int i=0;i<weeklyPlan.counts[day];++i){
      if(i)strncat(line," → ",sizeof(line)-strlen(line)-1);
      strncat(line,weeklyPlan.names[day][i],sizeof(line)-strlen(line)-1);
    }
  }
  // 整行按像素限宽；每次删完整UTF8字符，避免中文被截成乱码，也不另占第二行。
  size_t used=strlen(line);bool shortened=false;
  while(used&&screen->getUTF8Width(line)>370){
    --used;while(used&&(static_cast<uint8_t>(line[used])&0xc0)==0x80)--used;
    line[used]=0;shortened=true;
  }
  if(shortened){
    while(used&&screen->getUTF8Width(line)+screen->getUTF8Width("..")>370){
      --used;while(used&&(static_cast<uint8_t>(line[used])&0xc0)==0x80)--used;line[used]=0;
    }
    strcat(line,"..");
  }
  screen->drawUTF8(18,292,line);
}
