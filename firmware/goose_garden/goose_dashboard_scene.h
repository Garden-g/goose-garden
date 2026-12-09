#pragma once
#include "goose_theatre_assets.h"
#include "goose_compact_assets.h"
#include "goose_loong_bear.h"
#include "goose_loong_time.h"

// 仅保存小坐标表/节拍，全部飞船素材直接读Flash；无新任务、视频解码、录音或常驻画面副本。
struct DashboardRect {int16_t x,y,w,h;};
static DashboardRect dashboardRects[96];
static uint8_t dashboardRectCount=0;
static uint32_t theatreTick=0,theatreLastClock=0,dashboardStarSeed=0,dashboardWorstDraw=0;
static uint16_t loongBearTick=0,focusPetTick=0;
static int16_t petHelloTick=-1;
static uint8_t petHelloCycles=0;
static int dashboardGooseX=106,dashboardGooseY=-8,dashboardGooseW=40,dashboardGooseH=43,dashboardGooseFrame=0;

/** 登记信息边界；坐标为400×300逻辑像素，表满时忽略多余边界，无堆分配/异常。 */
static void dashboardRemember(int x,int y,int w,int h){
  if(dashboardRectCount<96)dashboardRects[dashboardRectCount++]={int16_t(x),int16_t(y),int16_t(w),int16_t(h)};
}

/** 画UTF8并为星星避让；x/y为基线、value为已有字体支持的文本，无分配/异常。 */
static void dashboardText(int x,int y,const char *value){
  const int width=screen->getUTF8Width(value),size=screen->getMaxCharHeight();
  dashboardRemember(x-12,y-size-4,width+18,size+10);screen->drawUTF8(x,y,value);
}

/** 在已确认的电量下方小区域绘制当前熊帧；只读取Flash，透明像素不改背景，无堆分配。 */
static void drawDashboardBear(){
  if(petHelloTick>=0)return;
  dashboardRemember(337,36,57,42);const auto pose=GooseBear::pose(loongBearTick);
  const uint8_t *bits=loongBearBits[pose.frame],*mask=loongBearMask[pose.frame];
  for(int y=0;y<42;++y)for(int x=max(0,-int(pose.dx));x<min(57,57-int(pose.dx));++x){
    const unsigned at=y*8+x/8,flag=1u<<(x%8);
    if(pgm_read_byte(mask+at)&flag){screen->setDrawColor((pgm_read_byte(bits+at)&flag)?1:0);screen->drawPixel(337+pose.dx+x,36+y);}
  }
  screen->setDrawColor(1);
}

/** 非阻塞推进短剧；now为millis、advance为是否允许前进，返回本次是否需要重绘；专注/啄屏时冻结，不追赶暂停时间。 */
static bool pollDashboardTheatre(uint32_t now,bool advance){
  if(!advance){theatreLastClock=now;return false;}
  if(now-theatreLastClock<100)return false;
  if(petHelloTick>=0){
    const unsigned steps=(now-theatreLastClock)/100;theatreLastClock+=steps*100;
    petHelloTick+=steps;
    if(petHelloTick>=80){petHelloTick=-1;gooseLog("[INFO] PET_HELLO_END");}
    return true;
  }
  const unsigned old=gooseTheatreFrames[theatreTick].scene;
  const uint32_t steps=(now-theatreLastClock)/100;theatreLastClock+=steps*100;
  const bool wrapped=theatreTick+steps>=kGooseTheatreFrameCount;
  theatreTick=(theatreTick+steps)%kGooseTheatreFrameCount;
  if(wrapped&&++petHelloCycles%3==0){petHelloTick=0;gooseLog("[INFO] PET_HELLO_START");return true;}
  const unsigned scene=gooseTheatreFrames[theatreTick].scene;
  if(old!=scene)gooseLog("[INFO] THEATRE_STAGE scene=%u tick=%lu",scene,static_cast<unsigned long>(theatreTick));
  return (scene!=0&&scene!=7)||scene!=old;
}

/** 取当前鹅框/动作；frame为原来的自动/手机动作，固定素材与鹅分层，无返回值/分配。 */
static void dashboardLocateGoose(int frame){
  const auto &f=gooseTheatreFrames[theatreTick];
  dashboardGooseX=f.x;dashboardGooseY=f.y;dashboardGooseW=f.w;dashboardGooseH=f.h;
  dashboardGooseFrame=((f.flags&1)?0:8)+(theatreTick/2)%8;
  if(manualAction>=0)dashboardGooseFrame=frame;
}

