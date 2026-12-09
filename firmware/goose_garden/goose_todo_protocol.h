#pragma once
#include <stdint.h>
#include <stddef.h>
#include <string.h>

namespace GooseTodo {
constexpr unsigned kMaxItems=50,kMaxChars=80,kMaxNameBytes=320;
constexpr size_t kMaxBytes=2+kMaxItems*(2+kMaxNameBytes);
struct View {uint8_t count=0;uint16_t offsets[kMaxItems]={},lengths[kMaxItems]={};};
/** 校验单条UTF8；p/size为文本字节，最多80码点，无控制字符；返回合法性，无分配/异常。 */
inline bool validText(const uint8_t *p,size_t size){
  if(!size||size>kMaxNameBytes)return false;size_t i=0;unsigned count=0;
  while(i<size){
    uint32_t c=p[i++],minimum=0;int extra=0;
    if(c<0x80){if(c<32||c==127)return false;}
    else if(c>=0xc2&&c<=0xdf){c&=31;extra=1;minimum=0x80;}
    else if(c>=0xe0&&c<=0xef){c&=15;extra=2;minimum=0x800;}
    else if(c>=0xf0&&c<=0xf4){c&=7;extra=3;minimum=0x10000;}
    else return false;
    for(int n=0;n<extra;++n){if(i>=size||(p[i]&0xc0)!=0x80)return false;c=(c<<6)|(p[i++]&63);}
    if(c<minimum||c>0x10ffff||(c>=0xd800&&c<=0xdfff)||(c>=0x80&&c<=0x9f)||++count>kMaxChars)return false;
  }
  return true;
}
/** 解析版本1未完成待办；bytes/size为完整帧，仅有效时替换out；文本只记录偏移，无逐条大缓冲。 */
inline bool decode(const uint8_t *bytes,size_t size,View &out){
  if(size<2||size>kMaxBytes||bytes[0]!=1||bytes[1]>kMaxItems)return false;
  View candidate;candidate.count=bytes[1];size_t pos=2;
  for(unsigned i=0;i<candidate.count;++i){
    if(pos+2>size)return false;const unsigned length=bytes[pos]|(unsigned(bytes[pos+1])<<8);pos+=2;
    if(pos+length>size||!validText(bytes+pos,length))return false;
    candidate.offsets[i]=pos;candidate.lengths[i]=length;pos+=length;
  }
  if(pos!=size)return false;out=candidate;return true;
}
}
