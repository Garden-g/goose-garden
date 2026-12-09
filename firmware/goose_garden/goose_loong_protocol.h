#pragma once
#include <stdint.h>
#include <stddef.h>
#include <string.h>
#include "goose_todo_protocol.h"

namespace GooseLoong {
constexpr size_t kMaxBytes=288;
struct Message { uint32_t sequence=0,created=0,expires=0; char title[49]={},body[225]={}; };

/** 从四字节小端读取无符号值；p指向有效四字节，返回整数，不分配内存。 */
static uint32_t read32(const uint8_t *p){return uint32_t(p[0])|(uint32_t(p[1])<<8)|(uint32_t(p[2])<<16)|(uint32_t(p[3])<<24);}

/** 验证受限UTF8；data/size为字段，limit为码点上限，返回是否合法，无异常。 */
static bool textOkay(const uint8_t *data,size_t size,unsigned limit){
  if(!GooseTodo::validText(data,size))return false;
  unsigned count=0;for(size_t i=0;i<size;++i)if((data[i]&0xc0)!=0x80)++count;
  return count<=limit;
}

/** 解码v1旧12字节头或v2带created的16字节头；完整验证才替换out，失败保留旧消息。 */
static bool decode(const uint8_t *data,size_t size,Message &out){
  if(size<12||size>kMaxBytes||(data[0]!=1&&data[0]!=2))return false;
  const size_t header=data[0]==2?16:12;if(size<header)return false;
  const uint32_t sequence=read32(data+1),created=data[0]==2?read32(data+5):0,expires=read32(data+header-7);
  const unsigned title=data[header-3],body=unsigned(data[header-2])|(unsigned(data[header-1])<<8);
  if(size!=header+title+body||title>48||body>224)return false;
  Message candidate;
  if(sequence==0){if(created||expires||title||body)return false;out=candidate;return true;}
  if(!expires||(data[0]==2&&(!created||created>=expires))||!textOkay(data+header,title,12)||!textOkay(data+header+title,body,56))return false;
  candidate.sequence=sequence;candidate.created=created;candidate.expires=expires;
  memcpy(candidate.title,data+header,title);memcpy(candidate.body,data+header+title,body);out=candidate;return true;
}
}
