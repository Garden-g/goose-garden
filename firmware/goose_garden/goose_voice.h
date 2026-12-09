#pragma once
#include "src/ExternLib/codec_board/codec_init.h"
#include "src/ExternLib/codec_board/codec_board.h"
#include <mbedtls/base64.h>
#include <atomic>
#include "hal/usb_serial_jtag_ll.h"
#include "goose_upload.h"
#include "goose_reminder_assets.h"

// 主循环独占会话/协议状态；音频线程独占codec。两个线程仅用固定队列和原子取消标志通信。
static constexpr size_t kVoiceSamples=16000*7, kPlaybackSamples=16000*25;
static int16_t *voiceCapture=nullptr,*voicePlayback=nullptr;
static esp_codec_dev_handle_t voiceInput=nullptr,voiceOutput=nullptr;
static bool voiceReady=false,voiceHost=false,voiceDiagnostic=false;
static uint32_t voiceHeartbeat=0,voiceId=0,voiceAt=0,voiceStageAt=0;
static uint32_t voiceBleOwner=0;
static bool voiceFromBle=false;
static bool voiceAwaitArm=false;
static const char *voiceState="IDLE",*voiceSpeech=nullptr;
static size_t voiceCaptured=0,voicePlayUsed=0,voicePlayExpected=0;
static uint32_t voiceTransferAt=0;
static GooseUpload voiceUpload;
static char voiceHeader[720]={};
static std::atomic<uint32_t> voiceActiveId{0},voiceHostLease{0};
static std::atomic<bool> voiceWorkerIdle{true},voiceMicOpen{false};
static std::atomic<int> voiceVolume{90};
// 离线到点提醒复用同一个worker，不创建第二条音频线程，也不需要Mac租约。
static std::atomic<bool> reminderActive{false};
static uint32_t reminderAt=0;
static constexpr uint32_t kReminderId=UINT32_MAX,kPeckId=UINT32_MAX-2;
static std::atomic<bool> peckAudioActive{false};
static uint32_t peckAudioAt=0;
// 仅保存最后一次音频失败阶段/错误码；worker写、主循环读，不跨线程写USB。
static std::atomic<int> audioFailureStage{0},audioFailureCode{0};
enum class AudioWork { Listen, Output, Play, Reminder, SaveReminder, Peck };
struct VoiceJob {AudioWork work;uint32_t id;size_t samples;};
enum class AudioResult { Ready, OutputReady, Captured, NoSpeech, Played, Failed, Stopped, Saved };
struct VoiceEvent {AudioResult result;uint32_t id;size_t samples;};
static QueueHandle_t voiceJobs=nullptr,voiceEvents=nullptr;
static char voiceTxLine[768];
static size_t voiceTxSize=0,voiceTxSent=0;

/** 当前有无未完成USB整行；主循环独占，返回bool，不等待/不抛异常。 */
static bool voiceTxBusy(){return voiceTxSent<voiceTxSize;}

/** 每轮最多送64字节至TinyUSB/HWCDC；无空间直接返回，半行保留，绝不等待电脑。 */
static void voiceDrainTx(){
  if(!voiceTxBusy())return;
  const int free=Serial.availableForWrite();if(free<=0)return;
  const size_t n=min(size_t(64),min(size_t(free),voiceTxSize-voiceTxSent));
  voiceTxSent+=Serial.write(reinterpret_cast<uint8_t*>(voiceTxLine)+voiceTxSent,n);
  if(voiceTxSent==voiceTxSize)voiceTxSent=voiceTxSize=0;
}

/** 开发只读诊断：从独立BLE通道读取USB队列/FIFO/中断状态；不触碰音频、不清队列、无异常。 */
static String gooseUsbHealth() {
#if ARDUINO_USB_MODE == 1
  return "OK|USB|"+String(frameNumber)+"|"+String(Serial.availableForWrite())+"|"+String(usb_serial_jtag_ll_txfifo_writable())+"|"+String(usb_serial_jtag_ll_get_intraw_mask())+"|"+String(usb_serial_jtag_ll_get_intr_ena_status())+"|"+String(millis()-voiceHeartbeat)+"|"+voiceState;
#else
  return "OK|USB_OTG|"+String(frameNumber)+"|"+String(Serial.availableForWrite())+"|"+String(voiceTxSize-voiceTxSent)+"|"+String(millis()-voiceHeartbeat)+"|"+voiceState;
#endif
}

