#include "../firmware/goose_garden/goose_upload.h"
#include <cassert>
#include <cstdio>

/** 模拟串口一直满、断线、最大音频和计时器回绕；无参数，成功返回0，断言失败终止。 */
int main() {
  GooseUpload u;
  assert(!u.begin(0,0));assert(!u.begin(224002,0));assert(!u.begin(3,0));
  assert(u.begin(224000,10));assert(!u.begin(120,20));
  // 串口无空间时不调用advance，屏幕循环仍执行；达到1.5秒即取消，不循环等待USB。
  unsigned uiTicks=0;
  for(unsigned now=10;now<1510;++now){assert(!u.expired(now,true));++uiTicks;}
  assert(uiTicks==1500 && u.offset==0 && u.expired(1510,true));u.cancel();
  assert(u.begin(224000,0));u.advance(1);
  size_t sent=0;unsigned now=2;
  while(u.stage==GooseUpload::Data){size_t n=u.chunk();assert(n && n<=120);sent+=n;u.advance(now++);}
  assert(sent==224000 && u.stage==GooseUpload::End);u.advance(now);assert(u.stage==GooseUpload::Idle);
  assert(u.begin(640,0xfffffff0));assert(!u.expired(10,true));assert(u.expired(1500,true));
  assert(u.expired(10,false));u.cancel();
  assert(u.begin(224000,0));for(unsigned n=100;n<20000;n+=100){u.progressed=n;assert(!u.expired(n,true));}
  assert(u.expired(20000,true));
  puts("upload: backpressure, cancellation, maximum clip, deadlines and clock wrap PASS");
}
