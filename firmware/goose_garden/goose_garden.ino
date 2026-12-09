// 大鹅小院：离线七日护肤计划、RTC 时钟、估算电量与 BLE 手机控制。
#include "ST7305_U8g2.h"
#include "garden_assets.h"
#include <Wire.h>
#include <SensorPCF85063.hpp>
#include <Preferences.h>
#include <sys/time.h>
#include <time.h>
#include <stdarg.h>

static bool voiceTryLine(const char *line);
static bool voiceTxBusy();
static void voiceDrainTx();

/** 主循环日志统一走有界USB整行缓冲；format同printf，拥塞时丢日志，不阻塞或插入半行音频。 */
static void gooseLog(const char *format, ...) {
  char line[256];va_list args;va_start(args,format);vsnprintf(line,sizeof(line),format,args);va_end(args);
  size_t n=strlen(line);while(n && (line[n-1]=='\n'||line[n-1]=='\r'))line[--n]=0;voiceTryLine(line);
}

static ST7305_U8g2 lcd(11, 12, 5, 40, 41);
static SensorPCF85063 rtc;
static Preferences prefs;
static U8G2 *screen = nullptr;
static bool rtcReady = false, timeSynced = false;
static uint32_t networkClockSyncs = 0;
static uint32_t frameNumber = 0;
static int batteryLevel = 0;
// 允许解析语音开关/诊断，但默认不初始化音频，只有显式VOICE_ENABLE才启动麦克风。
static constexpr bool kVoiceEnabled = true;

/** 将已经校准的 UTC 时间转换成本地时间写入 RTC。只在主循环访问 I2C。 */
static void saveClockToRtc(time_t epoch) {
  if (!rtcReady) return;
  tm local = {}; localtime_r(&epoch, &local);
  rtc.setDateTime(local.tm_year + 1900, local.tm_mon + 1, local.tm_mday, local.tm_hour, local.tm_min, local.tm_sec);
  if (!prefs.getBool("rtc_synced", false)) prefs.putBool("rtc_synced", true);
}

/** 校时。epoch 为 UTC Unix 秒，saveRtc 表示是否保存 RTC/NVS；返回 void，不抛异常，失败状态写串口。 */
static void setClock(time_t epoch, bool saveRtc) {
  timeval tv = {epoch, 0}; settimeofday(&tv, nullptr); timeSynced = true;
  if (saveRtc) saveClockToRtc(epoch);
  gooseLog("[INFO] TIME_SYNC epoch=%lld rtc=%d", static_cast<long long>(epoch), rtcReady);
}

// BLE只调用主循环中的轻量语音控制入口；定义位于goose_voice.h，避免回调线程操作音频。
static String gooseVoiceControl(const char *operation);
static String gooseUsbHealth();
static String gooseFocusControl(const char *operation,const char *value);
static String gooseReminderControl(const char *operation,const char *value);
static bool saveReminderAudio();
static void requestPeckTest();
static void peckStatus();
static void dashboardStatus();
static void bearStatus();
static void petDiagnostics(const char *command);
static void bearSetTick(uint32_t value);
static void replayDashboardTheatre();
static size_t openReminderAudio();
static bool readReminderAudio(int16_t *out,size_t samples);
static void closeReminderAudio();
static void reminderSaved(bool okay);
#include "goose_ble.h"
#include "goose_voice.h"
#include "goose_reminders.h"
#include "goose_focus.h"
static GooseFocus focus;
static bool focusAlarmPending=false,focusAlarmRest=false;
static uint32_t focusAlarmAt=0;

/** 手机番茄钟命令，只在主循环执行；operation为get/press/reset/set，value仅set使用，返回真实状态。 */
static String gooseFocusControl(const char *operation,const char *value){
  focus.tick(millis());
  if(!strcmp(operation,"press"))focus.press(millis());
  else if(!strcmp(operation,"reset"))focus.cancel();
  else if(!strcmp(operation,"set")){
    uint32_t minutes=0;
    if(!unsignedNumber(value,minutes)||!focus.setMinutes(minutes))return "ERR|FOCUS_DURATION";
    prefs.putUChar("focus_min",focus.minutes);
  }else if(strcmp(operation,"get"))return "ERR|FOCUS_COMMAND";
  if(strcmp(operation,"get"))gooseLog("[INFO] FOCUS_BLE operation=%s phase=%d seconds=%lu",operation,int(focus.phase),static_cast<unsigned long>(focus.seconds()));
  return "OK|FOCUS|"+String(int(focus.phase))+"|"+String(focus.seconds())+"|"+String(focus.minutes);
}

