#pragma once
#include <stdint.h>
namespace GooseBleSession {
/** 一个通道只允许一个连接写入；BT回调串行修改，主循环用generation丢弃上一连接的队列项。 */
struct Owner {
  volatile uint16_t connection=0xffff;
  volatile uint32_t generation=0;
  /** conn为真实连接句柄；成功占用/仍属同一连接返回true，其他连接返回false，无异常。 */
  bool claim(uint16_t conn){
    if(conn==0xffff||(connection!=0xffff&&connection!=conn))return false;
    if(connection==0xffff){++generation;connection=conn;}return true;
  }
  /** conn为断开句柄；只释放属于自己的会话并推进代次，返回是否释放，无异常。 */
  bool release(uint16_t conn){
    if(connection==0xffff||connection!=conn)return false;
    connection=0xffff;++generation;return true;
  }
};
}
