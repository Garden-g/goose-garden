#pragma once
#include <WiFi.h>
#include <HTTPClient.h>
#include <WiFiClientSecure.h>
#include <esp_netif_sntp.h>
#include "goose_wifi_ca.h"
#include "goose_loong_protocol.h"
#include <atomic>

struct GooseWifiJob { uint8_t operation; char ssid[33]; char password[65]; };
struct GooseWifiState { uint8_t phase; int http; uint8_t error; bool busy; };
static GooseWifiState wifiState={};
static portMUX_TYPE wifiMux=portMUX_INITIALIZER_UNLOCKED;
static QueueHandle_t wifiQueue=nullptr;
static TaskHandle_t wifiWorker=nullptr;
// 邮箱仅传递已验证的固定消息；主循环负责替换屏幕状态，网络任务从不画屏幕。
static GooseLoong::Message loongMailbox,loongDisplayed;
static bool loongMailboxDirty=false;
static std::atomic<uint32_t> loongDrawnSequence{0},loongPollCount{0};
static std::atomic<int> loongFetchHttp{0},loongTlsError{0};
static std::atomic<bool> loongKeyReady{false};
static char loongDeviceToken[65]={}; // 仅网络任务使用，不进入日志或固件源码常量。
static constexpr char kGooseCloudBase[]="https://racknerd-esp32-pet-garden.pages.dev";
static std::atomic<uint32_t> pendingNetworkClock{0};

static bool validGooseClock(time_t epoch){
  return epoch>=1767225600LL&&epoch<4102444800LL; // 2026–2099，在 RTC 支持的范围内。
}

// SNTP 已更新系统钟。通过邮箱把 RTC 和显示的更新交回主循环。
static void receivedGooseNetworkTime(timeval *value){
  if(value&&validGooseClock(value->tv_sec))pendingNetworkClock.store(uint32_t(value->tv_sec));
}

static bool startGooseNetworkClock(){
  esp_sntp_config_t config=ESP_NETIF_SNTP_DEFAULT_CONFIG_MULTIPLE(2,
    ESP_SNTP_SERVER_LIST("ntp.aliyun.com","time.cloudflare.com"));
  config.wait_for_sync=false;
  config.sync_cb=receivedGooseNetworkTime;
  return esp_netif_sntp_init(&config)==ESP_OK;
}

static bool loadGooseWifiConfig(Preferences &store,GooseWifiJob &job){
  return store.getBytesLength("config")==sizeof(job)&&store.getBytes("config",&job,sizeof(job))==sizeof(job)&&
    job.operation==1&&job.ssid[0]&&memchr(job.ssid,0,sizeof(job.ssid))&&memchr(job.password,0,sizeof(job.password));
}

static void connectGooseWifi(const GooseWifiJob &job){
  WiFi.mode(WIFI_STA);
  WiFi.disconnect(false,false);
  WiFi.begin(job.ssid,job.password);
}

/** 使用相同HTTPS链领取消息；返回是否成功，失败保留旧消息直到其过期，不触碰UI线程。 */
static bool fetchGooseLoong(){
  if(!loongKeyReady.load()||WiFi.status()!=WL_CONNECTED||!validGooseClock(time(nullptr)))return false;
  WiFiClientSecure client;client.setCACert(gooseWifiRootCA);client.setHandshakeTimeout(5);
  HTTPClient http;http.setConnectTimeout(4000);http.setTimeout(4000);http.setReuse(false);
  const String url=String(kGooseCloudBase)+"/api/device/message?ack="+String(loongDrawnSequence.load())+"&v=2";
  bool okay=false;
  if(http.begin(client,url)){
    http.addHeader("Authorization",String("Bearer ")+loongDeviceToken);
    const int code=http.GET();loongFetchHttp.store(code);loongPollCount.fetch_add(1);
    // 只保存TLS数字错误，不输出地址、凭证或正文；用于区分HTTPS失败与WiFi断开。
    char tlsDetail[96]={};loongTlsError.store(code<0?client.lastError(tlsDetail,sizeof(tlsDetail)):0);
    if(code==200&&http.getSize()>=12&&http.getSize()<=int(GooseLoong::kMaxBytes)){
      uint8_t bytes[GooseLoong::kMaxBytes]={};GooseLoong::Message candidate;
      const size_t expected=http.getSize(),used=http.getStream().readBytes(bytes,expected);
      if(used==expected&&GooseLoong::decode(bytes,used,candidate)){
        portENTER_CRITICAL(&wifiMux);if(loongMailbox.sequence!=candidate.sequence){loongMailbox=candidate;loongMailboxDirty=true;}portEXIT_CRITICAL(&wifiMux);okay=true;
      }
    }
  }
  http.end();client.stop();return okay;
}

