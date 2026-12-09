#pragma once
#include <math.h>
#include "codex_empty_default.h"

/** 按最近邻缩放单色XBMP；bits为闪存数据，w/h为源尺寸，x/y为目标左上角，scale为十分比；无堆分配/异常。 */
static void drawCodexBitmap(const uint8_t *bits,int w,int h,int x,int y,int scale){
  const int stride=(w+7)/8;
  for(int dy=0;dy<h*scale/10;++dy){
    const int sy=dy*10/scale;
    for(int dx=0;dx<w*scale/10;++dx){
      const int sx=dx*10/scale;
      if(pgm_read_byte(bits+sy*stride+sx/8)&(1<<(sx%8)))screen->drawPixel(x+dx,y+dy);
    }
  }
}
/** 按当前字体把value截到maxWidth；value为UTF8文本，返回String，不读取网络，分配仅限当前短文本。 */
static String fitCodexText(const char *value,int maxWidth){
  String result(value);bool cut=false;
  while(result.length()&&screen->getUTF8Width((result+(cut?"..":"")).c_str())>maxWidth){
    int end=result.length()-1;while(end>0&&(static_cast<uint8_t>(result[end])&0xc0)==0x80)--end;
    result.remove(end);cut=true;
  }
  if(cut)result+="..";return result;
}
/** 固定9x9像素星；cx/cy为中心，直接画上下两半，避开小三角形边界取整，无分配/异常。 */
static void drawCodexStar(int cx,int cy){
  const uint16_t rows[9]={0x010,0x010,0x038,0x1ff,0x0fe,0x07c,0x06c,0x0c6,0x082};
  for(int y=0;y<9;++y)for(int x=0;x<9;++x)if(rows[y]&(1u<<x))screen->drawPixel(cx+x-4,cy+y-4);
}
/** value为UTF8项目名；英文增大到6x10等宽字体，中文沿用现有字库，无新增大型字体。 */
static void setCodexProjectFont(const char *value){
  bool ascii=true;for(const unsigned char *p=reinterpret_cast<const unsigned char *>(value);*p;++p)if(*p>=128){ascii=false;break;}
  screen->setFont(ascii?u8g2_font_6x10_tf:u8g2_font_wqy12_t_gb2312);
}
struct CodexAttention {bool valid=false;uint8_t id[16]={};uint8_t state=0;uint32_t changed=0,since=0;};
static CodexAttention codexAttention[4];
static uint32_t codexDrawRevision=0;
/** 仅新快照时计算每个任务的提醒起点；now为millis，按ID关联，排序变化不触发重复闪烁，无异常。 */
static void updateCodexAttention(uint32_t now){
  if(codexDrawRevision==codexReceiver.revision)return;
  codexDrawRevision=codexReceiver.revision;CodexAttention next[4];
  for(unsigned i=0;i<codexReceiver.snapshot.count;++i){
    const GooseCodex::Task &task=codexReceiver.snapshot.tasks[i];
    next[i].valid=true;memcpy(next[i].id,task.id,16);next[i].state=task.state;next[i].changed=task.changed;next[i].since=now-6000;
    for(const auto &old:codexAttention)if(old.valid&&!memcmp(old.id,task.id,16)){
      next[i].since=(old.state==task.state&&old.changed==task.changed)?old.since:now;break;
    }
  }
  memcpy(codexAttention,next,sizeof(next));
}
/** 绘制单行状态；task为任务、top/height为行范围、now为毫秒；局部慢闪三轮，不闪整个屏幕。 */
static void drawCodexBadge(const GooseCodex::Task &task,int top,int height,unsigned index,uint32_t now){
  const int cy=top+height/2;dashboardRemember(300,cy-14,99,28);
  if(task.state==4||task.state==5){
    // 待跟进用静止描边胶囊和小钟；不闪烁、不引入额外计时器，过期由Mac策略决定。
    screen->drawRFrame(304,cy-10,task.state==5?92:66,20,10);screen->drawCircle(318,cy,5);
    screen->drawLine(318,cy,318,cy-3);screen->drawLine(318,cy,321,cy+1);
    screen->drawUTF8(329,cy+4,task.state==5?"已过30分钟":"待跟进");
  }else if(task.state==2||task.state==3){
    const uint32_t elapsed=now-codexAttention[index].since;
    const bool filled=elapsed>=5400||(elapsed/900)%2==0;
    const bool waiting=task.state==3;const int width=waiting?80:66;
    if(filled)screen->drawRBox(304,cy-10,width,20,10);else screen->drawRFrame(304,cy-10,width,20,10);
    screen->setDrawColor(filled?0:1);
    if(waiting){
      // 问号与文字采用已有字体；复用同一450ms绘制任务，不新增线程或录音。
      screen->setFont(u8g2_font_6x10_tf);screen->drawStr(315,cy+4,"?");
      screen->setFont(u8g2_font_wqy12_t_gb2312);
    }else{screen->drawLine(313,cy,316,cy+3);screen->drawLine(316,cy+3,322,cy-3);}
    screen->drawUTF8(329,cy+4,waiting?"等你回答":"待查看");screen->setDrawColor(1);
  }else{
    // 用少量折线组成旋转开口圆环，复用450ms帧时钟，不创建动画任务。
    const double angle=((frameNumber+index*2)%8)*3.141592653589793/4;
    int px=318+int(round(cos(angle)*5)),py=cy+int(round(sin(angle)*5));
    for(int i=1;i<=12;++i){const double a=angle+i*(3.141592653589793*1.45/12);
      const int x=318+int(round(cos(a)*5)),y=cy+int(round(sin(a)*5));screen->drawLine(px,py,x,y);px=x;py=y;}
    screen->drawUTF8(329,cy+4,"正在运行");
  }
}
/** 绘制8条待办预览、真实Codex四槽和星空；frame为鹅动作、x保留旧接口、night为23点布局，不操作BLE。 */
static void drawCodexDashboard(int frame,int x,bool night,bool showGoose=true){
  const uint32_t now=millis();updateCodexAttention(now);
  (void)x;dashboardRectCount=0;screen->setDrawColor(1);
  drawStatus();screen->drawHLine(12,34,376);drawDashboardTodos(night);
  if(voiceSpeech){screen->setFont(u8g2_font_wqy12_t_gb2312);dashboardText(150,60,voiceSpeech);}
  const bool online=codexReceiver.online(now);
  const int header=night?146:174,first=night?156:184,height=night?26:28;
  screen->setFont(u8g2_font_wqy12_t_gb2312);
  screen->setFont(u8g2_font_wqy12_t_gb2312);char label[48];
  if(online)snprintf(label,sizeof(label),"Codex · %u项",codexReceiver.snapshot.total);else snprintf(label,sizeof(label),"Codex · 离线");
  dashboardText(12,header,label);screen->drawHLine(12,header+5,376);
  if(online&&codexReceiver.snapshot.total==0&&codexReceiver.snapshot.count==0){
    if(codexReceiver.showIdlePrompt(now)){screen->drawXBMP(0,header+6,400,108,codex_empty_default);dashboardRemember(0,header+6,400,108);}
    else {const char *message="看看回复，慢慢来。";dashboardText((400-screen->getUTF8Width(message))/2,header+54,message);}
  }else for(unsigned i=0;i<4;++i){
    const int top=first+i*height;
    if(!online||i>=codexReceiver.snapshot.count){screen->drawHLine(14,top+10,7);continue;}
    const auto &task=codexReceiver.snapshot.tasks[i];screen->setFont(u8g2_font_wqy12_t_gb2312);
    const String title=fitCodexText(task.title,251);
    const int titleWidth=screen->getUTF8Width(title.c_str());
    screen->setFontMode(1);dashboardText(27,top+10,title.c_str());
    dashboardRemember(12,top,14,13);dashboardRemember(29+titleWidth,top,12,13);
    const int baseline=top+(night?22:23);setCodexProjectFont(task.project);
    // 项目缩进保留层次，不再绘制分隔虚线。
    screen->drawLine(16,baseline-6,16,baseline-2);screen->drawHLine(16,baseline-2,5);
    dashboardText(25,baseline,fitCodexText(task.project,267).c_str());
    screen->setFont(u8g2_font_wqy12_t_gb2312);
    drawCodexBadge(task,top,height,i,now);
    // 星星最后画，文字采用透明背景，避免字体背景擦掉星星下半截。
    screen->setDrawColor(1);drawCodexStar(18,top+6);drawCodexStar(34+titleWidth,top+6);
    screen->setFontMode(0);
  }
  if(night){drawWeeklyPlan(true);dashboardRemember(12,278,380,20);}
  drawDashboardStars(night);
  // 星星、文字、状态全部完成后，再画完整飞船与鹅，白色船体也能覆盖文字。
  drawDashboardTheatre(frame,showGoose);
}
