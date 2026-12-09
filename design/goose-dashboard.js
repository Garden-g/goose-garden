// 本机浏览器预览：只读取本地Codex状态API，不连接开发板或调用云端模型。
const canvas = document.getElementById('screen');
const ctx = canvas.getContext('2d');
const sprite = new Image();
const compactSprite = new Image();
const loongBearSprite = new Image();
let loongBearFrames=[];
// 使用用户原图中全部11行动作，不生成或重画宠物。
const loongBearRows=[6,8,8,4,5,8,6,6,6,8,8];
let loongBearForced=null,loongBearForcedAt=0;
// 演出仍沿用450ms tick；平静动作多停留，翻肚皮只是偶尔出现。
const loongBearSchedule=[
  {name:'idle',label:'眨眨眼',row:0,ticks:22,step:2},
  {name:'right',label:'向右走两步',row:1,ticks:8,step:1},
  {name:'left',label:'慢悠悠走回来',row:2,ticks:8,step:1},
  {name:'look',label:'东张西望',row:9,ticks:16,step:2},
  {name:'wave',label:'抬爪打招呼',row:3,ticks:8,step:2},
  {name:'idle',label:'安静陪着你',row:0,ticks:18,step:2},
  {name:'think',label:'认真想一想',row:7,ticks:12,step:2},
  {name:'jump',label:'开心蹦一下',row:4,ticks:10,step:2},
  {name:'wait',label:'歪头等你',row:6,ticks:12,step:2},
  {name:'sleep',label:'困困地打个盹',row:5,ticks:20,step:2},
  {name:'review',label:'抬头瞅瞅',row:8,ticks:12,step:2},
  {name:'look-back',label:'转头看看后面',row:10,ticks:16,step:2},
  {name:'idle',label:'发一小会儿呆',row:0,ticks:24,step:2},
  {name:'belly',label:'四脚朝天，躺一会儿',row:0,ticks:14,step:2},
  {name:'idle',label:'翻回来，继续陪你',row:0,ticks:18,step:2},
];
let compactMonochrome;
let mode = 'walk', tick = 0, paused = false;
let monochrome;
let previewMode='clear', renderScale=1;
// 只用于网页演出的前景层；快照冻结原画面，绝不写入真实设备或任务状态。
let peckPreview=null;
let codexPeckSequence=null,codexPeckPending=0;

/** 将原有鹅素材转换到预览用单色画布；参数为已加载图片，返回 Canvas；像素读取失败会抛出浏览器异常。 */
function makeMonochrome(image) {
  const layer = document.createElement('canvas');
  layer.width = image.width; layer.height = image.height;
  const pen = layer.getContext('2d'); pen.drawImage(image, 0, 0);
  const data = pen.getImageData(0, 0, layer.width, layer.height);
  for (let i = 0; i < data.data.length; i += 4) {
    const luminance = .299 * data.data[i] + .587 * data.data[i+1] + .114 * data.data[i+2];
    const v = luminance < 160 ? 0 : 255;
    data.data[i] = data.data[i+1] = data.data[i+2] = v;
    data.data[i+3] = data.data[i+3] >= 128 ? 255 : 0;
  }
  pen.putImageData(data, 0, 0); return layer;
}

/** 提取用户原北极熊图集中73个有效帧；image为8×11图集，返回56×42画布数组，保存动作行偏移。 */
function prepareLoongBear(image){
  const cellW=image.width/8,cellH=image.height/11;
  const source=document.createElement('canvas');source.width=image.width;source.height=image.height;
  const pen=source.getContext('2d');pen.drawImage(image,0,0);
  const pixels=pen.getImageData(0,0,source.width,source.height).data;
  let left=cellW,top=cellH,right=0,bottom=0;
  const cells=[];let offset=0;
  loongBearRows.forEach((count,row)=>{for(let column=0;column<count;column++)cells.push({row,column,index:offset++});});
  // 所有动作采用同一裁切/比例，跳跃原有的上下位移也保留，不能逐帧放大补齐。
  for(const cell of cells)for(let y=0;y<cellH;y++)for(let x=0;x<cellW;x++){
    if(pixels[((cell.row*cellH+y)*source.width+cell.column*cellW+x)*4+3]<128)continue;
    left=Math.min(left,x);right=Math.max(right,x);top=Math.min(top,y);bottom=Math.max(bottom,y);
  }
  if(right<left||bottom<top)return [];
  const cropW=right-left+1,cropH=bottom-top+1,scale=Math.min(54/cropW,40/cropH);
  const w=Math.round(cropW*scale),h=Math.round(cropH*scale),frames=[];
  for(const cell of cells){
    const layer=document.createElement('canvas');layer.width=56;layer.height=42;
    const out=layer.getContext('2d');out.imageSmoothingEnabled=false;
    out.drawImage(image,cell.column*cellW+left,cell.row*cellH+top,cropW,cropH,Math.floor((56-w)/2),42-h,w,h);
    const data=out.getImageData(0,0,56,42),original=new Uint8ClampedArray(data.data);
    // 黑白屏没有浅灰轮廓：保留眼鼻，加一像素闭合边缘，让白熊在白底仍清楚。
    for(let y=0;y<42;y++)for(let x=0;x<56;x++){
      const at=(y*56+x)*4;if(original[at+3]<128){data.data[at+3]=0;continue;}
      const boundary=x===0||x===55||y===0||y===41||
        [[-1,0],[1,0],[0,-1],[0,1]].some(([dx,dy])=>original[((y+dy)*56+x+dx)*4+3]<128);
      const luminance=.299*original[at]+.587*original[at+1]+.114*original[at+2];
      // 眼睛/鼻子比轮廓更细，缩小时按源区域检查深色像素，避免最近邻恰好把它们抽掉。
      let detail=false;
      const ox=Math.floor((56-w)/2),oy=42-h;
      const sx0=left+Math.floor((x-ox)*cropW/w),sx1=left+Math.ceil((x-ox+1)*cropW/w);
      const sy0=top+Math.floor((y-oy)*cropH/h),sy1=top+Math.ceil((y-oy+1)*cropH/h);
      for(let sy=Math.max(top,sy0);sy<Math.min(bottom+1,sy1)&&!detail;sy++)for(let sx=Math.max(left,sx0);sx<Math.min(right+1,sx1);sx++){
        const sample=((cell.row*cellH+sy)*source.width+cell.column*cellW+sx)*4;
        if(pixels[sample+3]>=128&&.299*pixels[sample]+.587*pixels[sample+1]+.114*pixels[sample+2]<100){detail=true;break;}
      }
      const value=boundary||detail||luminance<135?0:255;
      data.data[at]=data.data[at+1]=data.data[at+2]=value;data.data[at+3]=255;
    }
    // 原图统一裁切后，各姿势周围仍有留白；翻身轴必须取可见身体中心，不能取画布中心。
    let minX=56,minY=42,maxX=-1,maxY=-1;
    for(let y=0;y<42;y++)for(let x=0;x<56;x++)if(data.data[(y*56+x)*4+3]>=128){
      minX=Math.min(minX,x);minY=Math.min(minY,y);maxX=Math.max(maxX,x);maxY=Math.max(maxY,y);
    }
    layer.loongAnchor=maxX>=minX?{x:(minX+maxX+1)/2,y:(minY+maxY+1)/2}:{x:28,y:21};
    out.putImageData(data,0,0);frames.push(layer);
  }
  return frames;
}

/** 按当前tick选择完整动作片段；可临时预览某个动作，结束自动回日常循环，不加新计时器。 */
function loongBearPose(){
  const total=loongBearSchedule.reduce((sum,scene)=>sum+scene.ticks,0);
  let position=tick%total,scene=loongBearSchedule[0];
  if(loongBearForced){
    scene=loongBearSchedule.find(item=>item.name===loongBearForced)||scene;
    position=Math.max(0,tick-loongBearForcedAt);
    if(position>=scene.ticks){loongBearForced=null;return loongBearPose();}
  }else{
    for(const item of loongBearSchedule){if(position<item.ticks){scene=item;break;}position-=item.ticks;}
  }
  const rowOffset=loongBearRows.slice(0,scene.row).reduce((sum,n)=>sum+n,0);
  let frame=rowOffset+Math.floor(position/scene.step)%loongBearRows[scene.row];
  let angle=0,scale=1,dx=0;
  if(scene.name==='right')dx=-5+position/7*10;
  if(scene.name==='left')dx=5-position/7*10;
  if(scene.name==='belly'){
    // 翻过去→停下来躺着→翻回来；只旋转已有原帧，不重画北极熊。
    const turn=position<3?position/2:position>10?(13-position)/2:1;
    angle=Math.max(0,Math.min(1,turn))*Math.PI;
    scale=1-.28*Math.abs(Math.sin(angle*2));frame=0;
  }
  if(reducedMotion())return{frame:0,angle:0,scale:1,dx:0,label:'安静陪着你'};
  return{frame,angle,scale,dx,label:scene.label};
}

/** 在电量下方演出原图动作；所有像素限制在原留白内，鹅/计时/正文不变，无新网络或定时器。 */
function drawLoongBear(){
  if(!loongBearFrames.length||petInteractionClock>=0)return;
  const pose=loongBearPose();
  if(starLabelBounds!==null)starLabelBounds.push({x:337,y:36,w:57,h:42});
  ctx.save();ctx.imageSmoothingEnabled=false;
  ctx.beginPath();ctx.rect(337,36,57,42);ctx.clip();
  const spriteFrame=loongBearFrames[pose.frame],pivot=spriteFrame.loongAnchor||{x:28,y:21};
  ctx.translate(365+pose.dx-28+pivot.x,57-21+pivot.y);
  ctx.rotate(pose.angle);ctx.scale(pose.scale,pose.scale);
  ctx.drawImage(spriteFrame,-pivot.x,-pivot.y,56,42);ctx.restore();
  const status=document.getElementById('bear-status');if(status)status.textContent=pose.label;
}

