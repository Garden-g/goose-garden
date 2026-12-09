/** 将已确认的网页北极熊渲染导出为Flash黑白bits/mask；不访问云端或设备。
 * 73个原动作帧加90/180度原地翻身帧，保持可见身体中心；逐像素回解后才写固件素材。
 */
const fs=require('node:fs'),vm=require('node:vm'),assert=require('node:assert/strict');
const {createCanvas,loadImage}=require('@napi-rs/canvas');

/** 载入既有预览函数并导出原动作/节拍表；异常使脚本失败，不写入部分素材。 */
async function main(){
  const screen=createCanvas(400,300),controls=new Map();
  const control=id=>{if(!controls.has(id))controls.set(id,{textContent:'',setAttribute(){},addEventListener(){}});return controls.get(id);};
  const box=vm.createContext({console,Date,Intl,Math,Image:class{},setInterval(){},
    document:{getElementById:id=>id==='screen'?screen:control(id),querySelectorAll:()=>[],createElement:()=>createCanvas(1,1)}});
  vm.runInContext(fs.readFileSync('design/goose-dashboard.js','utf8'),box);
  const run=code=>vm.runInContext(code,box);
  box.source=await loadImage('design/assets/loong-polar-bear.png');
  run('loongBearFrames=prepareLoongBear(source)');assert.equal(run('loongBearFrames.length'),73);
  const frames=run('loongBearFrames'),schedule=run('loongBearSchedule'),rows=run('loongBearRows');
  const stride=8,width=57,height=42,bytes=stride*height,records=[];
  let header='// Generated from approved preview by scripts/export_loong_bear.cjs; Flash only.\n#pragma once\n';
  for(let index=0;index<75;index++){
    const layer=createCanvas(width,height),pen=layer.getContext('2d'),frame=frames[index<73?index:0];
    const pivot=frame.loongAnchor,angle=index===73?Math.PI/2:index===74?Math.PI:0;
    pen.imageSmoothingEnabled=false;pen.translate(pivot.x,pivot.y);pen.rotate(angle);pen.drawImage(frame,-pivot.x,-pivot.y);
    const pixels=pen.getImageData(0,0,width,height).data,bits=new Uint8Array(bytes),mask=new Uint8Array(bytes);
    let count=0,x0=width,y0=height,x1=0,y1=0;
    for(let y=0;y<height;y++)for(let x=0;x<width;x++){
      const at=(y*width+x)*4,offset=y*stride+(x>>3),flag=1<<(x&7);
      if(pixels[at+3]>=128){
        mask[offset]|=flag;if(pixels[at]<128)bits[offset]|=flag;++count;
        x0=Math.min(x0,x);y0=Math.min(y0,y);x1=Math.max(x1,x);y1=Math.max(y1,y);
      }
    }
    assert(count>0);assert(x0>=0&&x1<width&&y0>=0&&y1<height);
    // 回解每个像素，保证导出的透明/黑白数据与网页渲染完全一致。
    for(let y=0;y<height;y++)for(let x=0;x<width;x++){
      const at=(y*width+x)*4,offset=y*stride+(x>>3),flag=1<<(x&7),opaque=!!(mask[offset]&flag);
      assert.equal(opaque,pixels[at+3]>=128);if(opaque)assert.equal(!!(bits[offset]&flag),pixels[at]<128);
    }
    records.push({bits,mask,bounds:{x0,y0,x1,y1}});
    header+=`static const uint8_t loongBearBits${index}[] PROGMEM={${bits.join(',')}};\n`;
    header+=`static const uint8_t loongBearMask${index}[] PROGMEM={${mask.join(',')}};\n`;
  }
  assert.deepEqual(records[0].bounds,records[74].bounds,'inverted bear must stay at original position');
  header+='static const uint8_t *const loongBearBits[]={'+records.map((_,i)=>'loongBearBits'+i).join(',')+'};\n';
  header+='static const uint8_t *const loongBearMask[]={'+records.map((_,i)=>'loongBearMask'+i).join(',')+'};\n';
  header+='struct LoongBearScene {uint8_t offset,count,ticks,step,action;};\n';
  header+='static const LoongBearScene loongBearScenes[]={'+schedule.map(scene=>'{'+[rows.slice(0,scene.row).reduce((sum,n)=>sum+n,0),rows[scene.row],scene.ticks,scene.step,scene.name==='right'?1:scene.name==='left'?2:scene.name==='belly'?3:0].join(',')+'}').join(',')+'};\n';
  const period=schedule.reduce((sum,scene)=>sum+scene.ticks,0);
  header+=`static constexpr unsigned kLoongBearFrames=75,kLoongBearScenes=${schedule.length},kLoongBearPeriod=${period};\n`;
  fs.writeFileSync('firmware/goose_garden/goose_loong_bear_assets.h',header);
  console.log(`LOONG_BEAR_EXPORTED frames=75 bytes=${75*bytes*2} period_ticks=${period} all_pixels_verified=1 same_flip_bounds=1`);
}
main().catch(error=>{console.error(error);process.exitCode=1;});