/** 将完整ASCII行放入单槽固定缓冲；返回是否已接受，队满返回false，不插入其它半行。 */
static bool voiceTryLine(const char *line) {
  const size_t n=strlen(line);
  if(voiceTxBusy()||n+1>=sizeof(voiceTxLine))return false;
  memcpy(voiceTxLine,line,n);voiceTxLine[n]='\n';voiceTxSize=n+1;voiceTxSent=0;
  voiceDrainTx();return true;
}

/** 查询是否仍在本轮处理中；不访问codec，不抛异常。终态保留给App读取，但不会自动重新收音。 */
static bool voiceIsBusy() {
  return !strcmp(voiceState,"STARTING")||!strcmp(voiceState,"LISTENING")||!strcmp(voiceState,"THINKING")||!strcmp(voiceState,"PLAYING");
}

/** 主循环切换可见状态；state取固定ASCII字面量，speech为屏幕短句/空指针，无异常。 */
static void voiceSetState(const char *state,const char *speech=nullptr) {
  voiceState=state;voiceSpeech=speech;voiceStageAt=millis();
  char line[100];snprintf(line,sizeof(line),"[INFO] VOICE_STATE id=%lu state=%s",static_cast<unsigned long>(voiceId),state);voiceTryLine(line);
}

/** 主循环取消本轮；state为终态，立即撤销录音/播放权限，worker至多等一次有限I2S调用返回。 */
static void voiceFinish(const char *state) {
  voiceAwaitArm=false;voiceActiveId.store(0);voiceCaptured=0;voicePlayExpected=voicePlayUsed=0;voiceUpload.cancel();
  voiceSetState(state);voiceDiagnostic=false;
}

/** 音频线程检查会话及主机租约；id为当前任务编号，返回是否可继续，无等待/异常。 */
static bool voiceJobLive(uint32_t id) {
  if(id==kPeckId)return peckAudioActive.load();
  if(id==kReminderId)return reminderActive.load();
  return voiceActiveId.load()==id && millis()-voiceHostLease.load()<=10000;
}

/** 向主循环投递结果；固定队列不等待，极端队满时由主循环会话超时兜底，不直接写USB。 */
static void voiceEvent(AudioResult result,uint32_t id,size_t samples=0) {
  VoiceEvent event={result,id,samples};xQueueSend(voiceEvents,&event,0);
}

/** 在worker内懒加载既有音频驱动；不分配录音/回复大缓冲，不打开录音codec，失败返回false。 */
static bool voiceInitCodec() {
  if(voiceInput && voiceOutput)return true;
  set_codec_board_type("S3_RLCD_4_2");codec_init_cfg_t cfg={};
  cfg.in_mode=CODEC_I2S_MODE_TDM;cfg.out_mode=CODEC_I2S_MODE_TDM;
  const int initResult=init_codec(&cfg);
  if(initResult!=0){audioFailureStage.store(1);audioFailureCode.store(initResult);return false;}
  voiceInput=get_record_handle();voiceOutput=get_playback_handle();
  if(!voiceInput||!voiceOutput){audioFailureStage.store(2);audioFailureCode.store((voiceInput?1:0)|(voiceOutput?2:0));}
  return voiceInput && voiceOutput;
}

/** worker内释放音频句柄与内部DMA；保留共享I2C和PSRAM语音数据，无参数/返回值。
 * 仅关闭codec不会归还DMA，长期占用会让云端TLS申请失败。每次任务结束后释放，
 * 下次显式录音/播放再懒加载；不创建线程，不改麦克风开关或提醒内容。
 */
static void voiceReleaseCodec() {
  deinit_codec_keep_i2c();voiceInput=nullptr;voiceOutput=nullptr;
}