/** 绘制折线；参数为坐标对数组，返回 void；只操作当前画布，无预期异常。 */
function line(points) {
  ctx.beginPath(); points.forEach(([x,y], i) => i ? ctx.lineTo(x,y) : ctx.moveTo(x,y)); ctx.stroke();
}

/** 绘制小院背景；无参数/返回值，不访问设备或网络，无预期异常。 */
function drawGarden() {
  ctx.font = '11px sans-serif'; ctx.fillText('大鹅的小院', 18, 78);
  // 后景：小木屋、窗户、屋顶和信箱，给鹅一个可以回去的家。
  ctx.fillStyle = '#fff'; ctx.fillRect(35,111,69,58); ctx.strokeRect(35,111,69,58);
  line([[29,112],[69,86],[110,112],[29,112]]);
  line([[42,106],[69,89],[96,106]]);
  ctx.strokeRect(81,87,9,12);
  ctx.strokeRect(45,122,18,17);line([[54,122],[54,139],[45,139],[45,130],[63,130]]);
  ctx.strokeRect(76,133,17,36);ctx.fillStyle='#000';ctx.fillRect(79,151,2,2);
  for(let y=147;y<166;y+=7){line([[37,y],[65,y]]);}
  line([[115,171],[115,145],[133,145],[133,157],[115,157]]);line([[129,145],[129,138],[135,138]]);
  // 后景右侧是一棵像素树，树下有小长椅。
  ctx.fillStyle='#fff';ctx.fillRect(329,118,10,47);ctx.strokeRect(329,118,10,47);
  line([[334,134],[322,124],[334,134],[346,121]]);
  const canopy=[[302,99],[311,99],[311,89],[322,89],[322,82],[343,82],[343,89],[354,89],[354,100],[362,100],[362,118],[354,118],[354,127],[311,127],[311,119],[302,119],[302,99]];
  ctx.beginPath();canopy.forEach(([x,y],i)=>i?ctx.lineTo(x,y):ctx.moveTo(x,y));ctx.closePath();ctx.fill();ctx.stroke();
  line([[313,107],[318,102],[325,102]]);line([[341,95],[347,101]]);line([[343,117],[350,112]]);
  ctx.strokeRect(269,151,43,5);ctx.strokeRect(269,159,43,5);
  line([[273,164],[271,174]]);line([[308,164],[310,174]]);
  // 留白构成的步道：断续石板比整块深色地面更适合这块单色屏。
  for(const [x,y,w] of [[72,181,20],[107,188,18],[142,195,22],[184,197,19],[220,190,21],[252,183,17]]) {
    line([[x,y],[x+w,y-1],[x+w+3,y+4],[x+2,y+5],[x,y]]);
  }
  // 池塘、睡莲、芦苇位于右侧前景。
  ctx.beginPath();ctx.ellipse(327,193,40,13,0,0,Math.PI*2);ctx.stroke();
  line([[302,193],[317,193]]);line([[331,200],[348,200]]);
  ctx.beginPath();ctx.ellipse(340,189,7,3,0,0,Math.PI*2);ctx.stroke();
  line([[359,190],[362,168],[366,176]]);line([[363,189],[371,174]]);
  // 前景花草和蘑菇，保留鹅在中间来回走动的通道。
  for(const [x,y] of [[21,187],[46,201],[263,204],[378,202]]) {
    line([[x-4,y],[x,y+4],[x,y-6],[x,y+4],[x+5,y-1]]);
  }
  for(const [x,y] of [[24,173],[150,160],[286,136]]) {
    ctx.strokeRect(x-2,y-2,4,4);line([[x,y+3],[x,y+13]]);
    ctx.fillRect(x-1,y-6,2,2);ctx.fillRect(x-1,y+4,2,2);ctx.fillRect(x-6,y-1,2,2);ctx.fillRect(x+4,y-1,2,2);
  }
  ctx.strokeRect(60,199,3,7);line([[54,199],[56,194],[64,194],[68,199],[54,199]]);
  // 很少量地面碎点提供层次，避免画面变成密集纹理。
  for(const [x,y] of [[97,207],[167,181],[212,211],[242,167],[278,210],[19,205]]) ctx.fillRect(x,y,2,1);
}


// 保留旧goose-ui.js与export.html的素材导出行为；本文件只用于新版设备屏幕设计。
let focusPhase='idle', previousPhase='focus', remaining=1500, deadline=0;
let speechUntil=0, previewHour=null;
let focusPetTick=0;
let codexTasks=[];
let codexFeed={status:'connecting',total:0,lastSuccess:0};
let previewEmpty=false;
let codexIdleSince=null;
const codexIdleGraceMs=300000;

/** 画单色中文文字；text为内容，x/y为基线坐标，size为字号，bold为是否加粗，无返回值/外部副作用。 */
function text(text,x,y,size=11,bold=false){ctx.fillStyle='#000';ctx.font=(bold?'bold ':'')+size+'px sans-serif';clearUnderLabel(text,x,y);ctx.fillText(text,x,y);}

/** 返回北京时间小时；date为Date，返回0–23，无外部副作用。 */
function chinaHour(date){return Number(new Intl.DateTimeFormat('en-GB',{timeZone:'Asia/Shanghai',hour:'2-digit',hourCycle:'h23'}).format(date));}

/** 取得预览时间；无参数，返回Date。模拟小时只用于设计查看，不修改系统或设备时钟。 */
function displayNow(){const date=new Date();if(previewHour===null)return date;const simulated=new Date(date.getTime()+(previewHour-chinaHour(date))*3600000);simulated.setUTCMinutes(0,0,0);return simulated;}

/** 判断夜间护肤是否显示；date为Date，返回是否北京时间23点后，跨到0点即隐藏。 */
function showSkincare(date){return chinaHour(date)>=23;}

/** 绘制原鹅动作；x/y为位置，width/height为精灵格尺寸，showGoose控制显示，无返回值。 */
function drawGoose(x,y,width,height,showGoose){
  const right=tick%96<48;
  const row=mode==='wing'?3:mode==='bow'?5:right?1:2;
  const count=mode==='wing'?4:8;
  if(monochrome&&showGoose)ctx.drawImage(monochrome,(tick%count)*192,row*208,192,208,x,y,width,height);
}

/** 按450ms节拍取得双宠演出；frame为非负整数，返回原帧与屏幕坐标，纯计算不分配图像。 */
function focusPetsPose(frame=focusPetTick){
  const f=frame%136,walk=f<48?f/47:1;
  const pose={stage:'wander',goose:{x:24+walk*260,y:215,frame:Math.floor(frame/2)%8},bear:{x:282-walk*210,y:210,frame:14+Math.floor(frame/2)%8},impact:0,label:'各自溜达'};
  if(f>=48&&f<64){
    pose.stage='argue';pose.goose={x:126,y:215,frame:16+Math.floor((f-48)/2)%4};
    pose.bear={x:183,y:211,frame:22+Math.floor((f-48)/4)%4};pose.label=f%4<2?'嘎？':'哼！';
  }else if(f>=64&&f<80){
    pose.stage='tussle';const bump=f%4<2?4:-2;
    pose.goose={x:140+bump,y:215-(f%4<2?3:0),frame:16+Math.floor((f-64)/2)%4};
    pose.bear={x:165-bump,y:210-(f%4>=2?3:0),frame:26+Math.floor((f-64)/3)%5};pose.label='你推我一下，我蹦你一下';
  }else if(f>=80&&f<112){
    // 32拍约14秒沿四边绕场，8个离散旋转角复用原idle像素；四角有短促碰撞回弹。
    pose.stage='lap';const lap=f-80,edge=Math.floor(lap/8),step=lap%8,p=step/7;
    // 熊疯跑时鹅也独立往返，朝向跟随位移，不能停在默认位置原地踏步。
    const gooseLeft=lap<16,gooseProgress=(lap%16)/15;
    pose.goose={x:Math.round(gooseLeft?284-256*gooseProgress:28+256*gooseProgress),y:215,frame:(gooseLeft?8:0)+Math.floor(lap/2)%8};
    const corners=[[28,272],[28,28],[372,28],[372,272],[28,272]];
    const from=corners[edge],to=corners[edge+1];
    pose.bear={cx:Math.round(from[0]+(to[0]-from[0])*p),cy:Math.round(from[1]+(to[1]-from[1])*p),angle:Math.floor(lap/1)%8*Math.PI/4,frame:0};
    pose.impact=step<2?2-step:step===7?2:0;pose.edge=edge;pose.label='芜湖！';
    if(pose.impact){pose.bear.cx+=pose.bear.cx<200?-3:3;pose.bear.cy+=pose.bear.cy<150?-3:3;}
  }else if(f>=112){
    pose.stage='settle';const p=(f-112)/23;
    pose.goose={x:284-260*p,y:215,frame:8+Math.floor(frame/2)%8};
    pose.bear={x:8+274*p,y:210,frame:6+Math.floor(frame/2)%8};pose.label='跑累了，装作无事发生';
  }
  return pose;
}

/** 为熊选择不挡倒计时的小气泡；bear为旋转中心，返回屏幕内位置，纯坐标计算无副作用。 */
function focusBearBubble(bear){
  const w=44,h=23,cx=bear.cx,cy=bear.cy;
  const candidates=[{x:cx+31,y:cy-12},{x:cx-31-w,y:cy-12},{x:cx-w/2,y:cy-31-h},{x:cx-w/2,y:cy+31}];
  const overlaps=(a,b)=>a.x<b.x+b.w&&a.x+a.w>b.x&&a.y<b.y+b.h&&a.y+a.h>b.y;
  const clock={x:70,y:48,w:260,h:103},body={x:cx-27,y:cy-27,w:54,h:54};
  for(const candidate of candidates){
    const box={x:Math.round(Math.max(3,Math.min(397-w,candidate.x))),y:Math.round(Math.max(3,Math.min(297-h,candidate.y))),w,h};
    if(!overlaps(box,clock)&&!overlaps(box,body))return box;
  }
  // 四边路径都有可用空位；保底仍限制在屏幕内，避免以后调整路径时越界。
  return{x:Math.round(Math.max(3,Math.min(353,cx-22))),y:Math.round(cy<150?3:274),w,h};
}