/** 非阻塞读取校时及USB语音指令；无参数/返回值，无异常，超长整行丢弃，不执行任意命令。 */
static void readClockCommand() {
  if(voiceTxBusy())return; // 先送完上一条回执，再读取下一条命令，避免小TX缓冲丢确认。
  static char buffer[768]; static size_t used = 0; static bool overflow=false;
  // 每轮最多处理一条完整指令或768字节，持续串口输入也不能饿死屏幕。
  size_t budget=768;
  while (budget-- && Serial.available()) {
    const char ch = Serial.read();
    if (ch == '\n') {
      buffer[used] = '\0';
      // 开发诊断只走USB；正常KEY永远25分钟，测试缩短只用于验证同一到点路径。
      if(!overflow && !strcmp(buffer,"POMODORO_TEST")){focus.startTest(millis());gooseLog("[INFO] FOCUS_TEST seconds=3");used=0;return;}
      if(!overflow && !strcmp(buffer,"POMODORO_KEY")){focus.press(millis());used=0;return;}
      if(!overflow && !strcmp(buffer,"POMODORO_CANCEL")){focus.cancel();used=0;return;}
      if(!overflow && !strcmp(buffer,"POMODORO_STATUS")){gooseLog("[INFO] FOCUS_STATUS phase=%d seconds=%lu frame=%lu mic=%d worker_idle=%d",int(focus.phase),static_cast<unsigned long>(focus.seconds()),static_cast<unsigned long>(frameNumber),voiceMicOpen.load(),voiceWorkerIdle.load());used=0;return;}
      if(!overflow && !strncmp(buffer,"CLOUD_KEY ",10)){
        const bool queued=queueGooseLoongKey(buffer+10);memset(buffer,0,sizeof(buffer));used=0;
        gooseLog(queued?"CLOUD_KEY_QUEUED":"CLOUD_KEY_REJECTED");return;
      }
      if(!overflow && !strcmp(buffer,"CLOUD_STATUS")){
        gooseLog("CLOUD_STATUS ready=%d fetched=%d polls=%lu received=%lu drawn=%lu created=%lu heap=%u min_heap=%u stack=%u wifi=%d tls=%d",int(loongKeyReady.load()),loongFetchHttp.load(),static_cast<unsigned long>(loongPollCount.load()),static_cast<unsigned long>(loongDisplayed.sequence),static_cast<unsigned long>(loongDrawnSequence.load()),static_cast<unsigned long>(loongDisplayed.created),ESP.getFreeHeap(),ESP.getMinFreeHeap(),wifiWorker?unsigned(uxTaskGetStackHighWaterMark(wifiWorker)):0,int(WiFi.status()),loongTlsError.load());used=0;return;
      }
      if(!overflow && !strcmp(buffer,"CLOCK_STATUS")){
        gooseLog("CLOCK_STATUS synced=%d network_syncs=%lu epoch=%lld rtc=%d",timeSynced,
          static_cast<unsigned long>(networkClockSyncs),static_cast<long long>(time(nullptr)),rtcReady);
        used=0;return;
      }
      if(!overflow && !strcmp(buffer,"UI_STATUS")){dashboardStatus();used=0;return;}
      if(!overflow && (!strcmp(buffer,"PET_STATUS")||!strcmp(buffer,"PET_HELLO")||!strncmp(buffer,"FOCUS_PET_TICK ",15))){petDiagnostics(buffer);used=0;return;}
      if(!overflow && !strcmp(buffer,"BEAR_STATUS")){bearStatus();used=0;return;}
      if(!overflow && !strncmp(buffer,"BEAR_TICK ",10)){
        uint32_t value=0;if(unsignedNumber(buffer+10,value))bearSetTick(value);used=0;return;
      }
      if(!overflow && !strcmp(buffer,"THEATRE_REPLAY")){replayDashboardTheatre();used=0;return;}
      if(!overflow && !strcmp(buffer,"PECK_TEST")){requestPeckTest();used=0;return;}
      if(!overflow && !strcmp(buffer,"PECK_STATUS")){peckStatus();used=0;return;}
      if(!overflow && reminderCommand(buffer)){used=0;return;}
      if(!overflow && kVoiceEnabled && voiceCommand(buffer)) {used=0;return;}
      if (!overflow && strncmp(buffer, "TIME ", 5) == 0) {
        char *end = nullptr; const long long epoch = strtoll(buffer + 5, &end, 10);
        if (end != buffer + 5 && *end == '\0' && epoch >= 1577836800LL && epoch <= 4102444800LL)
          setClock(static_cast<time_t>(epoch), true);
        else gooseLog("[WARN] Invalid TIME command");
      }
      used = 0;overflow=false;return;
    } else if(ch!='\r') {if(used>=sizeof(buffer)-1)overflow=true;if(!overflow)buffer[used++]=ch;}
  }
}

