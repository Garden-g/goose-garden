#pragma once
#include <stdint.h>
#include <stddef.h>
#include <stdio.h>
#include <time.h>

namespace GooseLoong {
/** 将服务端created格式化为北京时间；sent/now为UTC秒，out/cap为调用方缓冲，无堆分配/异常。 */
static bool formatSentTime(uint32_t sent,time_t now,char *out,size_t cap){
  if(!cap)return false;out[0]=0;
  if(!sent||now<1577836800)return false;
  const uint32_t minutes=now>sent?uint32_t((now-sent)/60):0;
  if(minutes<1){snprintf(out,cap,"刚刚");return true;}
  if(minutes<5){snprintf(out,cap,"%lu 分钟前",static_cast<unsigned long>(minutes));return true;}
  // 明确UTC+8，不依赖调用者当前TZ，也不把收到消息/设备重启时间误当作发送时间。
  const time_t chinaSent=time_t(sent)+28800,chinaNow=now+28800;tm from={},today={};
  gmtime_r(&chinaSent,&from);gmtime_r(&chinaNow,&today);
  if(from.tm_year!=today.tm_year)snprintf(out,cap,"%04d/%d/%d %02d:%02d",from.tm_year+1900,from.tm_mon+1,from.tm_mday,from.tm_hour,from.tm_min);
  else if(from.tm_yday!=today.tm_yday)snprintf(out,cap,"%d月%d日 %02d:%02d",from.tm_mon+1,from.tm_mday,from.tm_hour,from.tm_min);
  else snprintf(out,cap,"%02d:%02d",from.tm_hour,from.tm_min);
  return true;
}
}
