/** 从已确认的自有Canvas源码导出飞船扫描线素材与鹅坐标。
 * 输入固定为design/goose-dashboard.js；无网络/浏览器/硬件操作。
 * 每条4字节：x低8位/y低8位/坐标高位与颜色/长度。白色也导出，使船体能盖住文字。
 * 输出Flash常量；失败抛出异常，日志记录帧数与字节数。
 */
const fs=require('node:fs'),vm=require('node:vm'),assert=require('node:assert/strict');
const {createCanvas,GlobalFonts}=require('@napi-rs/canvas');
GlobalFonts.registerFromPath('/System/Library/Fonts/Supplemental/Arial Unicode.ttf','BoardCN');
const canvas=createCanvas(400,300),pen=canvas.getContext('2d');
const sandbox=vm.createContext({console,Math,Intl,Date,Image:class{},setInterval(){},
  document:{createElement:()=>createCanvas(1,1),getElementById:id=>id==='screen'?canvas:{setAttribute(){},addEventListener(){}},querySelectorAll:()=>[]}});
vm.runInContext(fs.readFileSync('design/goose-dashboard.js','utf8').replaceAll('sans-serif','BoardCN'),sandbox);
// 固件播放器已改为导出帧总数/阶段元数据，拒绝混入旧全屏短剧。
assert(vm.runInContext('typeof headerRocketPreview!=="undefined"&&headerRocketPreview',sandbox));
const frameCount=vm.runInContext('adventurePeriod',sandbox);
assert.equal(frameCount,328);
const bytes=[],frames=[];
for(let frame=0;frame<frameCount;frame++){
  pen.setTransform(1,0,0,1,0,0);pen.clearRect(0,0,400,300);
  vm.runInContext(`adventureTick=${frame};drawAdventureGoose(false)`,sandbox);
  const rgba=pen.getImageData(0,0,400,300).data,offset=bytes.length;
  for(let y=0;y<300;y++)for(let x=0;x<400;){
    const at=(y*400+x)*4;if(rgba[at+3]<128){x++;continue;}
    const color=rgba[at]<160?1:0,start=x;
    while(x<400&&x-start<255){const pos=(y*400+x)*4;
      if(rgba[pos+3]<128||(rgba[pos]<160?1:0)!==color)break;x++;
    }
    bytes.push(start&255,y&255,(start>>>8)|((y>>>8)<<1)|(color<<2),x-start);
  }
  // 回放每条扫描线，核对有透明度/黑白量化后的所有像素，防止素材解码规则与导出不一致。
  const decoded=new Int8Array(400*300).fill(-1);
  for(let i=offset;i<bytes.length;i+=4){const flags=bytes[i+2],x=bytes[i]|((flags&1)<<8),y=bytes[i+1]|((flags&2)<<7),n=bytes[i+3];decoded.fill(flags&4?1:0,y*400+x,y*400+x+n);}
  for(let i=0;i<decoded.length;i++)assert.equal(decoded[i],rgba[i*4+3]<128?-1:rgba[i*4]<160?1:0);
  // 每个非透明像素必须位于顶栏，直接验证最终素材，不仅检查几何设计坐标。
  for(let y=34;y<300;y++)for(let x=0;x<400;x++)assert.equal(rgba[(y*400+x)*4+3],0);
  const t=vm.runInContext('theatreLayout()',sandbox),g=t.goose;
  frames.push({offset,length:bytes.length-offset,x:Math.round(g.x),y:Math.round(g.y),w:g.w,h:g.h,shipX:t.shipX,scene:t.scene,flags:(t.right?1:0)|(t.carrying?2:0)});
}
let out='// Generated from approved TOP-BAR rocket loop; all spans y<34; scripts/export_goose_theatre.cjs.\n#pragma once\n';
out+='static constexpr unsigned kGooseTheatreFrameCount=328;\nstruct GooseTheatreFrame {uint32_t offset,length;int16_t x,y,shipX;uint8_t w,h,scene,flags;};\n';
out+='static const uint8_t gooseTheatreSpans[] PROGMEM={\n';
for(let i=0;i<bytes.length;i+=32)out+=bytes.slice(i,i+32).join(',')+',\n';
out+='};\nstatic const GooseTheatreFrame gooseTheatreFrames[] PROGMEM={\n';
for(const f of frames)out+=`{${f.offset},${f.length},${f.x},${f.y},${f.shipX},${f.w},${f.h},${f.scene},${f.flags}},\n`;
out+='};\n';
fs.writeFileSync('firmware/goose_garden/goose_theatre_assets.h',out);
console.log('THEATRE_ASSETS_READY frames='+frames.length+' span_bytes='+bytes.length+' metadata_bytes='+frames.length*20+' verified=all_pixels_and_below_header_transparent');
