// 使用虚拟毫秒验证真实板端状态机；不等待25分钟、不依赖Arduino或USB。
#include <cassert>
#include <cstdint>
#include "../firmware/goose_garden/goose_focus.h"
/** 验证KEY消抖、暂停/继续、长按、到点只触发一次、休息与millis回绕；失败由assert中止。 */
int main() {
  GooseFocus f;
  f.button(true,0); f.button(true,40); f.button(false,80); f.button(false,120);
  assert(f.phase==GooseFocus::Focus && f.seconds()==1500);
  f.tick(10120); assert(f.seconds()==1490);
  f.press(10120); assert(f.phase==GooseFocus::Paused);
  f.tick(50000); assert(f.seconds()==1490);
  f.press(50000); f.tick(1539999); assert(f.phase==GooseFocus::Focus);
  f.tick(1540000); assert(f.phase==GooseFocus::Done && f.takeAlarm());
  assert(!f.takeAlarm()); f.tick(1541000); assert(!f.takeAlarm());
  f.press(1541000); assert(f.phase==GooseFocus::Break && f.seconds()==300);
  f.tick(1841000); assert(f.phase==GooseFocus::BreakDone && f.takeAlarm());
  f.cancel(); assert(f.phase==GooseFocus::Idle);
  f.button(true,1900000); f.button(true,1900040); f.button(true,1901300);
  f.button(false,1901400); f.button(false,1901440); assert(f.phase==GooseFocus::Idle);
  // 抖动不足35ms不能误触，长按松手不能变成短按。
  f.button(true,1901500);f.button(false,1901510);f.button(false,1901600);
  assert(f.phase==GooseFocus::Idle);
  f.press(UINT32_MAX-500); f.tick(499); assert(f.seconds()==1499);
  f.cancel(); f.startTest(0); f.tick(2999);assert(!f.takeAlarm());
  f.tick(3000);assert(f.takeAlarm() && f.phase==GooseFocus::Done);
  f.cancel();assert(f.setMinutes(30));assert(f.seconds()==1800);
  f.press(4000);assert(!f.setMinutes(25));f.tick(1804000);assert(f.phase==GooseFocus::Done);
  f.cancel();assert(!f.setMinutes(0)&&!f.setMinutes(999));assert(f.setMinutes(25)&&f.seconds()==1500);
}