/** 唯一音频worker：只处理显式单次任务；arg未使用，永不返回。驱动操作不进入UI线程。 */
static void voiceAudioTask(void *arg) {
  VoiceJob job;int16_t stereo[640];
  for(;;) {
    // 无点击时线程阻塞在队列，不采集、不推理、不周期检测声音。
    if(xQueueReceive(voiceJobs,&job,portMAX_DELAY)!=pdTRUE)continue;
    AudioResult result=AudioResult::Failed;size_t captured=0;audioFailureStage.store(0);audioFailureCode.store(0);
    if(job.work==AudioWork::SaveReminder){
      const bool saved=saveReminderAudio();voiceWorkerIdle.store(true);voiceEvent(saved?AudioResult::Saved:AudioResult::Failed,kReminderId-1);continue;
    }
    esp_codec_dev_sample_info_t format={};format.sample_rate=16000;format.channel=2;format.bits_per_sample=16;
    // 只有真实语音对话才分配大缓冲；提醒逐块从Flash读，使用栈上原有1280字节。
    bool buffersReady=true;
    if(job.work!=AudioWork::Reminder&&job.work!=AudioWork::Peck){
      if(!voiceCapture)voiceCapture=static_cast<int16_t*>(ps_malloc(kVoiceSamples*2));
      if(!voicePlayback)voicePlayback=static_cast<int16_t*>(ps_malloc(kPlaybackSamples*2));
      buffersReady=voiceCapture && voicePlayback;
    }
    if(buffersReady && voiceJobLive(job.id) && voiceInitCodec()) {
      if(job.work==AudioWork::Listen && esp_codec_dev_open(voiceInput,&format)==0) {
        voiceMicOpen.store(true);esp_codec_dev_set_in_gain(voiceInput,30);
        // 清掉启动DMA中的旧样本；主机或App取消时不再读取下一帧。
        for(int n=0;n<3 && voiceJobLive(job.id);++n)esp_codec_dev_read(voiceInput,stereo,sizeof(stereo));
        // 每次重新开输入都有短暂模拟电路/DMA瞬态；先用300ms中位数估计底噪，再提示用户开口。
        // 中位数不易被一次敲击或启动尖峰抬高，避免“刚点完就误判说完”或一直听不到起音。
        int levels[15]={};int calibrated=0;
        for(;calibrated<15 && voiceJobLive(job.id);++calibrated){
          if(esp_codec_dev_read(voiceInput,stereo,sizeof(stereo))!=0)break;
          int64_t sum=0;for(int i=0;i<320;++i)sum+=abs(int(stereo[i*2]));
          int pos=calibrated,value=sum/320;while(pos>0 && levels[pos-1]>value){levels[pos]=levels[pos-1];--pos;}levels[pos]=value;vTaskDelay(1);
        }
        if(voiceJobLive(job.id)&&calibrated==15)voiceEvent(AudioResult::Ready,job.id);
        const uint32_t began=millis();size_t used=0;int loud=0,quiet=0;bool speech=false;float noise=calibrated?max(30,levels[calibrated/2]):100;
        result=calibrated==15?AudioResult::NoSpeech:AudioResult::Failed;
        while(calibrated==15 && voiceJobLive(job.id) && millis()-began<12000) {
          if(esp_codec_dev_read(voiceInput,stereo,sizeof(stereo))!=0){result=AudioResult::Failed;break;}
          int64_t sum=0;for(int i=0;i<320;++i)sum+=abs(int(stereo[i*2]));const int level=sum/320;
          if(!speech) {
            if(millis()-began>=5000)break; // 没说话最多等5秒，绝不回到永久音量监听。
            loud=level>max(280,int(noise*3.5f))?loud+1:0;
            if(!loud)noise=noise*.98f+level*.02f;
            if(used+320>3200){memmove(voiceCapture,voiceCapture+320,(used-320)*2);used-=320;}
            for(int i=0;i<320;++i)voiceCapture[used++]=stereo[i*2];
            if(loud>=3)speech=true;
          } else {
            for(int i=0;i<320 && used<kVoiceSamples;++i)voiceCapture[used++]=stereo[i*2];
            quiet=level>max(180,int(noise*2))?0:quiet+1;
            if(quiet>=35 || used>=kVoiceSamples){captured=used;result=AudioResult::Captured;break;}
          }
          vTaskDelay(1); // 即使DMA积压也让出CPU；低优先级任务不能忙跑。
        }
        // 收完这一句立即关闭输入codec/I2S输入方向，等待云端/播放阶段不读麦克风。
        esp_codec_dev_close(voiceInput);voiceMicOpen.store(false);
      } else if(job.work!=AudioWork::Listen) {
        const int openResult=esp_codec_dev_open(voiceOutput,&format);
        if(openResult!=0){audioFailureStage.store(3);audioFailureCode.store(openResult);voiceReleaseCodec();voiceWorkerIdle.store(true);voiceEvent(AudioResult::Failed,job.id);continue;}
        esp_codec_dev_set_out_vol(voiceOutput,voiceVolume.load());
        result=job.work==AudioWork::Output?AudioResult::OutputReady:AudioResult::Played;
        if(job.work==AudioWork::Play || job.work==AudioWork::Reminder || job.work==AudioWork::Peck) {
          const bool reminder=job.work==AudioWork::Reminder;
          const bool peck=job.work==AudioWork::Peck;
          const int16_t *pcm=peck?goosePeckReminder:reminder?(job.samples?gooseBreakReminder:gooseFocusReminder):voicePlayback;
          size_t samples=peck?sizeof(goosePeckReminder)/2:reminder?(job.samples?sizeof(gooseBreakReminder)/2:sizeof(gooseFocusReminder)/2):job.samples;
          const size_t storedSamples=reminder&&!job.samples?openReminderAudio():0;
          if(storedSamples)samples=storedSamples;
          for(size_t p=0;p<samples;p+=320) {
            if(!voiceJobLive(job.id)){result=AudioResult::Stopped;break;}
            const size_t n=min(size_t(320),samples-p);
            if(storedSamples){
              if(!readReminderAudio(stereo,n)){result=AudioResult::Failed;break;}
              // 倒序原地展开单声道，不另建缓冲，也不覆盖尚未读取的样本。
              for(size_t i=n;i>0;--i)stereo[(i-1)*2]=stereo[(i-1)*2+1]=stereo[i-1];
            }else for(size_t i=0;i<n;++i)stereo[i*2]=stereo[i*2+1]=pcm[p+i];
            const int writeResult=esp_codec_dev_write(voiceOutput,stereo,n*4);
            if(writeResult!=0){audioFailureStage.store(4);audioFailureCode.store(writeResult);result=AudioResult::Failed;break;}
            vTaskDelay(1);
          }
        }
        if(job.work==AudioWork::Reminder)closeReminderAudio();
        esp_codec_dev_close(voiceOutput);
      }
    }
    if(!voiceJobLive(job.id))result=AudioResult::Stopped;
    // 连初始化失败也清理部分资源；绝不让失败留下常驻DMA或失效句柄。
    voiceReleaseCodec();
    // 写入结果后才交还缓冲所有权；主循环看到事件时可安全使用捕获的音频。
    voiceWorkerIdle.store(true);voiceEvent(result,job.id,captured);
  }
}

