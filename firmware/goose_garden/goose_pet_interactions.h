#pragma once
#include "goose_pet_interaction_assets.h"

/** 缩放Flash透明小帧并裁到屏幕；bits/mask为1bit素材，源/目标尺寸均为像素，无堆分配/浮点计算。 */
static void drawPetMasked(const uint8_t *bits,const uint8_t *mask,int sw,int sh,int stride,int x,int y,int w,int h){
  for(int dy=max(0,-y);dy<h&&y+dy<300;++dy){
    const int sy=dy*sh/h;
    for(int dx=max(0,-x);dx<w&&x+dx<400;++dx){
      const int sx=dx*sw/w,at=sy*stride+sx/8,flag=1<<(sx%8);
      if(pgm_read_byte(mask+at)&flag){screen->setDrawColor((pgm_read_byte(bits+at)&flag)?1:0);screen->drawPixel(x+dx,y+dy);}
    }
  }
  screen->setDrawColor(1);
}

/** 画原compact鹅；frame为0..27、坐标可在顶栏外，尺寸为目标像素；无分配/异常。 */
static void drawPetGoose(unsigned frame,int x,int y,int w,int h){
  drawPetMasked(compactGooseBits[frame],compactGooseMask[frame],40,43,5,x,y,w,h);
}

/** 画预导出的80拍打招呼；showGoose为啄屏冻结底图时是否保留鹅，無新素材/缓存/声音。 */
static void drawPetHello(bool showGoose){
  const auto &p=petHelloFrames[petHelloTick];
  drawPetMasked(loongBearBits[p.bf],loongBearMask[p.bf],56,42,8,p.bx,p.by,56,42);
  if(showGoose)drawPetGoose(p.gf,p.gx,p.gy,40,43);
  dashboardGooseX=p.gx;dashboardGooseY=p.gy;dashboardGooseW=40;dashboardGooseH=43;dashboardGooseFrame=p.gf;
  if(p.spark&&showGoose){screen->drawLine(165,6,165,2);screen->drawLine(168,9,172,7);screen->drawLine(164,15,168,18);}
}

/** 全屏专注双宠；tick为450ms逻辑拍，showGoose供冻结底图使用；全部坐标/旋转查Flash表，无声音或网络。 */
static void drawFocusPets(uint16_t tick,bool showGoose=true){
  const unsigned index=tick%136;const auto &p=focusPetFrames[index];
  if(showGoose)drawPetGoose(p.gf,p.gx,p.gy,60,65);
  if(p.stage==3){
    drawPetMasked(petSpinBits[p.spin],petSpinMask[p.spin],64,64,8,p.bx-32,p.by-32,64,64);
    if(p.impact){
      const int dx=p.bx<200?1:-1,dy=p.by<150?1:-1;
      screen->drawLine(p.bx-dx*15,p.by,p.bx-dx*21,p.by);
      screen->drawLine(p.bx,p.by-dy*15,p.bx,p.by-dy*21);
      screen->drawLine(p.bx-dx*12,p.by-dy*12,p.bx-dx*18,p.by-dy*18);
    }
    // 气泡和熊身体分别绘制；文字保持正向，坐标已在导出时验证不挡倒计时。
    const int x=p.bubbleX,y=p.bubbleY,mx=x+22,my=y+11;
    screen->drawRFrame(x,y,44,23,5);
    if(abs(p.bx-mx)>abs(p.by-my)){
      const int edge=mx<p.bx?x+44:x,base=max(y+6,min(y+17,int(p.by)));
      screen->drawLine(edge,base-3,edge+(mx<p.bx?6:-6),base);screen->drawLine(edge,base+3,edge+(mx<p.bx?6:-6),base);
    }else{
      const int edge=my<p.by?y+23:y,base=max(x+6,min(x+38,int(p.bx)));
      screen->drawLine(base-3,edge,base,edge+(my<p.by?6:-6));screen->drawLine(base+3,edge,base,edge+(my<p.by?6:-6));
    }
    screen->setFont(u8g2_font_wqy12_t_gb2312);screen->drawUTF8(mx-screen->getUTF8Width("芜湖")/2,y+16,"芜湖");
  }else drawPetMasked(loongBearBits[p.bf],loongBearMask[p.bf],56,42,8,p.bx,p.by,84,63);
  if(p.stage==1){screen->setFont(u8g2_font_wqy12_t_gb2312);screen->drawUTF8(index%4<2?140:218,198,index%4<2?"嘎？":"哼！");}
  if(p.stage==2){screen->drawLine(182,224,179,217);screen->drawLine(197,225,202,219);screen->drawLine(183,252,179,258);}
}