/** 读取官方 GPIO4/ADC1_CH3 的三倍分压；无参数，返回估算 0..100%，无异常，充电中不保证容量精度。 */
static int readBattery() {
  uint32_t mv = 0; for (int i = 0; i < 8; ++i) mv += analogReadMilliVolts(4);
  const float volts = mv / 8.0f * 3.0f / 1000.0f;
  const int percent = constrain(static_cast<int>((volts - 3.0f) / 1.12f * 100.0f), 0, 100);
  gooseLog("[INFO] BATTERY volts=%.3f estimate=%d%%\n", volts, percent);
  return percent;
}

// 纯显示场景：Flash扫描线、星空与待办示例，不更改BLE和计划协议。
#include "goose_dashboard_scene.h"

/** 绘制实际日期时间与估算电量；无参数/返回值，无异常，未校时则明确显示占位。 */
static void drawStatus() {
  screen->setDrawColor(1); screen->setFont(u8g2_font_logisoso20_tn);
  char clockText[10] = "--:--"; tm local = {};
  if (timeSynced) {
    const time_t now = time(nullptr); localtime_r(&now, &local);
    snprintf(clockText, sizeof(clockText), "%02d:%02d", local.tm_hour, local.tm_min);
  }
  dashboardText(12,25,clockText);
  screen->setFont(u8g2_font_wqy12_t_gb2312);
  char text[64]; const char *days[] = {"日", "一", "二", "三", "四", "五", "六"};
  if (timeSynced) snprintf(text, sizeof(text), "%d/%d周%s", local.tm_mon + 1, local.tm_mday, days[local.tm_wday]);
  else snprintf(text, sizeof(text), "日期待校准");
  dashboardText(205,24,text);
  screen->drawFrame(350,15,26,10);screen->drawBox(377,18,2,4);
  screen->drawBox(353,18,batteryLevel*20/100,4);
  screen->setFont(u8g2_font_6x10_tf); snprintf(text, sizeof(text), "~%d%%", batteryLevel); dashboardText(317,24,text);
}

#include "goose_codex_display.h"

/** 专注全屏只画倒计时与鹅；使用既有图帧，无联网/分配/音频操作，无异常。 */
static void drawFocusFrame(){
  char text[12];const uint32_t seconds=focus.seconds();
  snprintf(text,sizeof(text),"%02lu:%02lu",static_cast<unsigned long>(seconds/60),static_cast<unsigned long>(seconds%60));
  screen->setFont(u8g2_font_logisoso62_tn);
  // 暂停时冒号慢闪，保留数字可读；只画同一行，不叠加任务或日期。
  if(focus.phase==GooseFocus::Paused && (millis()/900)%2)text[2]=' ';
  screen->drawStr((400-screen->getStrWidth(text))/2,132,text);
  drawFocusPets(focusPetTick);
}

/** 每轮推进KEY和提醒；无阻塞，音频忙最多等10秒，失败留日志，不循环重复播。 */
static void pollFocus(){
  const auto previous=focus.phase;const uint32_t now=millis();
  focus.button(digitalRead(18)==LOW,now);
  if(focus.phase!=previous)gooseLog("[INFO] FOCUS_PHASE from=%d to=%d seconds=%lu",int(previous),int(focus.phase),static_cast<unsigned long>(focus.seconds()));
  if(focus.takeAlarm()){focusAlarmPending=true;focusAlarmAt=now;focusAlarmRest=focus.phase==GooseFocus::BreakDone;gooseLog("[INFO] FOCUS_EXPIRED rest=%d",focusAlarmRest);}
  if(focus.phase==GooseFocus::Idle){focusAlarmPending=false;reminderActive.store(false);}
  if(focusAlarmPending){
    if(goosePlayReminder(focusAlarmRest))focusAlarmPending=false;
    else if(now-focusAlarmAt>10000){focusAlarmPending=false;gooseLog("[ERROR] FOCUS_AUDIO busy; reminder skipped");}
  }
}