/** 主循环懒建固定队列和低优先级worker；不初始化硬件，返回是否成功，不抛异常。 */
static bool voiceEnsureWorker() {
  if(voiceJobs)return true;
  voiceEvents=xQueueCreate(8,sizeof(VoiceEvent));voiceJobs=xQueueCreate(1,sizeof(VoiceJob));
  if(!voiceEvents||!voiceJobs){if(voiceEvents)vQueueDelete(voiceEvents);if(voiceJobs)vQueueDelete(voiceJobs);voiceEvents=voiceJobs=nullptr;return false;}
  if(xTaskCreatePinnedToCore(voiceAudioTask,"goose-audio",6144,nullptr,1,nullptr,0)!=pdPASS){vQueueDelete(voiceJobs);vQueueDelete(voiceEvents);voiceJobs=voiceEvents=nullptr;return false;}
  return true;
}

/** 投递一个音频任务；只有worker已空闲才能获取缓冲所有权，返回是否接受，不等待。 */
static bool voiceQueue(AudioWork work,size_t samples=0) {
  if(!voiceWorkerIdle.load()||!voiceEnsureWorker())return false;
  voiceWorkerIdle.store(false);VoiceJob job={work,voiceId,samples};
  if(xQueueSend(voiceJobs,&job,0)==pdTRUE)return true;
  voiceWorkerIdle.store(true);return false;
}

/** 保存配置音频的worker入队；无参数，返回是否接管上传缓冲，不等待或初始化codec。 */
static bool queueReminderSave(){
  if(!voiceWorkerIdle.load()||voiceIsBusy()||!voiceEnsureWorker())return false;
  voiceWorkerIdle.store(false);VoiceJob job={AudioWork::SaveReminder,kReminderId-1,0};
  if(xQueueSend(voiceJobs,&job,0)==pdTRUE)return true;
  voiceWorkerIdle.store(true);return false;
}

