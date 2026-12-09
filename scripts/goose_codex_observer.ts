/**
 * 大鹅只读观察器：复用 Monitor 的 CodexProvider，不启动 Electron 或任何模型任务。
 * 上游 MIT：https://github.com/JustinTervala/monitor
 * 固定源码：69b148a3b31350a6bb3546d3dabddf659d891e3b；许可证随构建产物保留。
 * stdout 仅输出允许公开给本机预览的元数据；上游不支持的状态不冒充运行/完成。
 */
import { DatabaseSync } from 'node:sqlite';
import { homedir } from 'node:os';
import { basename, join } from 'node:path';
import {readLocalUnreadIds,displayState} from './goose_codex_state';
import { CodexProvider } from '../.tools/third-party/monitor/src/providers/codex/index';
import { findStateDatabase } from '../.tools/third-party/monitor/src/providers/codex/catalog';

const home = process.env.CODEX_HOME || join(homedir(), '.codex');
const provider = new CodexProvider(home);
let health = 'connecting', sessions: any[] = [], catalog = new Map<string, any>();
let tracked = '', catalogOK = false;
const transitions = new Map<string, { identity: string; at: number }>();

/** 只读读取全部未归档桌面主任务名称/项目；无参数/返回值，结构错误清空来源并由下次轮询重试。 */
function refreshCatalog(): void {
  try {
    const db = new DatabaseSync(findStateDatabase(home), { readOnly: true });
    try {
      db.exec('PRAGMA query_only=ON; PRAGMA busy_timeout=1000;');
      const rows = db.prepare(`SELECT t.id,t.name,t.title,t.cwd,t.updated_at,p.name AS project
        FROM threads t LEFT JOIN projects p ON p.id=t.project_id
        WHERE t.archived=0 AND t.agent_path IS NULL AND t.originator='Codex Desktop'`).all();
      catalog = new Map(rows.map(r => [String(r.id), r]));
      catalogOK = true;
      const ids = [...catalog.keys()].sort(), signature = ids.join(',');
      if (signature !== tracked) { tracked = signature; provider.track(ids); }
    } finally { db.close(); }
  } catch { catalogOK = false; catalog.clear(); }
}

/** 将上游状态缩减到四槽位协议；参数无，返回void，管道关闭时交给进程退出处理，不输出正文。 */
function publish(): void {
  const online = health === 'live' && catalogOK, now = Date.now();
  const unread=readLocalUnreadIds(home),byId=new Map(sessions.map(s=>[s.externalId,s]));
  const candidates=online?[...catalog.values()].map(meta=>({meta,session:byId.get(String(meta.id)),
    state:displayState(String(meta.id),byId.get(String(meta.id)),unread)})).filter(item=>item.state):[];
  const visibleIds=new Set(candidates.map(item=>String(item.meta.id)));
  // 已读后再标未读是一个新的提醒；不因沿用旧review身份而漏掉慢闪。
  if(online)for(const [id,old] of transitions)if(!visibleIds.has(id))old.identity='read';
  const tasks=candidates.map(({meta,session:s,state})=>{
      const id=String(meta.id),identity=state+':'+(s?.attentionKey||s?.activityAt||'manual-unread');
      const old=transitions.get(id);
      if(!old||old.identity!==identity)transitions.set(id,{identity,at:old?now:now-6000});
      return {id,title:String(meta.name||meta.title||'未命名任务').split('\n')[0].slice(0,120),
        project:String(meta.project||basename(String(meta.cwd))||'未归属项目').slice(0,120),
        state,changed_at:transitions.get(id)!.at/1000,sort:s?.updatedAt||meta.updated_at*1000||0};
    }).sort((a,b)=>Number(b.state==='review')-Number(a.state==='review')||b.sort-a.sort);
  for(const id of transitions.keys())if(!catalog.has(id))transitions.delete(id);
  process.stdout.write(JSON.stringify({ schema:1, generated_at:now/1000, source:'monitor-desktop-observer',
    status:online?'online':'offline', total:tasks.length, tasks:tasks.slice(0,4).map(({sort,...task})=>task) })+'\n');
}

/** 结束观察连接；无参数/返回值，不结束或重启任何 Codex 用户任务。 */
function stop(): void { provider.stop(); process.exit(0); }
process.on('SIGTERM', stop); process.on('SIGINT', stop);
process.stdout.on('error', stop);
refreshCatalog();
await provider.start({ health(value) { health=value.state; publish(); }, sessions(value) { sessions=value; } });
setInterval(() => { refreshCatalog(); publish(); }, 2000);