/** USB一次性配置设备专用凭证；只入队，不返回凭证；返回是否接受，存储结果另查状态。 */
static bool queueGooseLoongKey(const char *token);


/** 短临界区复制状态；无参数，返回值为独立副本，不在锁内做网络/NVS操作。 */
static GooseWifiState readGooseWifiState(){
  portENTER_CRITICAL(&wifiMux);const GooseWifiState copy=wifiState;portEXIT_CRITICAL(&wifiMux);return copy;
}

/** 更新网络阶段；phase=0关/1连接/2联网/3测试/4通过/5失败，error为固定错误码，无返回值。 */
static void setGooseWifiState(uint8_t phase,int http=0,uint8_t error=0,bool busy=true){
  portENTER_CRITICAL(&wifiMux);wifiState={phase,http,error,busy};portEXIT_CRITICAL(&wifiMux);
}

/** 在网络工作线程验证HTTPS；无参数/返回值，失败写入状态，绝不关闭证书校验。 */
static void testGooseWifiCloud(){
  if(WiFi.status()!=WL_CONNECTED){setGooseWifiState(5,0,1,false);return;}
  if(!validGooseClock(time(nullptr))){setGooseWifiState(2,0,0,false);return;}
  setGooseWifiState(3);
  WiFiClientSecure client;client.setCACert(gooseWifiRootCA);client.setHandshakeTimeout(5);
  HTTPClient http;http.setConnectTimeout(4000);http.setTimeout(4000);http.setReuse(false);
  if(!http.begin(client,String(kGooseCloudBase)+"/api/health")){
    setGooseWifiState(5,0,3,false);return;
  }
  const int code=http.GET();bool okay=false;
  // 服务端探针固定小JSON；明确限制长度，拒绝大正文，避免占用板子内存。
  if(code==200&&http.getSize()>0&&http.getSize()<=512){
    String body=http.getString();body.replace(" ","");body.replace("\n","");
    okay=body.indexOf("\"ok\":true")>=0&&body.indexOf("\"service\":\"ESP32Pet\"")>=0;
  }
  http.end();client.stop();setGooseWifiState(okay?4:5,code,okay?0:3,false);
}