/** 请求播放固定离线提醒；rest表示休息结束，返回是否入队。忙时false，由番茄钟短时重试；不等待。 */
static bool goosePlayReminder(bool rest) {
  if(voiceIsBusy()||!voiceWorkerIdle.load()||!voiceEnsureWorker())return false;
  reminderAt=millis();reminderActive.store(true);voiceWorkerIdle.store(false);
  VoiceJob job={AudioWork::Reminder,kReminderId,rest?size_t(1):size_t(0)};
  if(xQueueSend(voiceJobs,&job,0)==pdTRUE){gooseLog("[INFO] FOCUS_AUDIO queued rest=%d mic=0",rest);return true;}
  reminderActive.store(false);voiceWorkerIdle.store(true);return false;
}

/** 请求播放已缓存豆包“又在摸鱼”；返回是否入队，不读麦克风、不分配录音缓冲，忙时跳过。 */
static bool goosePlayPeck(){
  if(voiceIsBusy()||!voiceWorkerIdle.load()||!voiceEnsureWorker())return false;
  peckAudioAt=millis();peckAudioActive.store(true);voiceWorkerIdle.store(false);
  VoiceJob job={AudioWork::Peck,kPeckId,0};
  if(xQueueSend(voiceJobs,&job,0)==pdTRUE){gooseLog("[INFO] PECK_AUDIO queued mic=0");return true;}
  peckAudioActive.store(false);voiceWorkerIdle.store(true);return false;
}

/** BLE语音控制：start/status/cancel。返回ASCII回执；仅主循环调用，不做codec/I2S/网络操作。 */
static String gooseVoiceControl(const char *operation) {
  if(!strcmp(operation,"status"))return "OK|VOICE|"+String(voiceId)+"|"+voiceState+"|"+String(voiceHost && millis()-voiceHeartbeat<6000);
  if(!strcmp(operation,"cancel")){voiceFinish("CANCELLED");return "OK|VOICE|"+String(voiceId)+"|CANCELLED|1";}
  if(strcmp(operation,"start"))return "ERR|VOICE_COMMAND";
  if(!voiceHost || millis()-voiceHeartbeat>=6000)return "ERR|VOICE_HOST_OFFLINE";
  if(voiceIsBusy()||!voiceWorkerIdle.load()||voiceDiagnostic)return "ERR|VOICE_BUSY";
  ++voiceId;if(!voiceId)++voiceId;voiceAt=millis();voiceActiveId.store(voiceId);
  voiceFromBle=true;voiceBleOwner=bleGeneration;
  voiceAwaitArm=true;
  voiceSetState("STARTING","准备听你说话。");
  // 点击只建立会话；收到Mac从USB回传的同编号ARM后才真正创建/启动音频任务。
  return "OK|VOICE|"+String(voiceId)+"|STARTING|1";
}

