// 只在本地浏览器绘制预览，不连接硬件，不请求外部接口。
const canvas = document.getElementById('screen');
const ctx = canvas.getContext('2d');
const sprite = new Image();
let mode = 'walk', tick = 0, paused = false;
let monochrome;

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

/** 绘制一帧 400×300 UI；无参数/返回值，无网络或设备副作用。 */
function drawFrame(showGoose = true) {
  ctx.imageSmoothingEnabled = false;
  ctx.fillStyle = '#fff'; ctx.fillRect(0, 0, 400, 300);
  ctx.fillStyle = '#000'; ctx.strokeStyle = '#000'; ctx.lineWidth = 1;
  ctx.font = 'bold 32px monospace'; ctx.fillText('18:30', 17, 43);
  ctx.font = '13px sans-serif'; ctx.fillText('10月20日  周二', 241, 23);
  ctx.strokeRect(330, 34, 32, 12); ctx.fillRect(363, 38, 2, 4); ctx.fillRect(333, 37, 17, 6);
  ctx.font = '11px monospace'; ctx.fillText('61%', 301, 45);
  ctx.beginPath(); ctx.moveTo(17, 58); ctx.lineTo(383, 58); ctx.stroke();
  drawGarden();
  // 先走到池边再走回小屋；换向时使用原素材中的向左动画，避免倒着滑行。
  const phase = tick % 96;
  const goingRight = phase < 48;
  const progress = goingRight ? phase / 47 : (95 - phase) / 47;
  const gooseX = Math.round(73 + progress * 162);
  const row = mode === 'wing' ? 3 : mode === 'bow' ? 5 : goingRight ? 1 : 2;
  const frames = mode === 'wing' ? 4 : 8;
  const frame = tick % frames;
  // 原始精灵每格 192×208；保持原来的鹅形象，使用最近邻缩放。
  if(monochrome && showGoose) ctx.drawImage(monochrome, frame*192, row*208, 192, 208, gooseX, 100, 108, 117);
  ctx.fillStyle='#fff';ctx.fillRect(146,81,139,26);ctx.strokeRect(146,81,139,26);
  line([[169,107],[169,112],[175,107]]);
  ctx.fillStyle='#000';ctx.font = '12px sans-serif';
  ctx.fillText(mode==='wing'?'嘎！伸个懒腰。':mode==='bow'?'瞅瞅，有啥好吃的？':goingRight?'去池塘边溜达一下。':'回家看看，嘎。', 155, 99);
  ctx.beginPath();ctx.moveTo(17,216);ctx.lineTo(383,216);ctx.stroke();
  ctx.font = 'bold 15px sans-serif';ctx.fillText('今晚护肤', 18, 243);
  ctx.font = '19px sans-serif';ctx.fillText('优色林  →  A醇  →  PM乳', 18, 277);
}

sprite.onload = () => { monochrome = makeMonochrome(sprite); drawFrame(); console.info('Goose garden preview ready: smaller pet, patrol path, monochrome 400x300'); };
sprite.onerror = () => console.error('Failed to load local goose sprite');
sprite.src = 'assets/goose-spritesheet.png';
document.querySelectorAll('[data-mode]').forEach(button => {
  button.onclick = () => {
    mode = button.dataset.mode; tick = 0;
    document.querySelectorAll('[data-mode]').forEach(b => b.setAttribute('aria-pressed', String(b===button)));
    drawFrame();
  };
});
document.getElementById('pause').onclick = event => { paused = !paused;event.target.textContent = paused ? '继续动画' : '暂停动画';event.target.setAttribute('aria-pressed', String(paused)); };
setInterval(() => { if(!paused) {tick++;drawFrame();} }, 450);
drawFrame();
