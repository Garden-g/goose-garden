/** 两个设计预览页共享的三行空态文案；仅浏览器本地保存，不表示已蓝牙同步到实物。 */
(function(root){
  const key='goose-empty-copy-v1';
  const defaults=['怎么一个任务都没有？','快！       工！         作！','😅'];
  const limits=[20,30,8];
  /** lines为三条字符串；返回独立数组；行数/长度/控制字符不合法抛Error，无外部副作用。 */
  function validate(lines){
    if(!Array.isArray(lines)||lines.length!==3)throw new Error('请填写三行内容');
    return lines.map((line,i)=>{
      if(typeof line!=='string'||!line.trim()||Array.from(line).length>limits[i]||/[\x00-\x1f\x7f]/.test(line))throw new Error('第'+(i+1)+'行内容为空或过长');
      return line;
    });
  }
  /** 无参数；读取本地草稿，返回三行文本；无存储权限或坏数据时用默认值，不抛异常。 */
  function read(){try{const raw=root.localStorage.getItem(key);return raw?validate(JSON.parse(raw)):defaults.slice();}catch{return defaults.slice();}}
  /** lines为三行文本；验证后保存并返回副本；存储不可用抛异常交给UI反馈，不向设备发送。 */
  function save(lines){const copy=validate(lines);root.localStorage.setItem(key,JSON.stringify(copy));return copy;}
  root.GooseEmptyState={key,defaults:defaults.slice(),limits:limits.slice(),read,save,validate};
})(globalThis);