/** 主循环每次最多处理一个音频事件、一条上传包；所有等待都有期限，UI继续运行，无异常。 */
static void pollGooseVoice() {
  const uint32_t now=millis();VoiceEvent event;
  const bool received=voiceEvents && xQueueReceive(voiceEvents,&event,0)==pdTRUE;
  if(received && event.id==kPeckId){peckAudioActive.store(false);gooseLog("[INFO] PECK_AUDIO result=%d mic=%d fail_stage=%d fail_code=%d",int(event.result),voiceMicOpen.load(),audioFailureStage.load(),audioFailureCode.load());}
  if(peckAudioActive.load()&&now-peckAudioAt>8000){peckAudioActive.store(false);gooseLog("[ERROR] PECK_AUDIO timeout");}
  if(received && event.id==kReminderId-1)reminderSaved(event.result==AudioResult::Saved);
  if(received && event.id==kReminderId){
    reminderActive.store(false);gooseLog("[%s] FOCUS_AUDIO result=%d frame=%lu mic=%d",event.result==AudioResult::Played?"INFO":"ERROR",int(event.result),static_cast<unsigned long>(frameNumber),voiceMicOpen.load());
  }
  if(reminderActive.load() && now-reminderAt>13000){reminderActive.store(false);gooseLog("[ERROR] FOCUS_AUDIO timeout; UI remains active");}
  if(received && event.id==voiceId && voiceActiveId.load()==voiceId) {
    voiceReady=true;
    if(event.result==AudioResult::Ready)voiceSetState("LISTENING","我在听，请说吧。");
    else if(event.result==AudioResult::OutputReady)voiceSetState("THINKING","准备说话。");
    else if(event.result==AudioResult::Captured){voiceCaptured=event.samples;voiceSetState("THINKING","听到了，等我一下。");}
    else if(event.result==AudioResult::NoSpeech)voiceFinish("NO_SPEECH");
    else if(event.result==AudioResult::Played)voiceFinish("DONE");
    else voiceFinish("ERROR");
  }
  if(voiceIsBusy() && ((!voiceHost || now-voiceHeartbeat>10000) || (voiceFromBle && (!bleConnected||voiceBleOwner!=bleGeneration))))voiceFinish("CANCELLED");
  if(voiceIsBusy() && (now-voiceAt>65000 || (!strcmp(voiceState,"STARTING") && now-voiceStageAt>12000) || (!strcmp(voiceState,"LISTENING") && now-voiceStageAt>13000)))voiceFinish("TIMEOUT");
  if(voicePlayExpected && now-voiceTransferAt>8000)voiceFinish("ERROR");
  if(voiceUpload.expired(now,voiceHost && now-voiceHeartbeat<=10000)){voiceFinish("ERROR");voiceTryLine("VOICE_ABORT");}
  if(voiceCaptured && voiceUpload.stage==GooseUpload::Idle) {
    size_t used=snprintf(voiceHeader,sizeof(voiceHeader),"VOICE_START %u %lld %lu ",unsigned(voiceCaptured*2),static_cast<long long>(timeSynced?time(nullptr):0),static_cast<unsigned long>(voiceId));
    if(timeSynced && savedLength){const time_t epoch=time(nullptr);tm local={};localtime_r(&epoch,&local);const int day=(local.tm_wday+6)%7;
      for(int i=0;i<weeklyPlan.counts[day];++i){if(i)voiceHeader[used++]=',';for(const char *p=weeklyPlan.names[day][i];*p && used+2<sizeof(voiceHeader);++p)used+=snprintf(voiceHeader+used,sizeof(voiceHeader)-used,"%02x",uint8_t(*p));}}
    voiceHeader[used]=0;voiceUpload.begin(voiceCaptured*2,now);
  }
  if(voiceUpload.stage!=GooseUpload::Idle) {
    bool sent=false;
    if(voiceUpload.stage==GooseUpload::Header)sent=voiceTryLine(voiceHeader);
    else if(voiceUpload.stage==GooseUpload::Data){unsigned char encoded[164];size_t n=0;const uint8_t *data=reinterpret_cast<uint8_t*>(voiceCapture);
      mbedtls_base64_encode(encoded,sizeof(encoded),&n,data+voiceUpload.offset,voiceUpload.chunk());encoded[n]=0;char line[180];snprintf(line,sizeof(line),"VOICE_DATA %s",encoded);sent=voiceTryLine(line);}
    else sent=voiceTryLine("VOICE_END");
    if(sent){voiceUpload.advance(now);if(voiceUpload.stage==GooseUpload::Idle){voiceCaptured=0;if(voiceDiagnostic)voiceDiagnostic=false;}}
  }
}