/** 黑白鹅按透明掩码缩放；frame为0..27，x/y允许屏外，目标尺寸w/h；边界先裁切，不让负坐标绕回，无堆分配。 */
static void drawDashboardGoose(int frame,int x,int y,int w,int h,int clipX=0,int clipY=0,int clipRight=400,int clipBottom=300){
  clipX=max(0,clipX);clipY=max(0,clipY);clipRight=min(400,clipRight);clipBottom=min(300,clipBottom);
  if(clipX>=clipRight||clipY>=clipBottom)return;
  frame=max(0,min(27,frame));
  // 专门的小像素帧不做第二次缩放，连续的1px轮廓不会再被抽样成虚线。
  if(w==40&&h==43){
    for(int dy=max(0,clipY-y);dy<43&&y+dy<clipBottom;++dy)for(int dx=max(0,clipX-x);dx<40&&x+dx<clipRight;++dx){
      const int at=dy*5+dx/8,bit=1<<(dx%8);
      if(pgm_read_byte(compactGooseMask[frame]+at)&bit){screen->setDrawColor((pgm_read_byte(compactGooseBits[frame]+at)&bit)?1:0);screen->drawPixel(x+dx,y+dy);}
    }
    screen->setDrawColor(1);return;
  }
  constexpr int sourceW=108,sourceH=117,stride=14;
  for(int dy=max(0,clipY-y);dy<h&&y+dy<clipBottom;++dy){
    const int sy=dy*sourceH/h;
    for(int dx=max(0,clipX-x);dx<w&&x+dx<clipRight;++dx){
      const int sx=dx*sourceW/w,at=sy*stride+sx/8,bit=1<<(sx%8);
      if(pgm_read_byte(goose_mask[frame]+at)&bit){screen->setDrawColor((pgm_read_byte(goose_bits[frame]+at)&bit)?1:0);screen->drawPixel(x+dx,y+dy);}
    }
  }
  screen->setDrawColor(1);
}

#include "goose_pet_interactions.h"

/** 叠加仅在顶栏的火箭与清晰小鹅；showGoose=false保留飞船，用于原啄屏动画冻结底图；无堆分配/网络操作。 */
static void drawDashboardTheatre(int frame,bool showGoose){
  if(petHelloTick>=0){drawPetHello(showGoose);return;}
  dashboardLocateGoose(frame);
  const auto &f=gooseTheatreFrames[theatreTick];
  const uint32_t end=f.offset+f.length;
  for(uint32_t at=f.offset;at<end;at+=4){
    const auto *p=gooseTheatreSpans+at;const uint8_t flags=pgm_read_byte(p+2);
    const int x=pgm_read_byte(p)|((flags&1)<<8),y=pgm_read_byte(p+1)|((flags&2)<<7),length=pgm_read_byte(p+3);
    // 素材导出已逐像素验证，播放端再限制y<34，任何故事阶段都不能改到下方信息。
    if(y>=34)continue;screen->setDrawColor((flags&4)?1:0);screen->drawHLine(x,y,length);
  }
  screen->setDrawColor(1);
  if(showGoose){
    const bool passenger=f.flags&2;
    drawDashboardGoose(dashboardGooseFrame,dashboardGooseX,dashboardGooseY,dashboardGooseW,dashboardGooseH,
      passenger?f.shipX-3:0,passenger?4:0,passenger?f.shipX+21:400,passenger?24:34);
  }
}

/** 轻量星星散列；value为编号/轮次，返回无符号值，不调用网络、不分配。 */
static uint32_t dashboardStarHash(uint32_t value){
  uint32_t x=value^dashboardStarSeed;x=(x^(x>>16))*0x45d9f3bU;x=(x^(x>>16))*0x45d9f3bU;return x^(x>>16);
}

/** 单颗星的明灭半径；编号index和base为固定值，沿用450ms帧号；0代表短暂熄灭，无异常。 */
static int dashboardStarRadius(unsigned index,int base){
  const uint32_t period=40+dashboardStarHash(index+97)%40,shift=dashboardStarHash(index+211)%period;
  const uint32_t frame=frameNumber+shift,cycle=frame/period,phase=frame%period;
  const int step=int(phase)-int(dashboardStarHash(index*131+cycle*977+311)%(period-6));
  if(step<0||step>5)return base;
  const int levels[]={1,min(3,base+1),min(3,base+1),1,0,1};return levels[step];
}

/** 检查星星是否靠近信息；x/y为中心、padding为最大半径，返回是否需避让，无异常。 */
static bool dashboardStarBlocked(int x,int y,int padding){
  for(unsigned i=0;i<dashboardRectCount;++i){const auto &a=dashboardRects[i];
    if(x+padding>=a.x&&x-padding<=a.x+a.w&&y+padding>=a.y&&y-padding<=a.y+a.h)return true;}
  return false;
}

/** 绘制五角星；x/y为中心、radius=2..4，outline为空心；整数顶点，少量图元，无分配。 */
static void drawDashboardSkyStar(int x,int y,int radius,bool outline){
  const float pi=3.141592653589793f;int px[10],py[10];
  for(int i=0;i<10;++i){const float angle=-pi/2+i*pi/5,r=i%2?radius*.44f:radius;px[i]=x+lroundf(cosf(angle)*r);py[i]=y+lroundf(sinf(angle)*r);}
  for(int i=0;i<10;++i){const int next=(i+1)%10;
    if(outline)screen->drawLine(px[i],py[i],px[next],py[next]);
    else screen->drawTriangle(x,y,px[i],py[i],px[next],py[next]);}
}