#include "goose_peck.h"

/** USB单次动画诊断；沿用实际动画入口，专注时拒绝，不改变任何Codex计时记录。 */
static void requestPeckTest(){
  if(focus.phase!=GooseFocus::Idle||peckActive){gooseLog("[WARN] PECK_TEST busy");return;}
  peckActive=true;peckSoundSent=false;peckStarted=millis();peckLastFrame=peckStarted-67;peckWorstDraw=0;
  gooseLog("[INFO] PECK_START source=usb_test mic=0");
}
/** USB只读诊断；无参数/返回值，提供动画、麦克风、内存和帧号，不访问codec。 */
static void peckStatus(){gooseLog("[INFO] PECK_STATUS active=%d frame=%lu mic=%d psram=%u",peckActive,static_cast<unsigned long>(frameNumber),voiceMicOpen.load(),ESP.getFreePsram());}

/** 合成一帧；无参数/返回值，无异常。保持已验证的反色，沿用官方屏幕电压及初始化时序。 */
static void drawGardenFrame() {
  const uint32_t drawStarted=millis();
  const size_t bytes=static_cast<size_t>(screen->getBufferTileWidth())*screen->getBufferTileHeight()*8;
  if(peckActive&&peckBackground){memcpy(screen->getBufferPtr(),peckBackground,bytes);drawGoosePeck(millis());}
  else {
  screen->clearBuffer(); screen->setBitmapMode(1); screen->setDrawColor(1);
  const uint32_t phase = frameNumber % 124; const bool right = phase < 48;
  int x = 73, frame = 0; const char *speech;
  if (phase < 96) {
    const int step = right ? phase : 95 - phase;
    x += (step * 162 + 23) / 47; frame = (right ? 0 : 8) + frameNumber % 8;
    speech = right ? "去池塘边溜达一下。" : "回家看看，嘎。";
  } else if (phase < 108) {
    frame = 16 + (phase - 96) % 4; speech = "嘎！伸个懒腰。";
  } else {
    frame = 20 + (phase - 108) % 8; speech = "瞅瞅，有啥好吃的？";
  }
  if(manualAction>=0 && static_cast<int32_t>(manualUntil-millis())>0) {
    const uint32_t step=(millis()-manualAt)/450;
    if(manualAction==0){frame=16+step%4;speech="嘎！伸个懒腰。";}
    else if(manualAction==1){frame=20+step%8;speech="瞅瞅，有啥好吃的？";}
    else if(manualAction==2){frame=step%8;x=73+(step%18)*9;speech="去池塘边溜达一下。";}
    else {frame=0;speech="歇会儿，陪着你。";}
  } else manualAction=-1;
  // Codex同步不改变动画节奏；只绘制固定四槽位，掉线后清空任务，护肤只在23点显示。
  tm local={};if(timeSynced){const time_t now=time(nullptr);localtime_r(&now,&local);}
  if(focus.phase!=GooseFocus::Idle)drawFocusFrame();
  else drawCodexDashboard(frame,x,timeSynced&&local.tm_hour>=23,!peckActive);
  if(peckActive){
    peckBackground=static_cast<uint8_t*>(ps_malloc(bytes));
    if(!peckBackground){gooseLog("[ERROR] PECK_BACKGROUND allocation failed");stopGoosePeck();return;}
    memcpy(peckBackground,screen->getBufferPtr(),bytes);
    // 从当时完整鹅框推导透明身体边界，变大动画接续船舷窗或步行鹅，不再跳回旧小院坐标。
    const int gf=dashboardGooseFrame;int x0=108,y0=117,x1=0,y1=0;
    for(int sy=0;sy<117;++sy)for(int sx=0;sx<108;++sx)if(pgm_read_byte(goose_mask[gf]+sy*14+sx/8)&(1<<(sx%8))){x0=min(x0,sx);x1=max(x1,sx);y0=min(y0,sy);y1=max(y1,sy);}
    peckOriginX=dashboardGooseX+(x0+x1+1)*dashboardGooseW/216;
    peckOriginY=dashboardGooseY+(y1+1)*dashboardGooseH/117;
    peckOriginH=max(8,(y1-y0+1)*dashboardGooseH/117);peckOriginFrame=gf<20?gf:0;
    drawGoosePeck(millis());
  }
  }
  uint8_t *buffer = screen->getBufferPtr();
  for (size_t i = 0; i < bytes; ++i) buffer[i] ^= 0xFF;
  screen->sendBuffer();
  const uint32_t cost=millis()-drawStarted;dashboardWorstDraw=max(dashboardWorstDraw,cost);
  if(peckActive)peckWorstDraw=max(peckWorstDraw,cost);
}