/** USB白名单命令；line为可修改ASCII，返回是否识别，音频长度/会话编号均校验，无异常。 */
static bool voiceCommand(char *line) {
  if(!strcmp(line,"VOICE_HOST")){voiceHost=true;voiceHeartbeat=millis();voiceHostLease.store(voiceHeartbeat);return true;}
  if(!strcmp(line,"VOICE_OFF")){voiceHost=false;voiceFinish("CANCELLED");voiceTryLine("[INFO] VOICE_STOPPED");return true;}
  if(!strncmp(line,"VOICE_ARM ",10)){
    uint32_t id=0;
    if(unsignedNumber(line+10,id)&&id==voiceActiveId.load()&&voiceAwaitArm&&!strcmp(voiceState,"STARTING")&&voiceHost&&millis()-voiceHeartbeat<6000){
      voiceAwaitArm=false;if(!voiceQueue(AudioWork::Listen))voiceFinish("ERROR");
    }return true;
  }
  if(!strcmp(line,"VOICE_PREPARE") && !voiceIsBusy() && voiceWorkerIdle.load()){
    ++voiceId;if(!voiceId)++voiceId;voiceAt=millis();voiceFromBle=false;voiceActiveId.store(voiceId);voiceSetState("STARTING");if(!voiceQueue(AudioWork::Output))voiceFinish("ERROR");return true;}
  if(!strcmp(line,"VOICE_STATUS")){
    char status[240];snprintf(status,sizeof(status),"[INFO] VOICE_STATUS ready=%d enabled=%d upload=%d frame=%lu epoch=%lld id=%lu state=%s worker_idle=%d mic=%d heap=%u psram=%u",voiceReady,voiceIsBusy(),int(voiceUpload.stage),static_cast<unsigned long>(frameNumber),static_cast<long long>(time(nullptr)),static_cast<unsigned long>(voiceId),voiceState,voiceWorkerIdle.load(),voiceMicOpen.load(),ESP.getFreeHeap(),ESP.getFreePsram());voiceTryLine(status);return true;}
  if(!strncmp(line,"VOICE_VOLUME ",13)){uint32_t n=0;if(unsignedNumber(line+13,n)&&n<=90)voiceVolume.store(n);return true;}
  if(!strncmp(line,"VOICE_RESULT ",13)){uint32_t id=0;char *space=strchr(line+13,' ');if(space){*space=0;if(unsignedNumber(line+13,id)&&id==voiceActiveId.load()&&!strcmp(voiceState,"THINKING"))voiceFinish(!strcmp(space+1,"UNRELATED")?"UNRELATED":"ERROR");}return true;}
  if(!strncmp(line,"VOICE_PLAY ",11)) {
    uint32_t id=0,n=0;char *space=strchr(line+11,' ');if(space){*space=0;
      if(unsignedNumber(line+11,id)&&unsignedNumber(space+1,n)&&id==voiceActiveId.load()&&!strcmp(voiceState,"THINKING")&&voiceWorkerIdle.load()&&n&&!(n%2)&&n<=kPlaybackSamples*2&&voicePlayback){voicePlayExpected=n;voicePlayUsed=0;voiceTransferAt=millis();voiceTryLine("VOICE_PLAY_READY");}}
    return true;
  }
  if(!strncmp(line,"VOICE_PCM ",10) && voicePlayExpected) {
    uint8_t decoded[480];size_t n=0;const int rc=mbedtls_base64_decode(decoded,sizeof(decoded),&n,reinterpret_cast<uint8_t*>(line+10),strlen(line+10));
    if(rc==0&&n&&voicePlayUsed+n<=voicePlayExpected){memcpy(reinterpret_cast<uint8_t*>(voicePlayback)+voicePlayUsed,decoded,n);voicePlayUsed+=n;voiceTransferAt=millis();char ack[48];snprintf(ack,sizeof(ack),"VOICE_ACK %u",unsigned(voicePlayUsed));voiceTryLine(ack);}
    else voiceFinish("ERROR");return true;
  }
  if(!strcmp(line,"VOICE_PLAY_END") && voicePlayExpected && voicePlayUsed==voicePlayExpected){const size_t n=voicePlayUsed/2;voicePlayUsed=voicePlayExpected=0;voiceSetState("PLAYING","嘎，听我说。");if(!voiceQueue(AudioWork::Play,n))voiceFinish("ERROR");return true;}
  // 开发专用静音上传，绝不开麦；只在冷启动、尚未初始化音频时接受。
  if(!strncmp(line,"VOICE_DIAG_TX ",14)&&!voiceReady&&voiceWorkerIdle.load()&&!voiceIsBusy()&&!voiceDiagnostic){uint32_t n=0;
    if(unsignedNumber(line+14,n)&&n&&n<=kVoiceSamples*2&&!(n%2)){if(!voiceCapture)voiceCapture=static_cast<int16_t*>(ps_malloc(kVoiceSamples*2));if(voiceCapture){memset(voiceCapture,0,n);voiceCaptured=n/2;voiceDiagnostic=true;voiceHost=true;voiceHeartbeat=millis();}}return true;}
  return false;
}