/** 唯一低优先级网络任务；argument未使用，无正常返回；等待队列时休眠，不占UI线程。 */
static void gooseWifiTask(void *argument){
  (void)argument;Preferences store;store.begin("goose-wifi",false);
  WiFi.persistent(false);WiFi.setAutoReconnect(false);
  if(store.getBytesLength("token")==64&&store.getBytes("token",loongDeviceToken,64)==64)loongKeyReady.store(true);
  uint32_t lastPoll=millis()-15000,interval=15000;
  uint32_t lastConnect=millis(),lastClockAttempt=millis()-30000;
  bool wasConnected=false,networkClockStarted=false,cloudTestPending=false;
  GooseWifiJob job={};
  bool savedConfig=loadGooseWifiConfig(store,job);
  memset(&job,0,sizeof(job));
  for(;;){
    if(xQueueReceive(wifiQueue,&job,pdMS_TO_TICKS(1000))==pdTRUE){
      if(job.operation==2){
        WiFi.disconnect(true,false);store.remove("config");savedConfig=false;
        wasConnected=false;cloudTestPending=false;setGooseWifiState(0,0,0,false);
      }else if(job.operation==4){
        if(store.putBytes("token",job.password,64)==64){
          memcpy(loongDeviceToken,job.password,64);loongDeviceToken[64]=0;
          loongKeyReady.store(true);lastPoll=millis()-interval;
        }
      }else if(job.operation==3){
        cloudTestPending=WiFi.status()==WL_CONNECTED;
        if(!cloudTestPending)setGooseWifiState(5,0,1,false);
      }else if(job.operation==1){
        if(networkClockStarted){esp_netif_sntp_deinit();networkClockStarted=false;}
        wasConnected=false;
        cloudTestPending=false;
        setGooseWifiState(1);
        connectGooseWifi(job);
        const uint32_t started=millis();
        while(WiFi.status()!=WL_CONNECTED&&millis()-started<20000)vTaskDelay(pdMS_TO_TICKS(100));
        lastConnect=millis();
        if(WiFi.status()!=WL_CONNECTED)setGooseWifiState(5,0,1,false);
        else{
          // 密码错误不能覆盖上次可用配置；已有同一配置也无需重写 NVS。
          GooseWifiJob previous={};
          const bool same=loadGooseWifiConfig(store,previous)&&!memcmp(&previous,&job,sizeof(job));
          if(same||store.putBytes("config",&job,sizeof(job))==sizeof(job))savedConfig=true;
          else setGooseWifiState(5,0,4,false);
          memset(&previous,0,sizeof(previous));
        }
      }
      memset(&job,0,sizeof(job));
    }

    if(WiFi.status()!=WL_CONNECTED){
      if(networkClockStarted){esp_netif_sntp_deinit();networkClockStarted=false;}
      if(wasConnected){lastConnect=millis();setGooseWifiState(5,0,1,false);}
      wasConnected=false;
      if(savedConfig&&millis()-lastConnect>=30000){
        lastConnect=millis();
        if(loadGooseWifiConfig(store,job))connectGooseWifi(job);
        memset(&job,0,sizeof(job));
      }
      continue;
    }

    if(!wasConnected){
      wasConnected=true;
      lastClockAttempt=millis()-30000;
      interval=15000;
      lastPoll=millis()-interval;
      if(readGooseWifiState().error!=4)cloudTestPending=true;
    }
    if(!networkClockStarted&&millis()-lastClockAttempt>=30000){
      lastClockAttempt=millis();
      networkClockStarted=startGooseNetworkClock();
    }
    if(!validGooseClock(time(nullptr))){
      if(cloudTestPending)setGooseWifiState(2,0,0,false);
      continue;
    }
    if(cloudTestPending){cloudTestPending=false;testGooseWifiCloud();}
    if(loongKeyReady.load()&&millis()-lastPoll>=interval){
      const bool okay=fetchGooseLoong();lastPoll=millis();interval=okay?15000:min(uint32_t(120000),interval*2);
    }
  }
}

/** 按需创建一个8KB栈网络任务；返回是否成功，失败不影响原有屏幕/蓝牙功能。 */
static bool ensureGooseWifiWorker(){
  if(wifiWorker)return true;
  if(!wifiQueue)wifiQueue=xQueueCreate(1,sizeof(GooseWifiJob));
  return wifiQueue&&xTaskCreatePinnedToCore(gooseWifiTask,"goose-wifi",8192,nullptr,1,&wifiWorker,0)==pdPASS;
}

/** 接受64位hex设备凭证；token来自USB安全配置，队列满返回false，不打印凭证。 */
static bool queueGooseLoongKey(const char *token){
  if(strlen(token)!=64)return false;
  for(unsigned i=0;i<64;++i)if(hexDigit(token[i])<0)return false;
  if(!ensureGooseWifiWorker())return false;
  GooseWifiJob job={};job.operation=4;memcpy(job.password,token,64);
  const bool okay=xQueueSend(wifiQueue,&job,0)==pdTRUE;memset(&job,0,sizeof(job));return okay;
}