/** 跟随熊绘制正向小气泡；bear为中心坐标，不跟随身体旋转，不播放声音或请求网络。 */
function drawFocusBearBubble(bear){
  const box=focusBearBubble(bear),middleX=box.x+box.w/2,middleY=box.y+box.h/2;
  ctx.save();ctx.fillStyle='#fff';ctx.strokeStyle='#000';ctx.lineWidth=1;
  ctx.beginPath();ctx.roundRect(box.x,box.y,box.w,box.h,5);ctx.fill();ctx.stroke();
  const horizontal=Math.abs(bear.cx-middleX)>Math.abs(bear.cy-middleY);
  if(horizontal){
    const edge=middleX<bear.cx?box.x+box.w:box.x,base=Math.max(box.y+6,Math.min(box.y+box.h-6,bear.cy));
    ctx.beginPath();ctx.moveTo(edge,base-3);ctx.lineTo(edge+(middleX<bear.cx?6:-6),base);ctx.lineTo(edge,base+3);ctx.fill();ctx.stroke();
  }else{
    const edge=middleY<bear.cy?box.y+box.h:box.y,base=Math.max(box.x+6,Math.min(box.x+box.w-6,bear.cx));
    ctx.beginPath();ctx.moveTo(base-3,edge);ctx.lineTo(base,edge+(middleY<bear.cy?6:-6));ctx.lineTo(base+3,edge);ctx.fill();ctx.stroke();
  }
  ctx.fillStyle='#000';ctx.font='12px sans-serif';ctx.textAlign='center';ctx.fillText('芜湖',middleX,box.y+16);ctx.restore();
}

/** 全屏专注只画倒计时和两只原像素宠物；showGoose兼容啄屏截图，无消息或任务仪表。 */
function drawFocusScreen(showGoose){
  const clock=String(Math.floor(remaining/60)).padStart(2,'0')+':'+String(remaining%60).padStart(2,'0');
  ctx.fillStyle='#000';ctx.font='bold 78px monospace';
  ctx.fillText(clock,Math.round((400-ctx.measureText(clock).width)/2),132);
  const pose=focusPetsPose(reducedMotion()?0:focusPetTick);
  ctx.save();ctx.imageSmoothingEnabled=false;ctx.beginPath();ctx.rect(0,0,400,300);ctx.clip();
  if(compactMonochrome&&showGoose){const g=pose.goose;ctx.drawImage(compactMonochrome,g.frame*40,0,40,43,Math.round(g.x),Math.round(g.y),60,65);}
  if(loongBearFrames.length){
    const b=pose.bear,layer=loongBearFrames[b.frame];
    if(pose.stage==='lap'){
      const pivot=layer.loongAnchor||{x:28,y:21};ctx.save();ctx.translate(b.cx,b.cy);ctx.rotate(b.angle);ctx.scale(1.5,1.5);ctx.drawImage(layer,-pivot.x,-pivot.y,56,42);ctx.restore();
      if(pose.impact){
        // 撞击线贴近所撞边角，只有局部3根短线；计时数字和屏幕背景不抖动。
        ctx.strokeStyle='#000';ctx.lineWidth=2;
        const dx=b.cx<200?1:-1,dy=b.cy<150?1:-1;
        line([[b.cx-dx*15,b.cy],[b.cx-dx*21,b.cy]]);
        line([[b.cx,b.cy-dy*15],[b.cx,b.cy-dy*21]]);
        line([[b.cx-dx*12,b.cy-dy*12],[b.cx-dx*18,b.cy-dy*18]]);
      }
    }else ctx.drawImage(layer,Math.round(b.x),Math.round(b.y),84,63);
  }
  if(pose.stage==='lap')drawFocusBearBubble(pose.bear);
  if(pose.stage==='argue')text(pose.label,focusPetTick%4<2?140:218,198,12,true);
  if(pose.stage==='tussle'){
    ctx.strokeStyle='#000';ctx.lineWidth=1;line([[182,224],[179,217]]);line([[197,225],[202,219]]);line([[183,252],[179,258]]);
  }
  ctx.restore();const label=document.getElementById('focus-pet-status');if(label)label.textContent=pose.label+' · 仅网页预览';
}

// 本轮仅改开发板网页布局：待办取手机网页的本地草稿，缺省用明确标注的示例。
let todoSource='saved',todoPage=0,todoAuto=false;
const todoExamples=['买洗面奶','下楼拿快递','晚上跑步','给阳台的花浇水','把这周要做的小事整理一下','给耳机充电','读二十页书','整理一下书桌'];

/** 读取未完成待办；无参数，返回纯文本列表，不访问手机/设备/网络；存储失败降级为示例。 */
function readBoardTodos(){
  if(todoSource==='empty')return [];
  if(todoSource==='demo')return todoExamples;
  try{
    const raw=typeof localStorage==='undefined'?null:localStorage.getItem('goose-arrange-todos-v1');
    if(raw===null)return [];
    const rows=JSON.parse(raw);
    return Array.isArray(rows)?rows.filter(item=>item&&item.done===false&&typeof item.text==='string').slice(0,50).map(item=>item.text.slice(0,80)):[];
  }catch{return [];}
}

/** 按像素宽度把待办换为最多两行；value为纯文本、width为像素，返回字符串数组，不缩小字号。 */
function wrapBoardTodo(value,width){
  const chars=Array.from(value),lines=[];let current='';
  for(let i=0;i<chars.length;i++){
    if(current&&ctx.measureText(current+chars[i]).width>width){
      lines.push(current);current='';
      if(lines.length===1){const rest=chars.slice(i).join('');lines.push(fitTaskText(rest,width));return lines;}
    }
    current+=chars[i];
  }
  if(current)lines.push(current);return lines.length?lines:[' '];
}

/** 左侧待办单列分页；白天8项、夜间6项，长句省略，右侧留给Dot；无外部副作用。 */
function boardTodoPages(rows,night){
  ctx.font='12px sans-serif';
  const capacity=night?6:8,pages=[];
  for(let offset=0;offset<rows.length;offset+=capacity)
    pages.push(rows.slice(offset,offset+capacity).map(value=>[fitTaskText(value,158)]));
  return pages;
}

// Loong示例只用于排版预览，时间从这条样例的发送时刻计算，不冒充真实云端消息。
let dotPreview=true,loongPreviewSentAt=Date.now();
/** 将发送时刻转换成北京时间短标签；sentAt/now均为Unix毫秒，无效值返回空字符串，不访问网络。 */
function formatLoongMessageTime(sentAt,now=Date.now()){
  if(!Number.isFinite(sentAt)||sentAt<=0||!Number.isFinite(now))return '';
  const minutes=Math.floor(Math.max(0,now-sentAt)/60000);
  if(minutes<1)return '刚刚';
  if(minutes<5)return minutes+' 分钟前';
  const options={timeZone:'Asia/Shanghai',year:'numeric',month:'numeric',day:'numeric',hour:'2-digit',minute:'2-digit',hourCycle:'h23'};
  const formatter=new Intl.DateTimeFormat('en-GB',options);
  const sent=Object.fromEntries(formatter.formatToParts(new Date(sentAt)).map(part=>[part.type,part.value]));
  const current=Object.fromEntries(formatter.formatToParts(new Date(now)).map(part=>[part.type,part.value]));
  const clock=sent.hour+':'+sent.minute;
  if(sent.year!==current.year)return sent.year+'/'+sent.month+'/'+sent.day+' '+clock;
  if(sent.month!==current.month||sent.day!==current.day)return sent.month+'月'+sent.day+'日 '+clock;
  return clock;
}

/** 绘制右侧Loong短提示及发送时间；目前仍为网页样例，不读取云端、不改变设备。 */
function drawDotNote(night){
  text('Loong',216,48,11,true);
  drawLoongBear();
  if(!dotPreview){text('等 Loong 来说点什么。',216,78,12);return;}
  text('歇一小会儿？',216,74,14,true);
  const lines=['刚刚忙了好一阵，','起来喝口水，伸个懒腰。','事情一件件做，','我在这儿陪着你。'];
  lines.forEach((value,i)=>text(value,216,(night?90:94)+i*(night?12:14),12));
  const sentLabel=formatLoongMessageTime(loongPreviewSentAt);
  ctx.save();ctx.textAlign='right';text(sentLabel,388,night?139:161,9);ctx.restore();
}

// 仅网页：顶栏鹅/小火箭往返循环；100ms一拍，所有像素限制在y<34，不占ToDo或Codex。
let adventureEnabled=true,adventureTick=0,labelBackdrop=false;
let starLabelBounds=null;
const starTwinkleSeed=Math.floor(Math.random()*0xffffffff);
const adventureNames=['鹅在顶端溜达','空火箭从左边来接鹅','鹅上火箭','载着鹅向右飞走','从左边载着鹅回来','靠岸，鹅下来','空火箭向右飞走','鹅继续散步，等下一趟'];
const headerRocketPreview=true;
const adventureDurations=[80,32,24,36,40,24,32,60];
const adventureStarts=adventureDurations.map((_,i)=>adventureDurations.slice(0,i).reduce((sum,n)=>sum+n,0));
const adventurePeriod=adventureDurations.reduce((sum,n)=>sum+n,0);

// 仅预览：每三轮火箭故事偶遇一次；沿用原100ms节拍，不新增定时器或素材。
let petInteractionClock=-1,petInteractionCycles=0;
const petInteractionDuration=80;