/** 在信息空白处补星空；night由外部排版决定，已登记文字/徽标不会被星星干扰；无分配。 */
static void drawDashboardStars(bool night){
  dashboardRemember(345,10,38,20);dashboardRemember(8,31,384,7);dashboardRemember(8,(night?146:174)+2,384,7);
  screen->setDrawColor(1);
  for(unsigned i=0;i<132;++i){
    const int x=5+(i*83)%390,y=5+(i*47)%290,kind=i%12,base=kind==0?2:1,padding=kind==0?4:kind<4?3:2;
    if(dashboardStarBlocked(x,y,padding))continue;const int r=dashboardStarRadius(i,base);if(!r)continue;
    if(kind==0)drawDashboardSkyStar(x,y,r+1,i%24==0);
    else if(kind<4)drawDashboardSkyStar(x,y,min(3,r+1),false);
    else screen->drawBox(x,y,r>1?2:1,r>1?2:1);
  }
}

/** 绘制真实未完成待办于左侧；白天8项、夜间6项，8秒翻页，右侧留给Loong。 */
static void drawDashboardTodos(bool night){
  static uint32_t displayedRevision=UINT32_MAX,pageStarted=0;
  if(displayedRevision!=todoRevision){displayedRevision=todoRevision;pageStarted=millis();}
  const unsigned capacity=night?6:8,pages=max(1U,(unsigned(todoView.count)+capacity-1)/capacity);
  const unsigned page=((millis()-pageStarted)/8000)%pages;
  screen->setFont(u8g2_font_wqy12_t_gb2312);dashboardText(12,48,"ToDo");
  char label[32];snprintf(label,sizeof(label),"%u项",todoView.count);dashboardText(65,48,label);
  if(pages>1){snprintf(label,sizeof(label),"%u/%u",page+1,pages);screen->setFont(u8g2_font_6x10_tf);dashboardText(158,48,label);}
  screen->setFont(u8g2_font_wqy12_t_gb2312);
  if(!todoView.count)dashboardText(28,80,"暂时没有待办");
  const unsigned end=min(unsigned(todoView.count),page*capacity+capacity);
  for(unsigned index=page*capacity;index<end;++index){
    const int baseline=64+(index-page*capacity)*14;
    screen->drawCircle(17,baseline-4,2);dashboardRemember(13,baseline-8,9,9);
    char part[GooseTodo::kMaxNameBytes+4]={};const size_t length=todoView.lengths[index];
    memcpy(part,todoBytes()+todoView.offsets[index],length);size_t used=length;
    bool shortened=false;
    while(used&&screen->getUTF8Width(part)>158){
      --used;while(used&&(static_cast<uint8_t>(part[used])&0xc0)==0x80)--used;
      part[used]=0;shortened=true;
    }
    if(shortened){
      while(used){strcpy(part+used,"..");if(screen->getUTF8Width(part)<=158)break;
        part[used]=0;--used;while(used&&(static_cast<uint8_t>(part[used])&0xc0)==0x80)--used;}
      strcpy(part+used,"..");
    }
    dashboardText(28,baseline,part);
  }
  dashboardText(216,48,"Loong");
  drawDashboardBear();
  if(!loongDisplayed.sequence){dashboardText(216,80,"等 Loong 来说点什么。");return;}
  // 给北极熊留出独立空间；长标题只省略尾部，不能把字压到熊身上。
  char title[52]={};strncpy(title,loongDisplayed.title,sizeof(title)-3);size_t titleUsed=strlen(title);
  while(titleUsed&&screen->getUTF8Width(title)>121){
    --titleUsed;while(titleUsed&&(static_cast<uint8_t>(title[titleUsed])&0xc0)==0x80)--titleUsed;
    strcpy(title+titleUsed,"..");
  }
  dashboardText(216,74,title);
  // 正文最多56码点，每行按真实字体宽度折行；最多四行，夜间也不覆盖Codex。
  char line[229]={};size_t used=0;unsigned row=0;
  const char *source=loongDisplayed.body;
  while(*source&&row<4){
    const uint8_t lead=static_cast<uint8_t>(*source);
    const unsigned count=lead<0x80?1:(lead&0xe0)==0xc0?2:(lead&0xf0)==0xe0?3:4;
    memcpy(line+used,source,count);line[used+count]=0;
    if(used&&screen->getUTF8Width(line)>172){
      line[used]=0;dashboardText(216,(night?90:94)+row*(night?12:14),line);++row;used=0;
      if(row>=4)break;memcpy(line,source,count);
    }
    used+=count;line[used]=0;source+=count;
  }
  if(used&&row<4)dashboardText(216,(night?90:94)+row*(night?12:14),line);
  char sentLabel[40]={};
  if(GooseLoong::formatSentTime(loongDisplayed.created,time(nullptr),sentLabel,sizeof(sentLabel)))
    dashboardText(388-screen->getUTF8Width(sentLabel),night?139:161,sentLabel);
  // 只有真正走到绘制分支才确认显示；专注全屏期间不谎报已经给用户看过。
  loongDrawnSequence.store(loongDisplayed.sequence);
}