/** USB开发诊断只选择已导出动画；command为固定命令，不改变录音/提醒内容/已保存配置。 */
static void petDiagnostics(const char *command){
  if(!strcmp(command,"PET_HELLO")&&focus.phase==GooseFocus::Idle&&!peckActive){petHelloTick=0;theatreLastClock=millis();}
  if(!strncmp(command,"FOCUS_PET_TICK ",15)&&focus.phase!=GooseFocus::Idle){uint32_t value=0;if(unsignedNumber(command+15,value))focusPetTick=value%136;}
  const auto &p=focusPetFrames[focusPetTick];
  gooseLog("[INFO] PET_STATUS hello=%d focus_tick=%u stage=%u gf=%u bf=%u spin=%u",petHelloTick,focusPetTick,p.stage,p.gf,p.bf,p.spin);
}

/** USB只读状态；记录节拍/最慢绘制/麦克风，不读写计划或音频；无异常。 */
static void dashboardStatus(){
  gooseLog("[INFO] UI_STATUS version=wifi-pet-v6-pages frame=%lu theatre=%lu worst_ms=%lu mic=%d focus=%d heap=%u psram=%u codex=%u online=%d",
    static_cast<unsigned long>(frameNumber),static_cast<unsigned long>(theatreTick),static_cast<unsigned long>(dashboardWorstDraw),voiceMicOpen.load(),int(focus.phase),ESP.getFreeHeap(),ESP.getFreePsram(),codexReceiver.snapshot.count,codexReceiver.online(millis()));
}
/** 读取熊播放位置；仅USB诊断，无参数返回值，不接触消息/时间/麦克风。 */
static void bearStatus(){
  const auto pose=GooseBear::pose(loongBearTick);
  gooseLog("[INFO] BEAR_STATUS tick=%u scene=%u frame=%u dx=%d",loongBearTick,pose.scene,pose.frame,pose.dx);
}
/** 手动定位节拍以核对全部动作；value取模周期，专注/啄屏时拒绝，不改变正常450ms节拍。 */
static void bearSetTick(uint32_t value){
  if(peckActive||focus.phase!=GooseFocus::Idle){gooseLog("[WARN] BEAR_TICK busy");return;}
  loongBearTick=value%kLoongBearPeriod;bearStatus();
}
/** USB单次重播；仅空闲且没有啄屏时接受，不改变任务或番茄钟。 */
static void replayDashboardTheatre(){
  if(peckActive||focus.phase!=GooseFocus::Idle){gooseLog("[WARN] THEATRE_REPLAY busy");return;}
  theatreTick=0;theatreLastClock=millis();gooseLog("[INFO] THEATRE_REPLAY start");
}