/** 开始一次打招呼；无参数，返回能否播放；专注/减少动画/缺素材时不启动，无硬件副作用。 */
function startPetInteraction(){
  if(focusPhase!=='idle'||peckPreview||reducedMotion()||!loongBearFrames.length||!compactMonochrome)return false;
  petInteractionClock=0;loongBearForced=null;
  console.info('PET_INTERACTION_START hardware=unchanged');return true;
}

/** 取得离散像素位置和原素材动作；frame为0..79，返回熊/鹅坐标和帧，不分配图片或更改消息。 */
function petInteractionPose(frame=petInteractionClock){
  const f=Math.max(0,Math.min(79,frame));
  let x=159,y=-13,bear=22,gooseX=124,gooseFrame=0,label='碰个爪，嘎！';
  if(f<24){
    const p=f/23;x=Math.round(337+(159-337)*p);y=Math.round(36-49*p-(f%8<4?5:0));
    bear=14+Math.floor(f/3)%8;gooseX=Math.round(106+18*p);label='熊蹦过来，鹅发现了它';
  }else if(f<44){bear=22+Math.floor((f-24)/5)%4;gooseFrame=16+Math.floor((f-24)/5)%4;label='鹅拍翅，熊抬爪：嗨！';}
  else if(f<56){bear=26+Math.floor((f-44)/3)%5;gooseX=124+(f<50?4:0);gooseFrame=20+Math.floor((f-44)/3)%8;label='碰一下，开心蹦蹦';}
  else{
    const p=(f-56)/23;x=Math.round(159+178*p);y=Math.round(-13+49*p-(f<79&&f%8<4?5:0));
    bear=6+Math.floor((f-56)/3)%8;gooseX=Math.round(124-18*p);gooseFrame=8+Math.floor((f-56)/3)%8;label='各自回去，假装无事发生';
  }
  return{bear:{x,y,frame:bear},goose:{x:gooseX,y:-8,w:40,h:43,frame:gooseFrame},spark:f>=44&&f<52,label};
}

/** 在原画面最前面画两只原像素宠物；showGoose供啄屏冻结底图使用，无全屏转场/新画布。 */
function drawPetInteraction(showGoose){
  const p=petInteractionPose();ctx.save();ctx.imageSmoothingEnabled=false;
  ctx.beginPath();ctx.rect(94,0,300,79);ctx.clip();
  ctx.drawImage(loongBearFrames[p.bear.frame],p.bear.x,p.bear.y,56,42);
  if(showGoose)ctx.drawImage(compactMonochrome,p.goose.frame*40,0,40,43,p.goose.x,p.goose.y,40,43);
  if(p.spark&&showGoose){ctx.strokeStyle='#000';ctx.lineWidth=1;line([[165,6],[165,2]]);line([[168,9],[172,7]]);line([[164,15],[168,18]]);}
  ctx.restore();
  const status=document.getElementById('pet-interaction-status');if(status)status.textContent=p.label;
  const story=document.getElementById('story-status');if(story)story.textContent=p.label;
}

/** 取得顶栏循环阶段/进度；无参数，返回scene与0..1的p，不读取真实任务或设备。 */
function adventureState(){
  const frame=adventureTick%adventurePeriod;
  const scene=adventureStarts.findIndex((start,i)=>frame>=start&&frame<start+adventureDurations[i]);
  return{scene,p:(frame-adventureStarts[scene])/(adventureDurations[scene]-1)};
}

/** 为既有文字保留衬底接口；新短剧不用背景蒙版。value文本、x/y基线；无返回值或预期异常。 */
function clearUnderLabel(value,x,y){
  if(!labelBackdrop&&starLabelBounds===null)return;
  const m=ctx.measureText(value),size=Number(/(\d+)px/.exec(ctx.font)?.[1]||12);
  const left=ctx.textAlign==='right'?x-m.width:ctx.textAlign==='center'?x-m.width/2:x;
  // 字体留白登记用于星星避让：不需要给文字铺一块块白色卡片。
  if(starLabelBounds!==null)starLabelBounds.push({x:left-12,y:y-size-4,w:m.width+18,h:size+10});
  if(labelBackdrop){ctx.save();ctx.fillStyle='#fff';ctx.fillRect(left-3,y-size-1,m.width+6,size+5);ctx.restore();}
}

/** 星星轻量散列；value为整数，返回非负32位值，供每颗星独立错开周期；不在绘制时调用随机数。 */
function starHash(value){
  let x=(value^starTwinkleSeed)>>>0;
  x=Math.imul(x^(x>>>16),0x45d9f3b);x=Math.imul(x^(x>>>16),0x45d9f3b);
  return(x^(x>>>16))>>>0;
}

/** 返回单颗星当前半径；index为编号、base为原半径、frame为450ms节拍。0代表短暂熄灭，减少动画时保持原尺寸。 */
function starTwinkleRadius(index,base,frame=tick){
  if(reducedMotion())return base;
  // 每颗星约18～36秒一个周期，每轮亮起时间再错开；只在约2.7秒的小窗口内变化。
  const period=40+starHash(index+97)%40,shift=starHash(index+211)%period;
  const shifted=frame+shift,cycle=Math.floor(shifted/period),phase=shifted%period;
  const start=starHash(index*131+cycle*977+311)%(period-6),step=phase-start;
  if(step<0||step>5)return base;
  return[1,Math.min(3,base+1),Math.min(3,base+1),1,0,1][step];
}

/** 绘制五角星图标；x/y为中心、radius为外半径、outline控制空心；使用整数顶点，不依赖字体或彩色emoji。 */
function drawSkyStar(x,y,radius,outline){
  ctx.beginPath();
  for(let point=0;point<10;point++){
    const angle=-Math.PI/2+point*Math.PI/5,r=point%2?radius*.44:radius;
    const px=Math.round(x+Math.cos(angle)*r),py=Math.round(y+Math.sin(angle)*r);
    if(point===0)ctx.moveTo(px,py);else ctx.lineTo(px,py);
  }
  ctx.closePath();
  if(outline){ctx.fillStyle='#fff';ctx.fill();ctx.stroke();ctx.fillStyle='#000';}else ctx.fill();
}

/** 画缓慢随机明灭的稀疏星空；night决定底部分隔线位置，只在文字/徽标的留白外绘制，不改变信息与动画。 */
function drawStarfield(night){
  const bounds=starLabelBounds||[];
  // 电池、分隔线与徽标也是信息；连同文字一起留出缓冲，避免星星看起来像标点或报错点。
  const protectedAreas=[...bounds,{x:345,y:10,w:38,h:20},{x:8,y:31,w:384,h:7},
    {x:8,y:(night?146:174)+2,w:384,h:7}];
  ctx.save();ctx.fillStyle='#000';ctx.strokeStyle='#000';ctx.lineWidth=1;
  for(let i=0;i<132;i++){
    // 大部分是远处的一粒星点，少量近处五角星；大小有层次，而非满屏同尺寸图标。
    const x=5+(i*83)%390,y=5+(i*47)%290,kind=i%12;
    const base=kind===0?2:1,padding=kind===0?4:kind<4?3:2;
    if(protectedAreas.some(a=>x+padding>=a.x&&x-padding<=a.x+a.w&&y+padding>=a.y&&y-padding<=a.y+a.h))continue;
    const r=starTwinkleRadius(i,base);if(!r)continue;
    if(kind===0)drawSkyStar(x,y,r+1,i%24===0);
    else if(kind<4)drawSkyStar(x,y,Math.min(3,r+1),false);
    else{
      // 远星仅1px，变亮时长到2px；保留真正黑白像素，不引入灰色脏底。
      const size=r>1?2:1;ctx.fillRect(x,y,size,size);
    }
  }
  ctx.restore();
}

/** 平滑停靠/起飞的进度；p为0..1，返回三次缓出值，无异常。 */
function storyEase(p){return 1-Math.pow(1-p,3);}

/** 顶栏鹅和火箭坐标；返回船中心/鹅框/登船状态，供绘制与啄屏起点复用，不移动下方内容。 */
function theatreLayout(){
  const {scene,p}=adventureState();
  let shipX=169,visible=scene>0&&scene<7,carrying=false,gooseX=106,right=true;
  if(scene===0||scene===7){gooseX=106+44*(p<.5?p*2:(1-p)*2);right=p<.5;}
  if(scene===1)shipX=-65+234*storyEase(p);
  if(scene===2){gooseX=106+32*storyEase(Math.min(1,p/.7));carrying=p>=.7;}
  if(scene===3){shipX=169+301*p*p;carrying=true;}
  if(scene===4){shipX=-65+234*storyEase(p);carrying=true;}
  if(scene===5){carrying=p<.3;gooseX=138-32*storyEase(Math.max(0,(p-.3)/.7));right=false;}
  if(scene===6)shipX=169+301*p*p;
  const goose=carrying?{x:shipX-13,y:-9,w:40,h:43}:{x:gooseX,y:-8,w:40,h:43};
  return{scene,p,shipX:Math.round(shipX),shipY:23,visible,carrying,goose,right};
}

/** 返回当前鹅的全像素框；登船时为舷窗内的位置，供原啄屏前景定位，不修改数据。 */
function adventureGooseOrigin(){return petInteractionClock>=0?petInteractionPose().goose:theatreLayout().goose;}

/** 画原像素鹅；g是精灵框、show控制可见，row可指定帧行；只画前景，暂停时保持动作帧。 */
function drawTheatreGoose(g,show,row=1){
  if(!monochrome||!show)return;
  const selected=mode==='wing'?3:mode==='bow'?5:row,count=mode==='wing'?4:8;
  // 短剧动作与100ms故事节拍一致，闲时仍使用原450ms的溜达节拍。
  const frame=Math.floor(adventureTick/2);
  if(g.w===40&&g.h===43&&compactMonochrome){
    const index=(selected===1?0:selected===2?8:selected===3?16:20)+frame%count;
    ctx.drawImage(compactMonochrome,index*40,0,40,43,Math.round(g.x),Math.round(g.y),40,43);
  }else ctx.drawImage(monochrome,(frame%count)*192,selected*208,192,208,Math.round(g.x),Math.round(g.y),g.w,g.h);
}

