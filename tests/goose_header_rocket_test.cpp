// 在电脑上运行实际板端播放器：检查328拍全部阶段的顶栏裁切、暂停和millis回绕；不连接设备。
#include <algorithm>
#include <cassert>
#include <cmath>
#include <cstdint>
#include <cstring>
#include <cstdio>
#include <atomic>
using std::min;using std::max;
#define PROGMEM
#define pgm_read_byte(p) (*reinterpret_cast<const uint8_t *>(p))
static const uint8_t *const goose_bits[28]={},*const goose_mask[28]={};
static const uint8_t u8g2_font_wqy12_t_gb2312[]={0},u8g2_font_6x10_tf[]={0};
static int manualAction=-1;static uint32_t frameNumber=0;
/** 测试日志无副作用；格式和参数沿用固件日志接口，无返回/异常。 */
static void gooseLog(const char *,...){}
struct RecordingScreen {
  int pixels=0,maxY=-1,minY=300,minX=400,maxX=-1,color=1;bool protectClock=false;
  /** c为0/1墨色；仅保存状态，无返回/异常。 */
  void setDrawColor(int c){assert(c==0||c==1);color=c;}
  /** x/y为逻辑像素；越界则assert失败，记录最下方写入位置。 */
  void drawPixel(int x,int y){assert(x>=0&&x<400&&y>=0&&y<300);if(protectClock)assert(!(x>=70&&x<=330&&y>=64&&y<=151));++pixels;maxY=max(maxY,y);minY=min(minY,y);minX=min(minX,x);maxX=max(maxX,x);}
  /** x/y和n为水平扫描线；逐像素验证真实导出数据不会绕回，无返回。 */
  void drawHLine(int x,int y,int n){for(int i=0;i<n;++i)drawPixel(x+i,y);}
  /** 其余方法只让同一头文件的无关文字/星空函数通过链接，本测试不调用它们。 */
  void setFont(const uint8_t *){}
  /** value为UTF8占位文本，返回保守宽度；本测试不绘制待办。 */
  int getUTF8Width(const char *value){return int(strlen(value))*6;}
  /** 返回占位字体高度，不访问字体或设备。 */
  int getMaxCharHeight(){return 12;}
  /** x/y/text为无关文字参数；本测试不调用，无返回。 */
  void drawUTF8(int,int,const char *){}
  /** 圆形参数为无关待办项目符号；本测试不调用，无返回。 */
  void drawCircle(int,int,int){}
  /** 实际光栅化线段，逐像素检查气泡尾巴/撞击线不会越界或擦到计时数字。 */
  void drawLine(int x,int y,int tx,int ty){int dx=abs(tx-x),sx=x<tx?1:-1,dy=-abs(ty-y),sy=y<ty?1:-1,err=dx+dy;for(;;){drawPixel(x,y);if(x==tx&&y==ty)break;int e=2*err;if(e>=dy){err+=dy;x+=sx;}if(e<=dx){err+=dx;y+=sy;}}}
  /** 三角参数为星空占位；本测试不调用，无返回。 */
  void drawTriangle(int,int,int,int,int,int){}
  /** 矩形参数为星空占位；本测试不调用，无返回。 */
  void drawBox(int,int,int,int){}
  /** 验证气泡矩形边界；测试用外接轮廓比真实圆角更严格。 */
  void drawRFrame(int x,int y,int w,int h,int){drawHLine(x,y,w);drawHLine(x,y+h-1,w);for(int i=0;i<h;++i){drawPixel(x,y+i);drawPixel(x+w-1,y+i);}}
};
static RecordingScreen recorder;static RecordingScreen *screen=&recorder;
#include "../firmware/goose_garden/goose_todo_protocol.h"
static GooseTodo::View todoView;static uint32_t todoRevision=0;
/** 无设备测试时钟，返回固定0，不访问硬件。 */
static uint32_t millis(){return 0;}
/** 无设备空清单，返回常量帧，不访问NVS。 */
static const uint8_t *todoBytes(){static const uint8_t empty[]={1,0};return empty;}
#include "../firmware/goose_garden/goose_loong_protocol.h"
static GooseLoong::Message loongDisplayed;static std::atomic<uint32_t> loongDrawnSequence{0};
#include "../firmware/goose_garden/goose_dashboard_scene.h"
/** 测试真实native渲染器的所有帧、暂停/恢复及计时回绕；失败assert中止，成功返回0。 */
int main(){
  recorder.protectClock=true;
  for(unsigned i=0;i<136;++i){
    const auto &p=focusPetFrames[i];assert(p.gf<28&&p.bf<73&&p.spin<8);
    if(i<48)assert(p.bf>=14&&p.bf<22);
    if(i>=112)assert(p.bf>=6&&p.bf<14);
    if(i>=81&&i<112&&i!=96)assert(p.gx!=focusPetFrames[i-1].gx);
    drawFocusPets(i);
  }
  recorder.protectClock=false;
  for(petHelloTick=0;petHelloTick<80;++petHelloTick){const auto &p=petHelloFrames[petHelloTick];assert(p.gf<28&&p.bf<73);drawPetHello(true);}
  petHelloTick=-1;
  puts("PASS native dual pets: 136 focus frames / 80 hello frames / all pixel bounds / clock avoidance / facing / goose keeps moving");
  unsigned bearScenes=0;
  for(loongBearTick=0;loongBearTick<kLoongBearPeriod;++loongBearTick){
    const auto p=GooseBear::pose(loongBearTick);assert(p.frame<75&&p.dx>=-5&&p.dx<=5);
    bearScenes|=1U<<p.scene;recorder.pixels=0;recorder.maxY=-1;recorder.minY=300;recorder.minX=400;recorder.maxX=-1;
    dashboardRectCount=0;drawDashboardBear();
    assert(recorder.pixels>0&&recorder.minX>=337&&recorder.maxX<394&&recorder.minY>=36&&recorder.maxY<78);
  }
  assert(bearScenes==32767);loongBearTick=0;
  char label[40];const time_t now=1792584000; // 2026-10-21 12:00 UTC / 20:00 China.
  assert(GooseLoong::formatSentTime(now-59,now,label,sizeof(label))&&!strcmp(label,"刚刚"));
  assert(GooseLoong::formatSentTime(now-60,now,label,sizeof(label))&&!strcmp(label,"1 分钟前"));
  assert(GooseLoong::formatSentTime(now-299,now,label,sizeof(label))&&!strcmp(label,"4 分钟前"));
  assert(GooseLoong::formatSentTime(now-300,now,label,sizeof(label))&&!strcmp(label,"19:55"));
  assert(GooseLoong::formatSentTime(now-86400,now,label,sizeof(label))&&!strcmp(label,"10月20日 20:00"));
  assert(!GooseLoong::formatSentTime(0,now,label,sizeof(label))&&!label[0]);
  assert(GooseLoong::formatSentTime(now+100,now,label,sizeof(label))&&!strcmp(label,"刚刚"));
  puts("PASS native bear: all 218 ticks / 15 scenes / fixed bounds; sent time boundaries");
  unsigned scenes=0;int totalPixels=0;
  for(theatreTick=0;theatreTick<kGooseTheatreFrameCount;++theatreTick){
    recorder.pixels=0;recorder.maxY=-1;drawDashboardTheatre(0,true);
    assert(recorder.maxY<34);totalPixels+=recorder.pixels;
    scenes|=1U<<gooseTheatreFrames[theatreTick].scene;
    const auto &f=gooseTheatreFrames[theatreTick];
    for(unsigned at=f.offset;at<f.offset+f.length;at+=4){
      const unsigned flags=gooseTheatreSpans[at+2],y=gooseTheatreSpans[at+1]|((flags&2)<<7);
      assert(y<34);
    }
  }
  assert(scenes==255&&totalPixels>0);
  theatreTick=0;theatreLastClock=0;assert(!pollDashboardTheatre(99,true));
  assert(pollDashboardTheatre(8000,true)&&theatreTick==80);
  assert(!pollDashboardTheatre(18000,false)&&theatreTick==80);
  pollDashboardTheatre(18100,true);assert(theatreTick==81);
  theatreTick=327;theatreLastClock=19000;pollDashboardTheatre(19100,true);assert(theatreTick==0);
  theatreTick=0;theatreLastClock=UINT32_MAX-49;pollDashboardTheatre(50,true);assert(theatreTick==1);
  // 三轮火箭之后仅触发一次打招呼，演出期间冻结故事，专注暂停后不追赶时间。
  petHelloTick=-1;petHelloCycles=0;
  uint32_t testNow=100000;
  for(unsigned i=0;i<3;++i){theatreTick=327;theatreLastClock=testNow;testNow+=100;assert(pollDashboardTheatre(testNow,true));assert(i==2?petHelloTick==0:petHelloTick==-1);}
  const uint32_t heldStory=theatreTick;
  testNow+=4000;assert(!pollDashboardTheatre(testNow,false)&&petHelloTick==0);
  testNow+=100;assert(pollDashboardTheatre(testNow,true)&&petHelloTick==1&&theatreTick==heldStory);
  testNow+=7900;assert(pollDashboardTheatre(testNow,true)&&petHelloTick==-1&&theatreTick==heldStory);
  puts("PASS hello lifecycle: auto once per 3 loops / story freeze / focus pause / resume / finish");
  printf("PASS native header renderer: 328 frames / all 8 scenes / all pixels y<34 / pause-resume / cycle / millis rollover; pixels=%d\n",totalPixels);
}
