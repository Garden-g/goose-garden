#pragma once
#include <FFat.h>
#include <esp_partition.h>
// 主循环独占配置/USB接收；音频worker独占文件系统，队列交接缓冲所有权。
static Preferences reminderPrefs;
static String reminderText;
static const char *reminderState="PENDING";
static uint32_t reminderRevision=0,reminderExpected=0,reminderUsed=0,reminderHash=0,reminderUploadAt=0;
static uint8_t *reminderIncoming=nullptr;
static bool reminderSaving=false;
static int reminderSlot=0;
static File reminderFile;
static size_t reminderFileSamples=0;
static bool reminderFsReady=false;
struct ReminderFileHeader{uint32_t magic,revision,bytes,hash;};
static constexpr uint32_t kReminderMagic=0x47524d31;

/** 初始化提醒NVS；无返回值/异常，不初始化音频或文件系统。 */
static void beginReminder(){
  reminderPrefs.begin("goose-reminder",false);
  reminderText=reminderPrefs.getString("text","专注结束啦，起来活动一下吧。");
  reminderRevision=GooseProtocol::hash(reinterpret_cast<const uint8_t*>(reminderText.c_str()),reminderText.length());
  reminderSlot=reminderPrefs.getUInt("slot",0)%2;
  reminderState=reminderPrefs.getUInt("ready",0)==reminderRevision?"READY":"PENDING";
}
/** 字符串转hex用于纯ASCII蓝牙/USB；text为UTF8，返回hex，不抛预期异常。 */
static String reminderHex(const String &text){
  const char *digits="0123456789abcdef";String hex;hex.reserve(text.length()*2);
  for(size_t i=0;i<text.length();++i){const uint8_t c=text[i];hex+=digits[c>>4];hex+=digits[c&15];}return hex;
}
/** 手机get/set；value为hex或nullptr，返回业务回执，文本失败或存储失败保留旧配置。 */
static String gooseReminderControl(const char *operation,const char *value){
  if(!strcmp(operation,"get"))return "OK|REMINDER|"+String(reminderState)+"|"+reminderHex(reminderText);
  if(strcmp(operation,"set")||!value)return "ERR|REMINDER_COMMAND";
  if(reminderSaving)return "ERR|REMINDER_BUSY";
  const size_t n=strlen(value);uint8_t bytes[85]={};
  if(!n||n%2||n>168)return "ERR|REMINDER_LENGTH";
  for(size_t i=0;i<n;i+=2){const int a=hexDigit(value[i]),b=hexDigit(value[i+1]);if(a<0||b<0)return "ERR|REMINDER_TEXT";bytes[i/2]=(a<<4)|b;}
  if(!GooseCodex::validText(bytes,n/2,28))return "ERR|REMINDER_TEXT";
  const String next(reinterpret_cast<const char*>(bytes));
  if(reminderPrefs.putString("text",next)!=next.length())return "ERR|REMINDER_STORAGE";
  reminderText=next;reminderRevision=GooseProtocol::hash(bytes,n/2);
  reminderState=reminderPrefs.getUInt("ready",0)==reminderRevision?"READY":"PENDING";
  if(reminderIncoming){free(reminderIncoming);reminderIncoming=nullptr;}reminderExpected=reminderUsed=0;
  gooseLog("[INFO] REMINDER_CONFIG_CHANGED revision=%lu",static_cast<unsigned long>(reminderRevision));
  return "OK|REMINDER|"+String(reminderState)+"|"+reminderHex(reminderText);
}
/** worker挂载存储；只在整分区全为FF时初始化，已有未知数据绝不自动格式化；返回成功与否。 */
static bool reminderMount(){
  if(reminderFsReady)return true;
  const bool initialized=reminderPrefs.getBool("fs_ready",false);
  bool mayFormat=reminderPrefs.getBool("fs_init",false)&&!initialized;
  if(!initialized&&!mayFormat){
    const esp_partition_t *part=esp_partition_find_first(ESP_PARTITION_TYPE_DATA,ESP_PARTITION_SUBTYPE_DATA_FAT,"ffat");
    if(!part)return false;
    bool blank=true;uint8_t block[1024];
    for(size_t offset=0;blank&&offset<part->size;offset+=sizeof(block)){
      const size_t n=min(sizeof(block),size_t(part->size-offset));
      if(esp_partition_read(part,offset,block,n)!=ESP_OK)return false;
      for(size_t i=0;i<n;++i)if(block[i]!=0xff){blank=false;break;}
      if(offset%16384==0)vTaskDelay(1);
    }
    // 在尝试挂载前确认整分区为空，防止wear-level首次初始化写入被误认为用户数据。
    if(blank){if(!reminderPrefs.putBool("fs_init",true))return false;mayFormat=true;}
  }
  if(!FFat.begin(mayFormat))return false;
  reminderFsReady=true;reminderPrefs.putBool("fs_ready",true);return true;
}
/** worker打开上次提交的音频，返回样本数/0；文件头/长度不合法则使用内置音频，不读麦克风。 */
static size_t openReminderAudio(){
  // 播放路径只尝试挂载，绝不格式化；首次空白分区初始化只能由保存worker执行。
  if(!reminderFsReady){if(!reminderPrefs.getBool("fs_ready",false)||!FFat.begin(false))return 0;reminderFsReady=true;}
  const char *path=reminderSlot?"/goose-focus-b.bin":"/goose-focus-a.bin";
  reminderFile=FFat.open(path,FILE_READ);ReminderFileHeader header={};
  if(!reminderFile||reminderFile.read(reinterpret_cast<uint8_t*>(&header),sizeof(header))!=sizeof(header)||header.magic!=kReminderMagic||!header.bytes||header.bytes>320000||header.bytes%2||reminderFile.size()!=header.bytes+sizeof(header)){reminderFile.close();return 0;}
  reminderFileSamples=header.bytes/2;return reminderFileSamples;
}
/** worker逐块读PCM；out为至少samples个int16缓冲，返回是否读完整；失败中止播放。 */
static bool readReminderAudio(int16_t *out,size_t samples){return reminderFile.read(reinterpret_cast<uint8_t*>(out),samples*2)==samples*2;}
/** worker关闭只读音频句柄，无参数/返回值，不修改已保存音频。 */
static void closeReminderAudio(){reminderFile.close();}
/** worker保存完整候选文件，最后切换NVS槽位；失败保留旧槽位，不从主循环擦写Flash。 */
static bool saveReminderAudio(){
  if(!reminderMount()||!reminderIncoming||reminderUsed!=reminderExpected)return false;
  const int slot=1-reminderSlot;const char *path=slot?"/goose-focus-b.bin":"/goose-focus-a.bin";
  File file=FFat.open(path,FILE_WRITE);if(!file)return false;
  const ReminderFileHeader header={kReminderMagic,reminderRevision,reminderExpected,reminderHash};
  bool okay=file.write(reinterpret_cast<const uint8_t*>(&header),sizeof(header))==sizeof(header);
  for(size_t offset=0;okay&&offset<reminderExpected;offset+=4096){const size_t n=min(size_t(4096),size_t(reminderExpected-offset));okay=file.write(reminderIncoming+offset,n)==n;vTaskDelay(1);}
  file.flush();const bool sizeOkay=file.size()==sizeof(header)+reminderExpected;file.close();
  if(!okay||!sizeOkay)return false;
  if(!reminderPrefs.putUInt("slot",slot))return false;
  reminderSlot=slot;
  return reminderPrefs.putUInt("ready",reminderRevision)>0;
}
/** 主循环收持久化结果，释放传输缓冲；okay来自worker，回执只在写完后发，无异常。 */
static void reminderSaved(bool okay){
  reminderSaving=false;reminderState=okay?"READY":"ERROR";
  if(reminderIncoming){free(reminderIncoming);reminderIncoming=nullptr;}reminderExpected=reminderUsed=0;
  char line[80];snprintf(line,sizeof(line),okay?"REMINDER_SAVED %lu":"REMINDER_ERROR storage %lu",static_cast<unsigned long>(reminderRevision));voiceTryLine(line);
}
/** USB配置/上传白名单；line为可变ASCII，返回是否识别。每次只拷<=360字节，不做Flash或网络操作。 */
static bool reminderCommand(char *line){
  if(!strcmp(line,"REMINDER_STATUS")){
    const String reply="REMINDER_CONFIG "+String(reminderRevision)+" "+reminderState+" "+reminderHex(reminderText);voiceTryLine(reply.c_str());return true;
  }
  if(!strncmp(line,"REMINDER_STATE ",15)){
    unsigned long revision=0;char state[20]={};
    if(sscanf(line+15,"%lu %19s",&revision,state)==2&&revision==reminderRevision){
      if(!strcmp(state,"GENERATING"))reminderState="GENERATING";else if(!strcmp(state,"ERROR"))reminderState="ERROR";
      voiceTryLine("REMINDER_STATE_OK");
    }else voiceTryLine("REMINDER_ERROR stale");return true;
  }
  if(!strncmp(line,"REMINDER_BEGIN ",15)){
    unsigned long revision=0,bytes=0,hash=0;char extra=0;
    if(sscanf(line+15,"%lu %lu %lu %c",&revision,&bytes,&hash,&extra)!=3||revision!=reminderRevision||!bytes||bytes>320000||bytes%2||reminderSaving||!voiceWorkerIdle.load()||voiceIsBusy()){voiceTryLine("REMINDER_ERROR begin");return true;}
    if(reminderIncoming)free(reminderIncoming);
    reminderIncoming=static_cast<uint8_t*>(ps_malloc(bytes));
    if(!reminderIncoming){voiceTryLine("REMINDER_ERROR memory");return true;}
    reminderExpected=bytes;reminderUsed=0;reminderHash=hash;reminderUploadAt=millis();reminderState="SYNCING";voiceTryLine("REMINDER_READY");return true;
  }
  if(!strncmp(line,"REMINDER_DATA ",14)){
    char *space=strchr(line+14,' ');uint32_t offset=0;uint8_t bytes[360];size_t n=0;
    if(!space||!reminderIncoming||reminderSaving){voiceTryLine("REMINDER_ERROR transfer");return true;}
    *space=0;
    if(!unsignedNumber(line+14,offset)||offset!=reminderUsed||mbedtls_base64_decode(bytes,sizeof(bytes),&n,reinterpret_cast<const uint8_t*>(space+1),strlen(space+1))||!n||reminderUsed+n>reminderExpected){voiceTryLine("REMINDER_ERROR data");return true;}
    memcpy(reminderIncoming+reminderUsed,bytes,n);reminderUsed+=n;reminderUploadAt=millis();
    char ack[50];snprintf(ack,sizeof(ack),"REMINDER_ACK %lu",static_cast<unsigned long>(reminderUsed));voiceTryLine(ack);return true;
  }
  if(!strcmp(line,"REMINDER_END")){
    if(!reminderIncoming||reminderSaving||reminderUsed!=reminderExpected||GooseProtocol::hash(reminderIncoming,reminderUsed)!=reminderHash||!queueReminderSave()){voiceTryLine("REMINDER_ERROR commit");return true;}
    reminderSaving=true;return true;
  }
  return false;
}
/** 主循环清理USB中断后的未提交音频；无参数/返回值，worker保存期间绝不释放其缓冲。 */
static void pollReminderUpload(){
  if(reminderIncoming&&!reminderSaving&&millis()-reminderUploadAt>10000){free(reminderIncoming);reminderIncoming=nullptr;reminderExpected=reminderUsed=0;reminderState="ERROR";gooseLog("[WARN] REMINDER_UPLOAD timeout; previous audio retained");}
}
