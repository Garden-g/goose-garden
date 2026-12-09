#pragma once
#include <stdint.h>

/** 纯毫秒番茄钟；不依赖RTC、网络或线程，不抛异常。主循环独占所有字段。 */
struct GooseFocus {
  enum Phase { Idle, Focus, Paused, Done, Break, BreakDone };
  Phase phase=Idle, resumed=Focus;
  uint8_t minutes=25;
  uint32_t remaining=1500000, last=0;
  bool alarm=false, raw=false, stable=false, held=false;
  uint32_t edgeAt=0, downAt=0;

  /** 推进计时；now为uint32毫秒，支持一次millis回绕。到点只排一次提醒，无阻塞。 */
  void tick(uint32_t now) {
    if(phase!=Focus && phase!=Break)return;
    const uint32_t elapsed=now-last;last=now;
    if(elapsed>=remaining){remaining=0;phase=phase==Focus?Done:BreakDone;alarm=true;}
    else remaining-=elapsed;
  }
  /** 短按动作；now为当前毫秒，无返回值。结束后短按进入5分钟休息，休息结束返回小院。 */
  void press(uint32_t now) {
    tick(now);
    if(phase==Focus||phase==Break){resumed=phase;phase=Paused;}
    else if(phase==Paused){phase=resumed;last=now;}
    else if(phase==BreakDone)cancel();
    else {remaining=phase==Done?300000:uint32_t(minutes)*60000;phase=phase==Done?Break:Focus;last=now;alarm=false;}
  }
  /** 长按取消；清除尚未播放的提醒和计时，无返回值/异常。 */
  void cancel(){phase=Idle;remaining=uint32_t(minutes)*60000;alarm=false;}
  /** 空闲时修改25/30分钟；value为分钟数，返回是否接受，不中途改写正在计时的一轮。 */
  bool setMinutes(uint32_t value){
    if(phase!=Idle||(value!=25&&value!=30))return false;
    minutes=value;remaining=value*60000;return true;
  }
  /** 向上取整的剩余秒数，供显示使用；返回uint32，不修改状态。 */
  uint32_t seconds()const{return (remaining+999)/1000;}
  /** 取走单次到点事件；返回bool，重复读取false，避免每帧重播。 */
  bool takeAlarm(){const bool pending=alarm;alarm=false;return pending;}
  /** KEY GPIO低电平为pressed=true，now为毫秒；35ms消抖，1.2秒长按，松手仅触发一次。 */
  void button(bool pressed,uint32_t now){
    tick(now);
    if(pressed!=raw){raw=pressed;edgeAt=now;}
    if(now-edgeAt>=35 && stable!=raw){
      stable=raw;
      if(stable){downAt=now;held=false;}
      else if(!held)press(now);
    }
    if(stable && !held && now-downAt>=1200){held=true;cancel();}
  }
  /** 仅USB开发诊断：同一状态机缩为3秒，验证到点播放；正常KEY仍固定25分钟。 */
  void startTest(uint32_t now){phase=Focus;remaining=3000;last=now;alarm=false;}
};
