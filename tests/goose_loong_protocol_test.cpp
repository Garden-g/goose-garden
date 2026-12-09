#include <cassert>
#include <vector>
#include <string>
#include <cstdio>
#include "../firmware/goose_garden/goose_loong_protocol.h"

/** 构造真实小端消息帧；参数为UTF8纯文本，返回字节用于检查实际固件解码器。 */
static std::vector<uint8_t> frame(const std::string &title,const std::string &body){
  std::vector<uint8_t> out={1,7,0,0,0,0,0,0,127,uint8_t(title.size()),uint8_t(body.size()),uint8_t(body.size()>>8)};
  out.insert(out.end(),title.begin(),title.end());out.insert(out.end(),body.begin(),body.end());return out;
}

/** 验证中文、上限、截断、非法UTF8及失败不覆盖；断言失败退出非0，无硬件或网络。 */
int main(){
  GooseLoong::Message saved;auto good=frame("Loong 来啦","起来喝口水，伸个懒腰。");
  assert(GooseLoong::decode(good.data(),good.size(),saved));assert(saved.sequence==7);
  const auto before=saved;
  for(size_t n=0;n<good.size();++n){assert(!GooseLoong::decode(good.data(),n,saved));assert(!memcmp(&saved,&before,sizeof(saved)));}
  for(const auto &bad:{frame(std::string(13,'a'),"ok"),frame("ok",std::string(57,'a')),frame("ok","bad\n"),frame("ok",std::string("\xc0\x80",2))}){
    assert(!GooseLoong::decode(bad.data(),bad.size(),saved));
  }
  auto max=frame(std::string(12,'a'),std::string(56,'b'));assert(GooseLoong::decode(max.data(),max.size(),saved));
  uint8_t empty[12]={1};assert(GooseLoong::decode(empty,12,saved));assert(saved.sequence==0);
  empty[9]=1;assert(!GooseLoong::decode(empty,12,saved));
  auto v2=good;v2[0]=2;v2.insert(v2.begin()+5,{0,0,0,100});
  assert(GooseLoong::decode(v2.data(),v2.size(),saved));assert(saved.created==0x64000000);
  const auto before2=saved;
  for(size_t n=0;n<v2.size();++n){assert(!GooseLoong::decode(v2.data(),n,saved));assert(!memcmp(&saved,&before2,sizeof(saved)));}
  auto invalid=v2;invalid[8]=127;assert(!GooseLoong::decode(invalid.data(),invalid.size(),saved));
  invalid=v2;invalid[8]=0;assert(!GooseLoong::decode(invalid.data(),invalid.size(),saved));
  uint8_t empty2[16]={2};assert(GooseLoong::decode(empty2,16,saved));assert(!saved.created);
  puts("PASS Loong binary: UTF8, limits, truncation, empty, atomic replacement");
}
