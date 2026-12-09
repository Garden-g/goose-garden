/** 桌面状态合并规则：未读标记独立于运行时是否加载；只读UI状态，不读取对话正文。 */
import {readFileSync} from 'node:fs';
import {join} from 'node:path';

/** home为Codex目录；返回唯一当前账号/本机的未读ID集合，未知结构返回null，不猜账号或混入远程。 */
export function readLocalUnreadIds(home:string):Set<string>|null {
  try {
    const data=JSON.parse(readFileSync(join(home,'.codex-global-state.json'),'utf8'));
    return parseLocalUnreadIds(data);
  } catch { return null; }
}

/** data为桌面状态JSON；返回本机未读集合，格式变化/账号不唯一返回null；不修改输入、不抛异常。 */
export function parseLocalUnreadIds(data:any):Set<string>|null {
  const identities=data?.['electron-thread-read-state-v1']?.unreadByIdentity;
  if(!identities||typeof identities!=='object'||Array.isArray(identities)||Object.keys(identities).length!==1)return null;
  const groups=Object.values(identities)[0];
  if(!groups||typeof groups!=='object'||Array.isArray(groups))return null;
  const local=Object.entries(groups).filter(([host])=>host.startsWith('local:'));
  if(local.length!==1||!Array.isArray(local[0][1])||!local[0][1].every(id=>typeof id==='string'))return null;
  return new Set(local[0][1]);
}

/** id为主任务ID、session为可缺失的运行快照、unread为UI未读集合；返回显示状态或null，不捏造运行。 */
export function displayState(id:string,session:any,unread:Set<string>|null):'running'|'review'|null {
  const live=session?.evidence==='live';
  if(live&&session.status==='running')return 'running';
  if(live&&(session.awaitingInput||session.detail==='Codex reported an error'))return 'review';
  // UI未读是独立证据：notLoaded任务不一定有运行时快照，但手动未读仍应提示待查看。
  if(unread!==null)return unread.has(id)?'review':null;
  return live&&session.status==='review'?'review':null;
}