/** 填充带轮廓的像素多边形；points为坐标对，fill为填充色；只改变局部画布。 */
function storyPolygon(points,fill='#fff'){
  ctx.fillStyle=fill;ctx.beginPath();points.forEach(([x,y],i)=>i?ctx.lineTo(x,y):ctx.moveTo(x,y));ctx.closePath();ctx.fill();ctx.stroke();
}

/** 绘制右朝向顶栏火箭；t为循环布局，showGoose控制舷窗乘客；纯像素轮廓，不依赖旧大飞船素材。 */
function drawTheatreShip(t,showGoose){
  const x=t.shipX;ctx.save();ctx.translate(x,0);ctx.strokeStyle='#000';ctx.fillStyle='#000';ctx.lineWidth=1;
  // 船尾/机翼/船头均朝同一方向，来回都从左向右，不出现倒车。
  storyPolygon([[-29,19],[-36,17],[-36,30],[-29,28]],'#000');
  const flame=5+(adventureTick%3)*3;
  storyPolygon([[-37,20],[-40-flame,23],[-37,27]]);
  storyPolygon([[-22,18],[-26,11],[-15,11],[-7,18]],'#000');
  storyPolygon([[-28,17],[21,17],[33,23],[35,26],[22,31],[-28,31]]);
  storyPolygon([[-12,29],[-18,33],[-5,33],[3,29]],'#000');
  // 舷窗只露鹅的头和脖子，使用专用40×43清晰小帧，不再二次缩小细轮廓。
  ctx.fillStyle='#fff';ctx.beginPath();ctx.roundRect(-4,3,26,23,5);ctx.fill();ctx.stroke();
  ctx.restore();
  if(t.carrying&&showGoose){
    ctx.save();ctx.beginPath();ctx.rect(x-3,4,24,20);ctx.clip();drawTheatreGoose(t.goose,true,1);ctx.restore();
  }
  ctx.save();ctx.strokeStyle='#000';ctx.lineWidth=1;
  line([[x-4,26],[x+22,26]]);line([[x+25,21],[x+29,23],[x+26,26]]);
  if((t.scene===2&&t.p<.7)||(t.scene===5&&t.p>.3))line([[x-23,25],[x-29,33]]);
  ctx.restore();
}

/** 顶栏前景循环；showGoose为鹅可见性，false只画火箭用于冻结底图；严格裁切到顶栏，不挡ToDo/Codex。 */
function drawAdventureGoose(showGoose){
  if(petInteractionClock>=0){drawPetInteraction(showGoose);return;}
  const t=theatreLayout();
  ctx.save();ctx.imageSmoothingEnabled=false;ctx.beginPath();ctx.rect(0,0,400,34);ctx.clip();
  if(t.visible)drawTheatreShip(t,showGoose);
  if(!t.carrying)drawTheatreGoose(t.goose,showGoose,t.right?1:2);
  ctx.restore();
  const status=document.getElementById('story-status');if(status)status.textContent=adventureNames[t.scene];
}

/** 返回顶栏空隙中小鹅的{x,y,w,h}；不占两列文字区域，啄屏沿用同一起点；无异常。 */
function smallGooseOrigin(){
  if(adventureEnabled)return adventureGooseOrigin();
  const phase=tick%96,progress=phase<48?phase/47:(95-phase)/47;
  return{x:106+Math.round(progress*48),y:-8,w:40,h:43};
}

/** 上半区左侧ToDo、右侧Dot；Codex和顶栏位置不变，仅更新预览。 */
function drawIdleGarden(showGoose,night){
  const rows=readBoardTodos(),pages=boardTodoPages(rows,night);
  todoPage=pages.length?todoPage%pages.length:0;
  text('ToDo',12,48,11,true);text(rows.length+' 项',65,48,9);
  if(pages.length>1)text((todoPage+1)+'/'+pages.length,158,48,9);
  if(!adventureEnabled){const goose=smallGooseOrigin();drawGoose(goose.x,goose.y,goose.w,goose.h,showGoose);}
  if(!rows.length)text('暂时没有待办',28,80,12);
  else pages[todoPage].forEach((lines,index)=>{
    const baseline=64+index*14;
    ctx.strokeStyle='#000';ctx.lineWidth=1;ctx.beginPath();ctx.arc(17,baseline-4,2,0,Math.PI*2);ctx.stroke();
    text(lines[0],28,baseline,12);
  });
  drawDotNote(night);
}

/** 是否减少动画；无参数，返回系统偏好，离线绘图没有window时返回false，无外部请求。 */
function reducedMotion(){return typeof window!=='undefined'&&typeof window.matchMedia==='function'&&window.matchMedia('(prefers-reduced-motion: reduce)').matches;}

/** 完成徽标是否反白；now为毫秒时间，task为独立真实任务（null不显示待查看），返回布尔值。缓慢闪三轮后保持黑底，暂停/减少动画时直接稳定显示。 */
function codexBadgeFilled(now=Date.now(),task=null){
  const review=Boolean(task&&(task.review||task.waiting));
  const elapsed=Math.max(0,now-(task?task.attentionAt:0));
  return review&&(paused||reducedMotion()||elapsed>=5400||Math.floor(elapsed/900)%2===0);
}

/** 绘制轻量状态：top为任务行顶边，task为可选独立任务，无返回值；运行无框，完成用短圆角胶囊，不闪整屏。 */
function drawCodexBadge(top,task=null,rowHeight=26){
  const review=Boolean(task&&(task.review||task.waiting));
  // 统一状态列的图标中心、文字起点和垂直中心，两种状态不再左右跳动。
  const centerY=top+rowHeight/2, iconX=318, labelX=329, baseline=centerY+4;
  if(starLabelBounds!==null)starLabelBounds.push({x:300,y:centerY-14,w:99,h:28});
  ctx.save();
  if(labelBackdrop){ctx.fillStyle='#fff';ctx.fillRect(302,centerY-12,96,24);}
  if(task&&(task.followup||task.overdue)){
    ctx.strokeStyle='#000';ctx.lineWidth=1;ctx.beginPath();ctx.roundRect(304,centerY-10,task.overdue?92:66,20,10);ctx.stroke();
    ctx.beginPath();ctx.arc(iconX,centerY,5,0,Math.PI*2);ctx.stroke();line([[iconX,centerY-3],[iconX,centerY],[iconX+3,centerY+1]]);
    ctx.fillStyle='#000';ctx.font='10px sans-serif';ctx.fillText(task.overdue?'已过30分钟':'待跟进',labelX,baseline);
  }else if(review){
    const x=304,y=centerY-10,width=task&&task.waiting?80:66,height=20,filled=codexBadgeFilled(Date.now(),task);
    // 完成标识只包住勾号和三个字，两端全圆，避免长条矩形和生硬直角。
    ctx.beginPath();ctx.roundRect(x,y,width,height,height/2);
    ctx.fillStyle=filled?'#000':'#fff';ctx.fill();ctx.strokeStyle='#000';ctx.lineWidth=1;ctx.stroke();
    ctx.fillStyle=filled?'#fff':'#000';ctx.strokeStyle=ctx.fillStyle;ctx.lineWidth=1.6;
    if(task&&task.waiting){ctx.font='bold 12px sans-serif';ctx.fillText('?',iconX-3,baseline);}
    else line([[x+9,y+10],[x+12,y+13],[x+18,y+7]]);
    ctx.font='bold 10px sans-serif';ctx.fillText(task&&task.waiting?'等你回答':'待查看',labelX,baseline);
  }else{
    // 运行中没有任何底框；开口圆环旋转，状态文字始终可读。
    const phase=reducedMotion()?0:(tick+(task?task.phase:0))%8;
    const angle=phase*Math.PI/4;
    ctx.strokeStyle='#000';ctx.lineWidth=1.8;ctx.lineCap='round';
    ctx.beginPath();ctx.arc(iconX,centerY,5,angle,angle+Math.PI*1.45);ctx.stroke();
    ctx.fillStyle='#000';ctx.font='10px sans-serif';ctx.fillText('正在运行',labelX,baseline);
  }
  ctx.restore();
}

/** 接收只读API的真实任务快照；payload为JSON，receivedAt为本机毫秒时间，非法/陈旧数据抛Error。 */
function applyCodexSnapshot(payload,receivedAt=Date.now()){
  if(payload.schema!==1||!['online','offline'].includes(payload.status)||!Array.isArray(payload.tasks)||
    !Number.isFinite(payload.generated_at)||Math.abs(receivedAt-payload.generated_at*1000)>10000){
    throw new Error('Codex status unavailable or stale');
  }
  const previous=new Map(codexTasks.map(task=>[task.id,task]));
  const tasks=payload.tasks.slice(0,4).map((item,index)=>{
    if(!item||typeof item.id!=='string'||typeof item.title!=='string'||typeof item.project!=='string'||
      !['running','review','waiting','followup','overdue'].includes(item.state)||!Number.isFinite(item.changed_at))throw new Error('Invalid Codex task');
    const old=previous.get(item.id),review=item.state==='review',waiting=item.state==='waiting';
    return {id:item.id,title:item.title,project:item.project,review,waiting,followup:item.state==='followup',overdue:item.state==='overdue',
      attentionAt:review||waiting?(old&&(old.review||old.waiting)&&old.changedAt===item.changed_at?old.attentionAt:item.changed_at*1000):0,changedAt:item.changed_at,phase:index*2};
  });
  if(payload.status==='online'&&Number.isInteger(payload.peck_sequence)){
    if(codexPeckSequence!==null){const delta=(payload.peck_sequence-codexPeckSequence)>>>0;if(delta<0x80000000)codexPeckPending+=delta;}
    codexPeckSequence=payload.peck_sequence;
  }
  const empty=payload.status==='online'&&payload.total===0&&tasks.length===0;
  if(!empty)codexIdleSince=null;else if(codexIdleSince===null||receivedAt-codexFeed.lastSuccess>8000)codexIdleSince=receivedAt;
  codexTasks=payload.status==='online'?tasks:[];
  codexFeed={status:payload.status,total:payload.status==='online'?payload.total:0,lastSuccess:receivedAt};
  drawFrame();
}

