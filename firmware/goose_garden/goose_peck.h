#pragma once
#include "goose_peck_assets.h"

// 动画只在有事件时运行；底图缓冲15KB放PSRAM，结束释放，不建新线程、不改变任务/时钟。
static uint8_t *peckBackground=nullptr;
static bool peckActive=false,peckSoundSent=false;
static uint32_t peckStarted=0,peckLastFrame=0;
static int peckOriginX=0,peckOriginY=0,peckOriginH=0,peckOriginW=0,peckOriginFrame=0;
static uint32_t peckWorstDraw=0;

/** 停止前景动画并释放背景；无参数/返回值，不等待音频、不操作任务/计时器。 */
static void stopGoosePeck(){
  if(peckBackground)free(peckBackground);peckBackground=nullptr;peckActive=false;
  gooseLog("[INFO] PECK_END worst_draw_ms=%lu mic=%d",static_cast<unsigned long>(peckWorstDraw),voiceMicOpen.load());
}

/** 按透明掩码合成一只侧脸像素鹅；index为0..23，x/y为左上角，height为完整身体像素高，无堆分配。 */
static void drawPeckSprite(int index,int x,int y,int height){
  const auto &s=peckSprites[index];const int width=height*s.w/s.h,stride=(s.w+7)/8;
  // 最近邻只落整数像素，白羽毛遮住后面的任务字，透明处保留原背景。
  for(int dy=0;dy<height;++dy){const int sy=dy*s.h/height;
    for(int dx=0;dx<width;++dx){const int sx=dx*s.w/width,at=sy*stride+sx/8,bit=1<<(sx%8);
      if(pgm_read_byte(s.mask+at)&bit){screen->setDrawColor((pgm_read_byte(s.bits+at)&bit)?1:0);screen->drawPixel(x+dx,y+dy);}
    }
  }
  screen->setDrawColor(1);
}

/** 在冻结底图上演出；now为millis，返回void，不延时、不重新排版，最多约15fps。 */
static void drawGoosePeck(uint32_t now){
  const uint32_t elapsed=now-peckStarted;float size=1,progress=0,lunge=0;
  bool visible=true;int index=peckOriginFrame;
  if(elapsed<720)visible=elapsed%360<220;
  else if(elapsed<2520){
    const int stage=min(4,int((elapsed-720)/360));const float levels[]={1.35f,1.8f,2.5f,3.25f,4.1f};
    size=levels[stage];progress=(stage+1)/5.f;visible=(elapsed-720)%360<250;index=16+stage%4;
  }else if(elapsed<5350){
    size=4.1f;progress=1;index=20;
    if(elapsed>=2650){const int cycle=(elapsed-2650)/800,part=(elapsed-2650)%800;
      if(cycle<3){if(part>=180&&part<260)lunge=1-powf(1-(part-180)/80.f,3);
        else if(part>=260&&part<440)lunge=powf(1-(part-260)/180.f,2);}
    }
    index=lunge>.55f?23:lunge>.12f?22:20;
  }else{const float back=min(1.f,(elapsed-5350)/1100.f);progress=powf(1-back,3);size=1+3.1f*progress;}
  const auto &s=peckSprites[index];const float growth=(size-1)/3.1f;
  const int height=lroundf((peckOriginH+(202-peckOriginH)*growth)*(1+lunge*.05f));
  const int width=height*s.w/s.h;
  const int center=lroundf(peckOriginX+(208-peckOriginX)*progress+lunge*7);
  const int foot=lroundf(peckOriginY+(283-peckOriginY)*progress-lunge*2);
  if(visible){
    drawPeckSprite(index,center-width/2,foot-height,height);
    if(lunge>.65f){const float tipX=center+width/2,tipY=foot-height+height*.17f;
      for(float angle: {-1.5f,-.9f,-.25f,.45f,1.1f})screen->drawLine(lroundf(tipX+cosf(angle)*7),lroundf(tipY+sinf(angle)*7),lroundf(tipX+cosf(angle)*17),lroundf(tipY+sinf(angle)*17));
    }
  }
  if(elapsed>=2520&&elapsed<5350){
    screen->setDrawColor(0);screen->drawRBox(18,71,147,43,10);screen->setDrawColor(1);screen->drawRFrame(18,71,147,43,10);
    screen->setDrawColor(0);screen->drawTriangle(155,108,177,108,164,95);screen->setDrawColor(1);screen->drawLine(164,95,177,108);screen->drawLine(155,108,177,108);
    screen->drawXBMP(29,78,126,28,peckCaption);
  }
}

/** 非阻塞领取超时事件；focus优先，专注期间延后；首次抓取底图由下一次绘制完成。 */
static void pollGoosePeck(uint32_t now){
  if(peckActive){
    if(now-peckStarted>=6800||focus.phase!=GooseFocus::Idle){stopGoosePeck();return;}
    if(!peckSoundSent&&now-peckStarted>=2520){peckSoundSent=true;if(!goosePlayPeck())gooseLog("[WARN] PECK_AUDIO busy skipped");}
  }else if(focus.phase==GooseFocus::Idle&&codexReceiver.online(now)&&codexReceiver.takePeck()){
    prefs.putUInt("peck_seq",codexReceiver.consumedPecks());
    peckActive=true;peckSoundSent=false;peckStarted=now;peckLastFrame=now-67;peckWorstDraw=0;
    gooseLog("[INFO] PECK_START source=followup30 mic=0");
  }
}
