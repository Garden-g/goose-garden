#pragma once
#include <stdint.h>
#include <stddef.h>
#include <string.h>

namespace GooseProtocol {
constexpr size_t kMaxBytes = 2066;
struct Plan { uint8_t counts[7] = {}; char names[7][6][49] = {}; };
/** 对完整字节序列计算 FNV-1a；data 为 bytes、size 为长度，返回 uint32，无异常。 */
inline uint32_t hash(const uint8_t *data, size_t size) {
  uint32_t result = 2166136261u;
  for (size_t i=0;i<size;++i) result = (result ^ data[i]) * 16777619u;
  return result;
}
/** 检查 UTF-8、拒绝控制字符/代理区/超长编码；最多16字符，返回合法性，无异常。 */
inline bool validName(const uint8_t *p, size_t size) {
  size_t i=0, count=0;
  while(i<size) {
    uint32_t c=p[i++]; int extra=0; uint32_t minimum=0;
    if(c<0x80) { if(c<0x20 || c==0x7f) return false; }
    else if(c>=0xc2 && c<=0xdf) { c &= 0x1f; extra=1; minimum=0x80; }
    else if(c>=0xe0 && c<=0xef) { c &= 0x0f; extra=2; minimum=0x800; }
    else if(c>=0xf0 && c<=0xf4) { c &= 0x07; extra=3; minimum=0x10000; }
    else return false;
    for(int j=0;j<extra;++j) { if(i>=size || (p[i]&0xc0)!=0x80) return false; c=(c<<6)|(p[i++]&0x3f); }
    if(c<minimum || c>0x10ffff || (c>=0xd800 && c<=0xdfff) || (c>=0x80 && c<=0x9f)) return false;
    if(++count>16) return false;
  }
  return count>0;
}
/** 解析版本1七日计划；仅完整有效时替换 out，失败保留旧值；不抛异常。 */
inline bool decode(const uint8_t *bytes, size_t size, Plan &out) {
  if(size<8 || size>kMaxBytes || bytes[0]!=1) return false;
  Plan candidate; size_t pos=1;
  for(int day=0;day<7;++day) {
    if(pos>=size) return false;
    const uint8_t count=bytes[pos++]; if(count>6) return false;
    candidate.counts[day]=count;
    for(int step=0;step<count;++step) {
      if(pos>=size) return false;
      const uint8_t length=bytes[pos++];
      if(!length || length>48 || pos+length>size || !validName(bytes+pos,length)) return false;
      memcpy(candidate.names[day][step],bytes+pos,length); pos+=length;
    }
  }
  if(pos!=size) return false;
  out=candidate; return true;
}
}