/** 循环读取本机状态；无参数/返回值，每次完成后等2秒，超时或断线清空旧任务，不调用模型API。 */
async function pollCodex(){
  const controller=new AbortController();
  const timeout=setTimeout(()=>controller.abort(),3500);
  try{
    const response=await fetch('/api/codex/status',{cache:'no-store',signal:controller.signal});
    if(!response.ok)throw new Error('Codex feed unavailable');
    applyCodexSnapshot(await response.json());
  }catch(error){
    if(codexFeed.status!=='offline')console.warn('CODEX_FEED_OFFLINE');
    codexIdleSince=null;codexTasks=[];codexFeed={...codexFeed,status:'offline',total:0};drawFrame();
  }finally{
    clearTimeout(timeout);setTimeout(pollCodex,2000);
  }
}

/** 按当前字体截断过长名称；value为字符串，maxWidth为像素宽，返回带省略号字符串，无异常。 */
function fitTaskText(value,maxWidth){
  let result=value;
  if(ctx.measureText(result).width<=maxWidth)return result;
  while(result.length&&ctx.measureText(result+'…').width>maxWidth)result=Array.from(result).slice(0,-1).join('');
  return result+'…';
}

/** 绘制黑白汗笑表情；cx/cy为圆心，无返回值，只画线条，避免彩色emoji在单色屏变成黑块。 */
function drawEmptySmile(cx,cy){
  ctx.save();ctx.strokeStyle='#000';ctx.fillStyle='#000';ctx.lineWidth=1.3;
  ctx.beginPath();ctx.arc(cx,cy,12,0,Math.PI*2);ctx.stroke();
  for(const x of [cx-4,cx+4]){ctx.beginPath();ctx.arc(x,cy-1,2,Math.PI,Math.PI*2);ctx.stroke();}
  ctx.beginPath();ctx.arc(cx,cy+1,6,0,Math.PI);ctx.stroke();
  ctx.beginPath();ctx.moveTo(cx+10,cy-16);ctx.quadraticCurveTo(cx+17,cy-8,cx+11,cy-6);ctx.quadraticCurveTo(cx+5,cy-8,cx+10,cy-16);ctx.fillStyle='#fff';ctx.fill();ctx.stroke();ctx.restore();
}

/** 没有任务时居中显示用户三行文案；header为分隔区域基准，无返回值；中行大字，夜间不挡护肤。 */
function drawCodexEmpty(header){
  const lines=typeof GooseEmptyState!=='undefined'?GooseEmptyState.read():['怎么一个任务都没有？','快！       工！         作！','😅'];
  ctx.save();ctx.textAlign='center';ctx.fillStyle='#000';ctx.font='14px sans-serif';ctx.fillText(lines[0],200,header+28);
  let size=26;while(size>=10){ctx.font='bold '+size+'px sans-serif';if(ctx.measureText(lines[1]).width<=352||size===10)break;size--;}
  ctx.fillText(lines[1],200,header+65);
  if(lines[2]==='😅')drawEmptySmile(200,header+89);else{ctx.font='22px sans-serif';ctx.fillText(lines[2],200,header+97);}
  ctx.restore();
}

/** 与板端共用9x9像素形状；cx/cy为中心，保证星星上下两半在预览与实物一致。 */
function drawTaskStar(cx,cy){
  const rows=[0x010,0x010,0x038,0x1ff,0x0fe,0x07c,0x06c,0x0c6,0x082];
  for(let y=0;y<9;y++)for(let x=0;x<9;x++)if(rows[y]&(1<<x))ctx.fillRect(cx+x-4,cy+y-4,1,1);
}

/** 固定绘制四个独立任务位；night控制夜间紧凑排版，无返回值，不轮播，空位不填演示内容。 */
function drawTaskList(night){
  const header=night?146:174, first=night?156:184, height=night?26:28;
  const feedLabel=previewEmpty?'Codex · 0项':codexFeed.status==='online'?('Codex · '+codexFeed.total+'项'):codexFeed.status==='connecting'?'Codex · 连接中':'Codex · 离线';
  text(feedLabel,12,header,10,true);
  line([[12,header+5],[388,header+5]]);
  if(previewEmpty){drawCodexEmpty(header);return;}
  if(codexFeed.status==='online'&&codexFeed.total===0&&codexTasks.length===0){
    if(codexIdleSince!==null&&Date.now()-codexIdleSince>=codexIdleGraceMs)drawCodexEmpty(header);
    else{ctx.save();ctx.textAlign='center';text('看看回复，慢慢来。',200,header+54,14);ctx.restore();}
    return;
  }
  for(let i=0;i<4;i++){
    const task=codexTasks[i], top=first+i*height;
    if(!task){text('—',14,top+13,10);continue;}
    ctx.font='bold 11px sans-serif';ctx.fillStyle='#000';
    const title=fitTaskText(task.title,251);
    const titleWidth=ctx.measureText(title).width;clearUnderLabel(title,27,top+11);
    if(labelBackdrop){ctx.save();ctx.fillStyle='#fff';ctx.fillRect(12,top,14,13);ctx.fillRect(29+titleWidth,top,12,13);ctx.restore();}
    ctx.fillText(title,27,top+11);
    const baseline=top+(night?22:23);
    // 英文采用小号等宽字体，中文保持回退字体；字号/缩进与标题形成层次。
    ctx.font=/^[\x00-\x7f]*$/.test(task.project)?'10px monospace':'12px sans-serif';
    const project=fitTaskText(task.project,267);clearUnderLabel(project,25,baseline);
    if(labelBackdrop){ctx.save();ctx.fillStyle='#fff';ctx.fillRect(13,baseline-8,11,10);ctx.restore();}
    line([[16,baseline-6],[16,baseline-2],[21,baseline-2]]);ctx.fillText(project,25,baseline);
    drawCodexBadge(top,task,height);
    ctx.fillStyle="#000";drawTaskStar(18,top+6);drawTaskStar(34+titleWidth,top+6);
  }
}

/** 捕捉鹅当前坐标；返回400×300逻辑坐标及精灵尺寸，不修改现有布局。 */
function peckOrigin(){
  const phase=tick%96,progress=phase<48?phase/47:(95-phase)/47;
  if(focusPhase!=='idle'){const g=focusPetsPose().goose;return{x:g.x,y:g.y,w:60,h:65};}
  return smallGooseOrigin();
}

/** 结束前景演出；无参数/返回值，恢复同一个页面，取消声音和RAF，不修改设备/计时/任务数据。 */
function stopPeckPreview(){
  if(!peckPreview)return;
  if(typeof cancelAnimationFrame!=='undefined'&&peckPreview.raf)cancelAnimationFrame(peckPreview.raf);
  peckPreview=null;
  const audio=document.getElementById('peck-audio');if(audio&&typeof audio.pause==='function'){audio.pause();audio.currentTime=0;}
  document.getElementById('peck-preview')?.setAttribute('aria-pressed','false');
  const stop=document.getElementById('peck-stop');if(stop)stop.hidden=true;
  const status=document.getElementById('peck-status');if(status)status.textContent='鹅已回到小院。';
  drawFrame();console.info('GOOSE_PECK_PREVIEW_END hardware=unchanged');
}

/** 从当前小鹅启动游戏变大；无参数/返回值。先闪两下，再逐级变大，30fps只重绘快照与前景。 */
function startPeckPreview(automatic=false){
  if(!monochrome)return;
  if(peckPreview)stopPeckPreview();
  const origin=peckOrigin();
  // 同一JS任务中去掉原鹅后截帧；浏览器只会呈现合成后的结果，不会出现清屏/换页闪白。
  drawFrame(false);
  const background=document.createElement('canvas');background.width=canvas.width;background.height=canvas.height;
  background.getContext('2d').drawImage(canvas,0,0);
  peckPreview={origin,background,started:Date.now(),last:-Infinity,raf:0,right:tick%96<48,frame:tick%8,reduced:reducedMotion()};
  document.getElementById('peck-preview')?.setAttribute('aria-pressed','true');
  const stop=document.getElementById('peck-stop');if(stop)stop.hidden=false;
  const status=document.getElementById('peck-status');if(status)status.textContent='只闪鹅：两下预闪 → 一档一档变大 → 啄三下。';
  // MP3前面已加2.55秒静音；在按钮的用户手势内播放，声音恰好落在巨鹅出场时。
  const audio=document.getElementById('peck-audio'),sound=document.getElementById('peck-sound');
  if(!automatic&&audio&&sound?.checked&&typeof audio.play==='function'){
    audio.currentTime=0;const playing=audio.play();if(playing&&typeof playing.catch==='function')playing.catch(()=>{if(status)status.textContent='声音被浏览器拦住了，动画仍可预览。';});
  }
  renderPeckPreview(0);
  if(typeof requestAnimationFrame!=='undefined')peckPreview.raf=requestAnimationFrame(peckPreviewFrame);
  console.info('GOOSE_PECK_PREVIEW_START freeze=current-frame style=power-up hardware=unchanged');
}

/** RAF回调；timestamp为浏览器时间（这里只节流），不使用setInterval推进演出，切后台后按真实经过时间恢复。 */
function peckPreviewFrame(timestamp){
  if(!peckPreview)return;
  if(timestamp-peckPreview.last>=1000/30){peckPreview.last=timestamp;renderPeckPreview(Date.now()-peckPreview.started);}
  if(peckPreview)peckPreview.raf=requestAnimationFrame(peckPreviewFrame);
}

