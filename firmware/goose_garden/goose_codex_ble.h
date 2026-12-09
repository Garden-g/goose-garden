#pragma once
#include "goose_codex_protocol.h"
#include "goose_ble_session.h"
#include "goose_codex_phone.h"

// 同一个GooseGarden服务内新增独立RX和ACK：Mac绝不使用手机的B/D/C护肤事务。
static const char *GOOSE_CODEX_RX="f06c0004-8f8c-4b98-a1d0-0d8a33ef00a1";
static const char *GOOSE_CODEX_ACK="f06c0005-8f8c-4b98-a1d0-0d8a33ef00a1";
static GooseCodex::Receiver codexReceiver;
static GooseCodexPhone::Bridge codexPhone;
static BLECharacteristic *codexPhoneRequest=nullptr;
static uint32_t codexPhoneGeneration=0;
static BLECharacteristic *codexAck=nullptr;
static QueueHandle_t codexQueue=nullptr;
static GooseBleSession::Owner codexSession;
static uint32_t codexMainGeneration=0;
struct CodexPacket {uint32_t generation;uint8_t size;uint8_t bytes[20];};

/** Mac断线只废弃其半包；conn为BLE连接句柄，无返回值，不影响手机连接代次或已提交计划。 */
static void disconnectCodex(uint16_t conn){codexSession.release(conn);}
class CodexRxCallbacks:public BLECharacteristicCallbacks {
  /** BLE回调仅复制有界分片入队；param含连接身份，不操作屏幕/音频/NVS；无返回值/异常。 */
  void onWrite(BLECharacteristic *characteristic,ble_gap_conn_desc *param)override{
    if(!param||!codexQueue)return;
    const uint16_t conn=param->conn_handle;
    const size_t size=characteristic->getLength();
    if(size<5||size>20||!codexSession.claim(conn))return;
    CodexPacket packet={};packet.generation=codexSession.generation;packet.size=size;
    // 直接复制库内字节，不为每个二进制分片创建临时String。
    memcpy(packet.bytes,characteristic->getData(),packet.size);xQueueSend(codexQueue,&packet,0);
  }
};
/** 在已有service上注册专用通道；service为现有GooseGarden服务，无返回值；分配失败记录错误。 */
static void beginCodexBle(BLEService *service){
  codexQueue=xQueueCreate(8,sizeof(CodexPacket));
  if(!codexQueue){gooseLog("[ERROR] CODEX queue allocation failed");return;}
  codexAck=service->createCharacteristic(GOOSE_CODEX_ACK,BLECharacteristic::PROPERTY_READ);
  codexAck->setValue("GC1|0|0|READY|0");
  codexPhoneRequest=service->createCharacteristic("f06c0006-8f8c-4b98-a1d0-0d8a33ef00a1",BLECharacteristic::PROPERTY_READ);
  codexPhoneRequest->setValue("GQ1|0");
  BLECharacteristic *rx=service->createCharacteristic(GOOSE_CODEX_RX,BLECharacteristic::PROPERTY_WRITE);
  rx->setCallbacks(new CodexRxCallbacks());
}
/** 主循环每次最多处理一个片段；无参数/返回值，固定内存、无delay/通知等待/网络访问。 */
static void pollCodexBle(){
  if(codexMainGeneration!=codexSession.generation){codexMainGeneration=codexSession.generation;codexReceiver.cancel();codexPhone.cancelTransfer();}
  CodexPacket packet;
  if(codexQueue&&xQueueReceive(codexQueue,&packet,0)==pdTRUE&&codexSession.connection!=0xffff&&packet.generation==codexSession.generation){
    const uint32_t before=codexReceiver.revision;
    const GooseCodex::Reply reply=packet.bytes[0]>=16?codexPhone.accept(packet.bytes,packet.size):codexReceiver.accept(packet.bytes,packet.size,millis());
    char text[96];snprintf(text,sizeof(text),"GC1|%lu|%u|%s|%lu",static_cast<unsigned long>(reply.sequence),reply.used,reply.code,static_cast<unsigned long>(reply.hash));
    codexAck->setValue(text);
    if(packet.bytes[0]==18&&!strcmp(reply.code,"DONE")&&codexPhoneRequest)codexPhoneRequest->setValue("GQ1|0");
    if(before!=codexReceiver.revision)gooseLog("[INFO] CODEX snapshot count=%u total=%u online=%d",codexReceiver.snapshot.count,codexReceiver.snapshot.total,codexReceiver.snapshot.online);
  }
}
