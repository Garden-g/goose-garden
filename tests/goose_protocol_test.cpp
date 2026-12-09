#include "../firmware/goose_garden/goose_protocol.h"
#include <assert.h>
#include <vector>
#include <stdio.h>
int main() {
  using namespace GooseProtocol;
  Plan plan; strcpy(plan.names[0][0],"old");
  uint8_t empty[]={1,0,0,0,0,0,0,0}; assert(decode(empty,8,plan));
  std::vector<uint8_t> bytes={1};
  for(int day=0;day<7;++day) { bytes.push_back(6); for(int s=0;s<6;++s){bytes.push_back(48);for(int j=0;j<16;++j){bytes.push_back(0xe9);bytes.push_back(0xb9);bytes.push_back(0x85);}} }
  assert(bytes.size()==kMaxBytes); assert(decode(bytes.data(),bytes.size(),plan));
  assert(plan.counts[6]==6); assert(strlen(plan.names[6][5])==48);
  for(size_t n=0;n<bytes.size();++n) assert(!decode(bytes.data(),n,plan));
  assert(plan.counts[6]==6); // 所有截断失败都不能覆盖已接受的计划。
  bytes.push_back(0); assert(!decode(bytes.data(),bytes.size(),plan)); bytes.pop_back();
  bytes[3]=0xff; assert(!decode(bytes.data(),bytes.size(),plan));
  assert(!validName((const uint8_t*)"\xc0\xaf",2));
  assert(!validName((const uint8_t*)"\xed\xa0\x80",3));
  assert(!validName((const uint8_t*)"a\nb",3));
  assert(!validName((const uint8_t*)"12345678901234567",17));
  assert(hash((const uint8_t*)"hello",5)==0x4f9f2cab);
  puts("PASS: max plan, empty week, every truncation, invalid UTF-8/control/length, transactional decode, FNV vector");
}