// 每个精灵帧只扫描一次透明边界，放大时按真正的身体尺寸排版，避免头脚被裁切。
const peckSpriteBounds=new Map();
/** 返回精灵的非透明边界；row/column为素材行列，返回局部{x,y,w,h}，只读取本地画布。 */
function peckBounds(row,column){
  const key=row+':'+column;if(peckSpriteBounds.has(key))return peckSpriteBounds.get(key);
  const pixels=monochrome.getContext('2d').getImageData(column*192,row*208,192,208).data;
  let left=192,top=208,right=0,bottom=0;
  for(let y=0;y<208;y++)for(let x=0;x<192;x++)if(pixels[(y*192+x)*4+3]>32){
    left=Math.min(left,x);top=Math.min(top,y);right=Math.max(right,x);bottom=Math.max(bottom,y);
  }
  const bounds={x:left,y:top,w:right-left+1,h:bottom-top+1};
  peckSpriteBounds.set(key,bounds);return bounds;
}

/** 在固定背景上演出；elapsed为毫秒，返回void。只有鹅闪烁/缩放，原画面不调暗、不晃动、不重排。 */
function renderPeckPreview(elapsed){
  const scene=peckPreview;if(!scene)return;
  if(elapsed>=6800){stopPeckPreview();return;}
  ctx.setTransform(1,0,0,1,0,0);ctx.drawImage(scene.background,0,0);
  ctx.setTransform(renderScale,0,0,renderScale,0,0);ctx.imageSmoothingEnabled=false;
  const origin=scene.origin,levels=[1.35,1.8,2.5,3.25,4.1];
  let size=1,visible=true,progress=0,row=scene.right?1:2,column=scene.frame,lunge=0;
  if(scene.reduced){size=4.1;progress=1;}
  else if(elapsed<720){visible=elapsed%360<220;}
  else if(elapsed<2520){
    const stage=Math.min(4,Math.floor((elapsed-720)/360));size=levels[stage];progress=(stage+1)/5;
    visible=(elapsed-720)%360<250;row=3;column=stage%4;
  }else if(elapsed<5350){
    size=4.1;progress=1;
    const cycle=Math.floor((elapsed-2650)/800),part=((elapsed-2650)%800+800)%800;
    if(elapsed>=2650&&cycle>=0&&cycle<3&&part<600){
      // 先短暂蓄力，80ms快速向镜头啄出，再收回；不使用低头帧。
      lunge=part<180?0:part<260?1-Math.pow(1-(part-180)/80,3):part<440?Math.pow(1-(part-260)/180,2):0;
    }
  }else{
    const back=Math.min(1,(elapsed-5350)/1100);progress=Math.pow(1-back,3);size=1+3.1*progress;
  }
  // 始终使用原侧脸像素素材；伸脖子帧只向前探，不采用向下找食物的低头帧。
  if(progress===1){row=7;column=lunge>.55?3:lunge>.12?2:0;}
  const bounds=peckBounds(row,column);
  const growth=(size-1)/3.1;
  // 最高身体202像素，前冲再放大5%，连同双脚完整留在300像素屏幕里。
  const height=(origin.h*bounds.h/208+(202-origin.h*bounds.h/208)*growth)*(1+lunge*.05);
  const width=height*bounds.w/bounds.h;
  const startCenter=origin.x+origin.w*(bounds.x+bounds.w/2)/192;
  const startFoot=origin.y+origin.h*(bounds.y+bounds.h)/208;
  const center=startCenter+(208-startCenter)*progress+lunge*7;
  const foot=startFoot+(283-startFoot)*progress-lunge*2;
  const x=Math.round(center-width/2),y=Math.round(foot-height);
  if(visible){
    ctx.drawImage(monochrome,column*192+bounds.x,row*208+bounds.y,bounds.w,bounds.h,x,y,Math.round(width),Math.round(height));
    // 嘴尖附近的短促放射线像游戏命中特效：只在啄出的瞬间出现，背景不跟着震动。
    if(lunge>.65){
      const tipX=x+width,tipY=y+height*.17;
      ctx.strokeStyle='#000';ctx.lineWidth=2;ctx.lineCap='square';
      for(const angle of [-1.5,-.9,-.25,.45,1.1]){
        const dx=Math.cos(angle),dy=Math.sin(angle);
        ctx.beginPath();ctx.moveTo(Math.round(tipX+dx*7),Math.round(tipY+dy*7));
        ctx.lineTo(Math.round(tipX+dx*17),Math.round(tipY+dy*17));ctx.stroke();
      }
    }
  }
  if(elapsed>=2520&&elapsed<5350){
    ctx.fillStyle='#fff';ctx.strokeStyle='#000';ctx.lineWidth=2;
    ctx.beginPath();ctx.roundRect(18,71,147,43,10);ctx.fill();ctx.stroke();
    ctx.beginPath();ctx.moveTo(155,108);ctx.lineTo(177,108);ctx.lineTo(164,95);ctx.fill();ctx.stroke();
    text('又在摸鱼？',29,100,21,true);
  }
  if(previewMode==='pixels')applyMonochrome();
}

/** 重绘400×300设备界面；showGoose默认为true，专注优先于夜间提醒，无网络/硬件副作用。 */
function drawFrame(showGoose=true){
  if(peckPreview){renderPeckPreview(Date.now()-peckPreview.started);return;}
  labelBackdrop=false;starLabelBounds=null;
  ctx.setTransform(renderScale,0,0,renderScale,0,0);
  ctx.imageSmoothingEnabled=false;ctx.fillStyle='#fff';ctx.fillRect(0,0,400,300);
  ctx.strokeStyle='#000';ctx.lineWidth=1;
  // 包括暂停、结束和休息阶段，整个番茄钟流程都不叠加日期、电量或任务卡片。
  if(focusPhase!=='idle'){
    drawFocusScreen(showGoose);
    if(previewMode==='pixels')applyMonochrome();
    return;
  }
  // 先登记信息边界，再把稀疏星空补到空白处；大飞船和鹅仍统一在最前层。
  labelBackdrop=false;starLabelBounds=[];
  const now=displayNow(), night=showSkincare(now);
  const time=new Intl.DateTimeFormat('en-GB',{timeZone:'Asia/Shanghai',hour:'2-digit',minute:'2-digit'}).format(now);
  ctx.fillStyle='#000';ctx.font='bold 21px monospace';clearUnderLabel(time,12,25);ctx.fillText(time,12,25);
  const date=new Intl.DateTimeFormat('zh-CN',{timeZone:'Asia/Shanghai',month:'numeric',day:'numeric',weekday:'short'}).format(now);
  text(date,205,24,11);text('61%',325,24,9);if(labelBackdrop){ctx.fillStyle='#fff';ctx.fillRect(348,13,33,14);ctx.fillStyle='#000';}ctx.strokeRect(350,15,26,10);ctx.fillRect(377,18,2,4);ctx.fillRect(353,18,13,4);
  line([[12,34],[388,34]]);
  drawIdleGarden(showGoose,night);
  drawTaskList(night);
  if(night){text('护肤 · 优色林 → A醇 → PM乳',18,292,12);}
  labelBackdrop=false;
  drawStarfield(night);starLabelBounds=null;
  // 鹅始终最后绘制，待办、Codex及其白色衬底都不能挡住它。
  if(adventureEnabled)drawAdventureGoose(showGoose);
  if(previewMode==='pixels')applyMonochrome();
}

/** 切换显示模式；value为clear或pixels，无返回值，仅调整预览画布分辨率，不改变设备400×300坐标。 */
function configurePreview(value){
  // 切换分辨率前结束演出，避免旧尺寸快照被裁切或拉伸。
  if(peckPreview)stopPeckPreview();
  previewMode=value;
  // 布局仍用400×300坐标；清晰模式按实际CSS宽度与屏幕DPR提高绘制分辨率。
  // 实机模式固定1倍，再去除灰色抗锯齿，避免把高清排版冒充硬件字形效果。
  const width=canvas.clientWidth||800;
  const dpr=typeof window==='undefined'?1:(window.devicePixelRatio||1);
  renderScale=value==='pixels'?1:Math.max(2,Math.ceil(width/400*dpr));
  canvas.width=400*renderScale;canvas.height=300*renderScale;
  document.getElementById('view-clear')?.setAttribute('aria-pressed',String(value==='clear'));
  document.getElementById('view-pixels')?.setAttribute('aria-pressed',String(value==='pixels'));
  const note=document.getElementById('view-note');
  if(note)note.textContent=value==='clear'?'高清渲染看布局；字形细节以实机为准':'400×300黑白像素，放大后会有正常锯齿';
  drawFrame();
  console.info('DEVICE_PREVIEW_RENDER mode='+value+' scale='+renderScale);
}

/** 将实机模式画布转为纯黑白；无参数/返回值，阈值224保留整数坐标细线，不访问网络或设备。 */
function applyMonochrome(){
  const data=ctx.getImageData(0,0,canvas.width,canvas.height);
  for(let i=0;i<data.data.length;i+=4){const ink=.299*data.data[i]+.587*data.data[i+1]+.114*data.data[i+2];const value=ink<224?0:255;data.data[i]=data.data[i+1]=data.data[i+2]=value;data.data[i+3]=255;}
  ctx.putImageData(data,0,0);
}

/** 模拟KEY短按；无参数/返回值，按截止时间计时，不阻塞动画，不连接硬件。 */
function pressKey(){
  if(focusPhase==='focus'||focusPhase==='break'){
    remaining=Math.max(0,Math.ceil((deadline-Date.now())/1000));
    if(!remaining){finishFocus();return;}
    previousPhase=focusPhase;focusPhase='paused';deadline=0;
  }else if(focusPhase==='paused'){
    focusPhase=previousPhase;deadline=Date.now()+remaining*1000;
  }else{
    const rest=focusPhase==='done';remaining=rest?300:1500;focusPhase=rest?'break':'focus';deadline=Date.now()+remaining*1000;focusPetTick=0;
  }
  drawFrame();
}

