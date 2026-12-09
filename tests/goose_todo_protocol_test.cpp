#include <cassert>
#include <vector>
#include <string>
#include <cstdio>
#include "../firmware/goose_garden/goose_todo_protocol.h"
/** 将UTF8文本追加为16位长度字段；out为可增长测试帧，失败由标准容器抛异常。 */
static void append(std::vector<uint8_t>&out,const std::string &text){out.push_back(text.size()&255);out.push_back(text.size()>>8);out.insert(out.end(),text.begin(),text.end());}
/** 验证真实待办解码器：空清单/最大清单/截断/UTF8/控制字符/失败不覆盖；成功返回0。 */
int main(){
  GooseTodo::View view;const uint8_t empty[]={1,0};assert(GooseTodo::decode(empty,2,view)&&view.count==0);
  std::vector<uint8_t> frame={1,50};std::string text;for(int i=0;i<80;i++)text+="鹅";
  for(unsigned i=0;i<50;i++)append(frame,text);
  assert(GooseTodo::decode(frame.data(),frame.size(),view)&&view.count==50);
  for(size_t size=0;size<frame.size();++size){GooseTodo::View copy=view;assert(!GooseTodo::decode(frame.data(),size,copy)&&copy.count==50);}
  for(auto bad:std::vector<std::vector<uint8_t>>{{1,51},{1,1,0,0},{1,1,1,0,10},{1,1,2,0,0xc0,0xaf},{1,1,3,0,0xed,0xa0,0x80},{1,0,0}})assert(!GooseTodo::decode(bad.data(),bad.size(),view)&&view.count==50);
  std::vector<uint8_t> tooLong={1,1};append(tooLong,text+"鹅");assert(!GooseTodo::decode(tooLong.data(),tooLong.size(),view));
  printf("PASS real todo parser: empty/max50/UTF8/truncation/control/atomic-view; view_bytes=%zu max_payload=%zu\n",sizeof(view),GooseTodo::kMaxBytes);
}