/** 初始化屏幕/RTC/ADC/BLE；音频由显式开关控制，无参数/返回值，外设失败通过日志报告。 */
void setup() {
  // 接收缓冲覆盖完整USB命令；发送等待设为1ms，电脑不读日志时不能长期拖住屏幕。
  Serial.setRxBufferSize(8192);
#if ARDUINO_USB_MODE == 1
  Serial.setTxBufferSize(4096);
#endif
  Serial.begin(115200); Serial.setTxTimeoutMs(1); delay(300);
  gooseLog("[INFO] GOOSE_GARDEN boot; UI=wifi-pet-v6-pages; theme=light");
  setenv("TZ", "CST-8", 1); tzset(); prefs.begin("goose-ui", false);
  focus.setMinutes(prefs.getUChar("focus_min",25)==30?30:25);
  rtcReady = rtc.begin(Wire, 13, 14);
  if (rtcReady && prefs.getBool("rtc_synced", false) && rtc.isClockIntegrityGuaranteed()) {
    const RTC_DateTime saved = rtc.getDateTime(); tm local = {};
    local.tm_year = saved.getYear() - 1900; local.tm_mon = saved.getMonth() - 1; local.tm_mday = saved.getDay();
    local.tm_hour = saved.getHour(); local.tm_min = saved.getMinute(); local.tm_sec = saved.getSecond();
    if (saved.getYear() >= 2026 && saved.getYear() <= 2099) setClock(mktime(&local), false);
  }
  gooseLog("[INFO] RTC ready=%d synced=%d\n", rtcReady, timeSynced);
  analogReadResolution(12); analogSetPinAttenuation(4, ADC_11db); batteryLevel = readBattery();
  // 官方KEY为GPIO18低电平有效；BOOT(GPIO0)保留下载用途。
  pinMode(18,INPUT_PULLUP);
  beginReminder();
  codexReceiver.seedPecks(prefs.getUInt("peck_seq",0));
  beginGooseBle();
  dashboardStarSeed=esp_random();theatreLastClock=millis();
  lcd.begin(0, U8G2_R1); screen = lcd.getU8g2(); drawGardenFrame();
  beginGooseWifi();
  gooseLog("[INFO] GOOSE_GARDEN FRAME_SENT; animation=28frames; theme=light");
  gooseLog("[INFO] VOICE_DISABLED audio_task=0 microphone=not_initialized; usb_upload=incremental");
}

/** 每 450ms 更新动画、每 30 秒采样电池，持续接受校时；无参数/返回值，无预期异常。 */
void loop() {
  static uint32_t lastFrame = 0, lastBattery = 0, lastFocusSecond=UINT32_MAX;
  static GooseFocus::Phase lastFocusPhase=GooseFocus::Idle;
  voiceDrainTx(); readClockCommand(); pollGooseBle(); pollGooseWifi(); if(kVoiceEnabled)pollGooseVoice(); pollReminderUpload(); pollFocus(); const uint32_t now = millis();
  const bool wasPecking=peckActive;pollGoosePeck(now);
  if (now - lastBattery >= 30000) {
    batteryLevel = readBattery(); lastBattery = now;
    gooseLog("[INFO] GOOSE_GARDEN alive frame=%lu timeSynced=%d\n", static_cast<unsigned long>(frameNumber), timeSynced);
  }
  const bool animationDue=now-lastFrame>=450;
  const bool focusChanged=focus.phase!=lastFocusPhase || (focus.phase!=GooseFocus::Idle && focus.seconds()!=lastFocusSecond);
  if(focusChanged&&((lastFocusPhase==GooseFocus::Idle&&focus.phase==GooseFocus::Focus)||(lastFocusPhase==GooseFocus::Done&&focus.phase==GooseFocus::Break)))focusPetTick=0;
  if(animationDue){if(!peckActive){++frameNumber;if(focus.phase==GooseFocus::Focus||focus.phase==GooseFocus::Break)focusPetTick=(focusPetTick+1)%136;if(focus.phase==GooseFocus::Idle)loongBearTick=(loongBearTick+1)%kLoongBearPeriod;}lastFrame+=450;if(now-lastFrame>=450)lastFrame=now;}
  const bool theatreDue=pollDashboardTheatre(now,focus.phase==GooseFocus::Idle&&!peckActive&&manualAction<0);
  const bool peckDue=peckActive&&now-peckLastFrame>=67;
  if((!peckActive&&(animationDue||theatreDue))||focusChanged||peckDue||(wasPecking&&!peckActive)){
    if(peckActive)peckLastFrame=now;
    drawGardenFrame();lastFocusSecond=focus.seconds();lastFocusPhase=focus.phase;
    if(focusChanged&&focus.phase!=GooseFocus::Idle)gooseLog("[INFO] FOCUS_TICK seconds=%lu ms=%lu",static_cast<unsigned long>(focus.seconds()),static_cast<unsigned long>(millis()));
  }
  delay(2);
}
