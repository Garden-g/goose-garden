/** 手机「安排」交互预览：只读真实四槽快照；撤下/待办仅存当前浏览器，绝不调用设备写接口。 */
(()=>{
  const IGNORE_KEY='goose-arrange-dismissed-v1',TODO_KEY='goose-arrange-todos-v1';
  const stateNames={running:'正在运行',review:'待查看',waiting:'等你回答',followup:'待跟进',overdue:'已过30分钟'};
  let tasks=[],ignored=new Set(),todos=[];

  /** 读取有界本地数组；key为存储名，返回数组。坏数据/禁用存储时安全降级，不抛异常。 */
  function readArray(key){
    try{const value=JSON.parse(localStorage.getItem(key)||'[]');return Array.isArray(value)?value.slice(0,200):[];}
    catch(error){console.warn('ARRANGE_STORAGE_READ_FAILED',key);return [];}
  }
  /** 校验任务白名单；item为未知数据，返回布尔，不读取或写入外部状态。 */
  function validTask(item){return item&&typeof item.id==='string'&&item.id.length<=128&&typeof item.title==='string'&&typeof item.project==='string'&&Object.hasOwn(stateNames,item.state);}
  ignored=new Set(readArray(IGNORE_KEY).filter(item=>typeof item==='string'));
  todos=readArray(TODO_KEY).filter(item=>item&&typeof item.id==='string'&&typeof item.text==='string'&&item.text.length<=80&&typeof item.done==='boolean');

  /** 切换安排子页；name为tasks/skin/todo，无返回值/网络操作，非法项直接忽略。 */
  function selectArrange(name){
    if(!['tasks','skin','todo'].includes(name))return;
    document.querySelectorAll('[data-arrange]').forEach(button=>button.setAttribute('aria-selected',String(button.dataset.arrange===name)));
    for(const id of ['tasks','skin','todo'])document.getElementById('arrange-'+id).hidden=id!==name;
  }
  /** 在预览撤下本轮；task为元数据，仅保存ID不留历史列表，存储失败不修改画面。 */
  function dismissTask(task){
    if(!['followup','overdue'].includes(task.state))return;
    const next=new Set(ignored);next.add(task.id);
    try{localStorage.setItem(IGNORE_KEY,JSON.stringify([...next]));}
    catch(error){toast('预览未能保存，请重试');return;}
    ignored=next;renderTasks();toast('已从预览撤下，不影响Codex对话');
    console.info('ARRANGE_DISMISSED_PREVIEW hardware=unchanged');
  }
  /** 构建一行任务；task为安全元数据，hidden表示已忽略，返回DOM节点。全部文本使用textContent防注入。 */
  function taskRow(task,hidden){
    const row=document.createElement('article');row.className='arrange-task-row';
    const content=document.createElement('div'),title=document.createElement('p'),meta=document.createElement('div');
    title.className='arrange-task-name';title.textContent=task.title.slice(0,120);
    meta.className='arrange-task-meta';
    const project=document.createElement('span'),state=document.createElement('span');
    project.textContent=task.project.slice(0,120);state.className='arrange-task-state';state.textContent=hidden?'不再提醒':stateNames[task.state];
    meta.append(project,state);content.append(title,meta);
    const action=document.createElement('button');action.className='arrange-ignore';action.type='button';action.textContent='不再提醒';
    action.disabled=!['followup','overdue'].includes(task.state);
    if(action.disabled)action.title='只有待跟进、已过30分钟的对话可以撤下';
    action.setAttribute('aria-label','不再提醒：'+task.title);action.onclick=()=>dismissTask(task);
    row.append(content,action);return row;
  }
  /** 生成空态文字；message为纯文本，返回段落，不接收HTML，无异常。 */
  function emptyRow(message){const p=document.createElement('p');p.className='empty';p.textContent=message;return p;}
  /** 重绘任务与已忽略列表；无参数/返回值，忽略动作不删除Codex对话，不访问设备。 */
  function renderTasks(){
    const visible=tasks.filter(task=>!ignored.has(task.id));
    const list=document.getElementById('arrange-task-list');list.replaceChildren(...visible.map(task=>taskRow(task,false)));
    if(!visible.length)list.append(emptyRow('暂时没有要鹅惦记的事，歇一会儿。'));
    document.getElementById('arrange-task-count').textContent=visible.length+' 项';

  }
  /** 只读加载Macbook当前四槽；无参数/返回值。断线明确展示示例，不把请求成功当成忽略已同步。 */
  async function loadTasks(){
    const controller=new AbortController(),timer=setTimeout(()=>controller.abort(),2500);
    try{
      const response=await fetch('/api/codex/status',{cache:'no-store',signal:controller.signal});
      if(!response.ok)throw new Error('Task source unavailable');
      const data=await response.json();
      if(data.status!=='online'||!Array.isArray(data.tasks)||!data.tasks.every(validTask))throw new Error('Task source offline');
      tasks=data.tasks.slice(0,4);
      // 恢复仍能找到被忽略的条目，即使它已不在四槽快照中；这只是预览方便试交互。
      document.getElementById('arrange-task-source').textContent=tasks.length+' 项 Codex · 交互预览';
    }catch(error){
      tasks=[{id:'demo-followup',title:'示例 · 整理项目需求',project:'大鹅的小院',state:'followup'},
        {id:'demo-review',title:'示例 · 检查界面效果',project:'手机 App',state:'review'}];
      document.getElementById('arrange-task-source').textContent='示例 Codex · 交互预览';
      console.info('ARRANGE_TASKS_DEMO source=unavailable');
    }finally{clearTimeout(timer);renderTasks();}
  }
  /** 持久化预览待办；next为白名单数组，成功返回true并重绘，存储失败返回false不覆盖当前列表。 */
  function saveTodos(next){
    try{localStorage.setItem(TODO_KEY,JSON.stringify(next));}
    catch(error){toast('待办未能保存，请重试');console.warn('ARRANGE_TODO_SAVE_FAILED');return false;}
    todos=next;renderTodos();console.info('ARRANGE_TODO_PREVIEW_SAVED count='+todos.length);return true;
  }
  /** 重绘可勾选待办；无参数/返回值，不发外部请求，删除不影响其他事项。 */
  function renderTodos(){
    const list=document.getElementById('todo-list');list.replaceChildren();
    for(const item of todos){
      const row=document.createElement('div'),label=document.createElement('label'),check=document.createElement('input'),text=document.createElement('span'),edit=document.createElement('button'),remove=document.createElement('button');
      row.className='todo-row';row.dataset.done=String(item.done);check.type='checkbox';check.checked=item.done;text.textContent=item.text;
      check.onchange=()=>{if(!saveTodos(todos.map(value=>value.id===item.id?{...value,done:check.checked}:value)))check.checked=item.done;};
      remove.type='button';remove.textContent='×';remove.setAttribute('aria-label','删除待办：'+item.text);remove.onclick=()=>saveTodos(todos.filter(value=>value.id!==item.id));
      edit.type='button';edit.textContent='✎';edit.setAttribute('aria-label','修改待办：'+item.text);
      edit.onclick=()=>{
        const form=document.createElement('form'),input=document.createElement('input'),save=document.createElement('button'),cancel=document.createElement('button');
        form.className='todo-entry';input.value=item.text;input.maxLength=80;input.setAttribute('aria-label','修改待办内容');
        save.type='submit';save.textContent='保存';cancel.type='button';cancel.textContent='取消';
        form.onsubmit=event=>{event.preventDefault();const value=input.value.trim();if(value)saveTodos(todos.map(v=>v.id===item.id?{...v,text:value}:v));};
        cancel.onclick=renderTodos;input.onkeydown=event=>{if(event.key==='Escape')renderTodos();};
        form.append(input,save,cancel);row.replaceChildren(form);input.focus();input.select();
      };
      label.append(check,text);row.append(label,edit,remove);list.append(row);
    }
    if(!todos.length)list.append(emptyRow('先记一件小事，不用一下安排太多。'));
  }
  document.querySelectorAll('[data-arrange]').forEach(button=>{
    button.onclick=()=>selectArrange(button.dataset.arrange);
    // 左右方向键切换标签并移动焦点，保持键盘与触屏入口一致。
    button.onkeydown=event=>{
      if(!['ArrowLeft','ArrowRight','Home','End'].includes(event.key))return;
      event.preventDefault();const names=['tasks','skin','todo'],index=names.indexOf(button.dataset.arrange);
      const next=event.key==='Home'?0:event.key==='End'?2:(index+(event.key==='ArrowRight'?1:2))%3;
      selectArrange(names[next]);document.getElementById('tab-'+names[next]).focus();
    };
  });
  document.getElementById('todo-form').onsubmit=event=>{
    event.preventDefault();const input=document.getElementById('todo-input'),text=input.value.trim();if(!text)return;
    if(todos.length>=50){toast('先完成一些小事，再添加吧');return;}
    if(saveTodos([...todos,{id:Date.now()+'-'+Math.random().toString(36).slice(2),text:text.slice(0,80),done:false}]))input.value='';
  };
  document.getElementById('preview-arrange').onclick=()=>navigate('plan');
  selectArrange('tasks');renderTodos();loadTasks();
  // 此轮评审默认打开安排页，正式App的默认小院首页不变。
  navigate('plan');
  console.info('ARRANGE_PREVIEW_READY sections=tasks,skin,todo hardware=unchanged');
})();
