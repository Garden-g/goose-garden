#pragma once
#include <stdint.h>
#include "goose_loong_bear_assets.h"

namespace GooseBear {
struct Pose { uint8_t frame,scene; int8_t dx; };

/** 从450ms节拍取得当前小帧；clock可跨周期，不分配内存、不计算旋转/缩放、不读取网络。 */
static Pose pose(uint32_t clock){
  unsigned at=clock%kLoongBearPeriod,scene=0;
  for(;scene+1<kLoongBearScenes&&at>=loongBearScenes[scene].ticks;++scene)at-=loongBearScenes[scene].ticks;
  const auto &item=loongBearScenes[scene];
  Pose result={uint8_t(item.offset+(at/item.step)%item.count),uint8_t(scene),0};
  if(item.action==1)result.dx=int8_t(-5+(at*10+3)/7);
  if(item.action==2)result.dx=int8_t(5-(at*10+3)/7);
  if(item.action==3){
    // 预导出90/180度姿势围绕可见身体中心翻，不在板端做浮点旋转，更不改变站位。
    result.frame=at==0||at==13?0:at==1||at==12?73:74;
  }
  return result;
}
}