/** 模拟KEY长按取消；无参数/返回值，恢复默认25分钟，只修改本地预览状态。 */
function resetFocus(){focusPhase='idle';remaining=1500;deadline=0;speechUntil=0;focusPetTick=0;drawFrame();}

/** 完成专注/休息；无参数/返回值，只显示预定播报文本，同一阶段不重复完成。 */
function finishFocus(){
  if(focusPhase!=='focus'&&focusPhase!=='break')return;
  const rest=focusPhase==='break';focusPhase=rest?'breakDone':'done';remaining=0;deadline=0;speechUntil=Date.now()+6000;
  drawFrame();console.info('DEVICE_PREVIEW_TIMER_DONE phase='+focusPhase+' audio=not-played');
}

/** 每秒更新计时；无参数/返回值，以截止时间恢复后台节流造成的漏帧，不进行任何设备操作。 */
function updateFocus(){if(focusPhase!=='focus'&&focusPhase!=='break')return;remaining=Math.max(0,Math.ceil((deadline-Date.now())/1000));if(!remaining)finishFocus();else drawFrame();}

sprite.onload=()=>{monochrome=makeMonochrome(sprite);drawFrame();console.info('DEVICE_DASHBOARD_PREVIEW_READY 400x300 hardware=unchanged codex=snapshot');};
loongBearSprite.onload=()=>{loongBearFrames=prepareLoongBear(loongBearSprite);drawFrame();console.info('LOONG_BEAR_PREVIEW_READY hardware=unchanged');};
loongBearSprite.src='assets/loong-polar-bear.png';
compactSprite.onload=()=>{compactMonochrome=compactSprite;drawFrame();};
compactSprite.src='assets/goose-compact.png?v=1';
sprite.onerror=()=>console.error('Failed to load local goose sprite');sprite.src='assets/goose-spritesheet.png';
document.querySelectorAll('[data-mode]').forEach(button=>{button.onclick=()=>{mode=button.dataset.mode;tick=0;document.querySelectorAll('[data-mode]').forEach(b=>b.setAttribute('aria-pressed',String(b===button)));drawFrame();};});
document.getElementById('pause').onclick=event=>{paused=!paused;event.target.textContent=paused?'继续动画':'暂停动画';event.target.setAttribute('aria-pressed',String(paused));};
document.getElementById('key').onclick=pressKey;
document.getElementById('key-long').onclick=resetFocus;
document.getElementById('expiry').onclick=()=>{if(focusPhase!=='focus'&&focusPhase!=='break')focusPhase='focus';finishFocus();};
setInterval(()=>{if(!peckPreview&&focusPhase==='idle'&&codexPeckPending>0){codexPeckPending--;startPeckPreview(true);}
  if(!paused&&!peckPreview){tick++;if((focusPhase==='focus'||focusPhase==='break')&&!reducedMotion()){focusPetTick++;}}drawFrame();},450);
setInterval(updateFocus,1000);drawFrame();

document.getElementById('view-clear')?.addEventListener('click',()=>configurePreview('clear'));
document.getElementById('view-pixels')?.addEventListener('click',()=>configurePreview('pixels'));
if(typeof window!=='undefined'){window.addEventListener('resize',()=>configurePreview(previewMode));configurePreview('clear');pollCodex();}

// 设计预览的时间切换入口；不修改系统时钟，也不影响真实25分钟计时的截止时间。
document.getElementById('time-now')?.addEventListener('click',()=>{previewHour=null;drawFrame();});
document.getElementById('time-day')?.addEventListener('click',()=>{previewHour=22;drawFrame();});
document.getElementById('time-night')?.addEventListener('click',()=>{previewHour=23;drawFrame();});

/** 只切换设计演示，不修改真实任务源；无参数/返回值，真实状态仍在后台更新。 */
function toggleEmptyPreview(){previewEmpty=!previewEmpty;const button=document.getElementById('empty-preview');button.textContent=previewEmpty?'返回真实任务':'预览空闲满5分钟';button.setAttribute('aria-pressed',String(previewEmpty));drawFrame();}
const emptyPreviewButton=document.getElementById('empty-preview');if(emptyPreviewButton)emptyPreviewButton.addEventListener('click',toggleEmptyPreview);
if(typeof window!=='undefined')window.addEventListener('storage',event=>{if(event.key==='goose-empty-copy-v1'||event.key==='goose-arrange-todos-v1')drawFrame();});

// 手动预览入口；真实30分钟事件另由全局序号驱动，不受四个显示槽限制。
document.getElementById('peck-preview')?.addEventListener('click',()=>startPeckPreview());
document.getElementById('peck-stop')?.addEventListener('click',stopPeckPreview);

/** 待办设计切换；source为demo/empty/saved，仅改页面，禁止写入真实设备或手机。 */
function setTodoPreview(source){todoSource=source;todoPage=0;drawFrame();console.info('BOARD_TODO_PREVIEW source='+source+' hardware=unchanged');}
document.getElementById('todo-demo')?.addEventListener('click',()=>setTodoPreview('demo'));
document.getElementById('todo-empty')?.addEventListener('click',()=>setTodoPreview('empty'));
document.getElementById('todo-saved')?.addEventListener('click',()=>setTodoPreview('saved'));
document.getElementById('todo-next')?.addEventListener('click',()=>{todoPage++;drawFrame();});
document.getElementById('todo-auto')?.addEventListener('click',event=>{todoAuto=!todoAuto;event.currentTarget.setAttribute('aria-pressed',String(todoAuto));});
setInterval(()=>{if(todoAuto&&!paused&&!reducedMotion()&&!peckPreview&&focusPhase==='idle'){todoPage++;drawFrame();}},8000);

/** 故事预览切幕；step为幕偏移，重播传0；无网络/设备副作用。 */
function changeAdventureScene(step){
  if(peckPreview)stopPeckPreview();
  petInteractionClock=-1;
  adventureTick=step?adventureStarts[(adventureState().scene+step)%adventureNames.length]:0;
  console.info('GOOSE_STORY_PREVIEW scene='+adventureState().scene+' hardware=unchanged');drawFrame();
}
document.getElementById('story-next')?.addEventListener('click',()=>changeAdventureScene(1));
document.getElementById('story-replay')?.addEventListener('click',()=>changeAdventureScene(0));
document.getElementById('story-toggle')?.addEventListener('click',event=>{
  if(peckPreview)stopPeckPreview();adventureEnabled=!adventureEnabled;
  event.currentTarget.setAttribute('aria-pressed',String(adventureEnabled));
  if(!adventureEnabled){petInteractionClock=-1;const status=document.getElementById('story-status');if(status)status.textContent='小剧场已关闭';}
  console.info('GOOSE_STORY_PREVIEW enabled='+adventureEnabled+' hardware=unchanged');drawFrame();
});

// 顶栏飞行100ms一帧，散步沿用450ms重绘；暂停/专注/啄屏时不推进，无新线程。
setInterval(()=>{
  if(!adventureEnabled||paused||peckPreview||focusPhase!=='idle'||reducedMotion())return;
  if(petInteractionClock>=0){
    ++petInteractionClock;
    if(petInteractionClock>=petInteractionDuration){
      petInteractionClock=-1;const status=document.getElementById('pet-interaction-status');if(status)status.textContent='各忙各的，约两分钟偶遇一次';
      console.info('PET_INTERACTION_END hardware=unchanged');
    }
    drawFrame();return;
  }
  const previous=adventureState().scene;
  adventureTick=(adventureTick+1)%adventurePeriod;
  if(adventureTick===0&&++petInteractionCycles%3===0&&startPetInteraction()){drawFrame();return;}
  if(adventureState().scene!==previous)console.info('GOOSE_THEATRE_STAGE scene='+adventureState().scene+' hardware=unchanged');
  const scene=adventureState().scene;
  if((scene!==0&&scene!==7)||scene!==previous)drawFrame();
},100);

/** 切换Dot排版样例/无消息状态；只改变网页预览。 */
document.getElementById("dot-preview")?.addEventListener("click",()=>{dotPreview=!dotPreview;drawFrame();});

/** 时间预览只改变样例发送时刻；持续重绘沿用原动画，不增加计时器或设备请求。 */
document.querySelectorAll('[data-loong-age]').forEach(button=>button.addEventListener('click',()=>{
  loongPreviewSentAt=Date.now()-Number(button.dataset.loongAge)*60000;
  document.querySelectorAll('[data-loong-age]').forEach(item=>item.setAttribute('aria-pressed',String(item===button)));
  dotPreview=true;drawFrame();console.info('LOONG_TIME_PREVIEW minutes='+button.dataset.loongAge+' hardware=unchanged');
}));

/** 单次查看北极熊动作；按钮只操作网页演出，播完自然恢复自动循环。 */
document.querySelectorAll('[data-bear-action]').forEach(button=>button.addEventListener('click',()=>{
  loongBearForced=button.dataset.bearAction||null;loongBearForcedAt=tick;drawFrame();
  console.info('LOONG_BEAR_ACTION action='+(loongBearForced||'auto')+' hardware=unchanged');
}));

/** 手动预览同一偶遇演出；仅网页按钮触发，不启用声音或实际设备连接。 */
document.getElementById('pet-interaction')?.addEventListener('click',()=>{
  if(!adventureEnabled){adventureEnabled=true;document.getElementById('story-toggle')?.setAttribute('aria-pressed','true');}
  if(startPetInteraction())drawFrame();
});

/** 直接查看专注双宠片段；按钮data-focus-pets为起始拍，只控制网页，芜湖仅用跟随熊的文字气泡，不播放音频。 */
document.querySelectorAll('[data-focus-pets]').forEach(button=>button.addEventListener('click',()=>{
  if(peckPreview)stopPeckPreview();petInteractionClock=-1;
  if(focusPhase==='idle'||focusPhase==='done'||focusPhase==='breakDone')pressKey();
  focusPetTick=Number(button.dataset.focusPets);drawFrame();
  console.info('FOCUS_PETS_PREVIEW tick='+focusPetTick+' hardware=unchanged');
}));