/** 恢复已保存WiFi；无参数/返回值，无配置时不启动网络任务，避免无用内存占用。 */
static void beginGooseWifi(){
  Preferences store;store.begin("goose-wifi",true);GooseWifiJob job={};
  const bool saved=loadGooseWifiConfig(store,job);
  store.end();
  if(saved&&ensureGooseWifiWorker()){
    setGooseWifiState(1);xQueueSend(wifiQueue,&job,0);
  }
  memset(&job,0,sizeof(job));
}

/** 解码WiFi字段；hex为小写十六进制，out容量cap含末尾零；禁止嵌入零，失败返回false。 */
static bool decodeGooseWifiField(const char *hex,char *out,size_t cap){
  if(!hex)return false;const size_t n=strlen(hex);
  if(n%2||n/2>=cap)return false;
  for(size_t i=0;i<n;i+=2){const int a=hexDigit(hex[i]),b=hexDigit(hex[i+1]);
    if(a<0||b<0||!(a*16+b))return false;out[i/2]=a*16+b;
  }
  out[n/2]=0;return true;
}

/** BLE入口仅校验/入队；op=status/join/test/forget，字段为hex，返回立即回执，不等待联网。 */
static String gooseWifiControl(const char *op,const char *ssid,const char *password){
  const GooseWifiState state=readGooseWifiState();
  if(!strcmp(op,"status"))return "OK|WIFI|"+String(state.phase)+"|"+String(WiFi.status()==WL_CONNECTED?1:0)+"|"+String(state.http)+"|"+String(state.error);
  if(state.busy)return "ERR|WIFI_BUSY";
  GooseWifiJob job={};
  if(!strcmp(op,"join")){
    job.operation=1;
    if(!decodeGooseWifiField(ssid,job.ssid,sizeof(job.ssid))||!job.ssid[0]||!password)return "ERR|WIFI_VALUE";
    if(strcmp(password,"-")&&(!decodeGooseWifiField(password,job.password,sizeof(job.password))||strlen(job.password)<8))return "ERR|WIFI_VALUE";
  }else if(!strcmp(op,"forget"))job.operation=2;
  else if(!strcmp(op,"test"))job.operation=3;
  else return "ERR|WIFI_COMMAND";
  if(!ensureGooseWifiWorker()){memset(&job,0,sizeof(job));return "ERR|WIFI_MEMORY";}
  setGooseWifiState(job.operation==1?1:job.operation==3?3:0);
  const bool queued=xQueueSend(wifiQueue,&job,0)==pdTRUE;memset(&job,0,sizeof(job));
  if(!queued){setGooseWifiState(state.phase,state.http,state.error,false);return "ERR|WIFI_BUSY";}
  return "OK|WIFI_QUEUED";
}

/** 主循环只记录状态变化，避免跨线程调用USB发送队列；无参数/返回值，不含SSID或密码。 */
static void pollGooseWifi(){
  static int last=-1,lastHttp=0,lastConnected=-1;
  if(const uint32_t epoch=pendingNetworkClock.exchange(0)){
    timeSynced=true;
    saveClockToRtc(time(nullptr));
    ++networkClockSyncs;
    gooseLog("[INFO] TIME_NETWORK epoch=%lu rtc=%d",static_cast<unsigned long>(epoch),rtcReady);
  }
  portENTER_CRITICAL(&wifiMux);
  const bool changed=loongMailboxDirty;
  if(changed){loongDisplayed=loongMailbox;loongMailboxDirty=false;}
  portEXIT_CRITICAL(&wifiMux);
  if(changed)gooseLog("[INFO] LOONG_RECEIVED sequence=%lu",static_cast<unsigned long>(loongDisplayed.sequence));
  // 最新Loong消息留在屏幕，直到服务器送来新序号；断网或旧TTL到期都不清空。
  const auto state=readGooseWifiState();const int connected=WiFi.status()==WL_CONNECTED;
  if(last!=state.phase||lastHttp!=state.http||lastConnected!=connected){
    last=state.phase;lastHttp=state.http;lastConnected=connected;
    gooseLog("[INFO] WIFI_STATE phase=%d connected=%d http=%d error=%d",last,connected,state.http,state.error);
  }
}
