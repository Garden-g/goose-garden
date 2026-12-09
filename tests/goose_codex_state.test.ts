import assert from 'node:assert/strict';
import test from 'node:test';
import {parseLocalUnreadIds,displayState} from '../scripts/goose_codex_state';

/** ids为本机未读列表；返回隔离测试用桌面状态对象，不包含任何真实账号信息。 */
function fixture(ids:string[]){return {'electron-thread-read-state-v1':{unreadByIdentity:{account:{'local:host':ids,'remote-control:other':['remote-only']}}}};}

test('unloaded manual unread is review; reading clears it without inventing running',()=>{
  const unread=parseLocalUnreadIds(fixture(['unloaded']));
  assert.equal(displayState('unloaded',{status:'unknown',evidence:'unavailable'},unread),'review');
  assert.equal(displayState('unloaded',undefined,unread),'review');
  assert.equal(displayState('unloaded',{status:'review',evidence:'live'},parseLocalUnreadIds(fixture([]))),null);
  assert.equal(displayState('remote-only',undefined,unread),null);
});
test('actual runtime and approvals outrank unread, missing read-state uses live evidence only',()=>{
  assert.equal(displayState('t',{status:'running',evidence:'live'},new Set(['t'])),'running');
  assert.equal(displayState('t',{status:'review',evidence:'live',awaitingInput:true},new Set()),'review');
  assert.equal(displayState('t',{status:'review',evidence:'live'},null),'review');
  assert.equal(displayState('t',{status:'unknown',evidence:'unavailable'},null),null);
});
test('ambiguous accounts/hosts and malformed structures fail closed',()=>{
  assert.equal(parseLocalUnreadIds({}),null);
  assert.equal(parseLocalUnreadIds({'electron-thread-read-state-v1':{unreadByIdentity:{a:{'local:x':[]},b:{'local:y':[]}}}}),null);
  assert.equal(parseLocalUnreadIds({'electron-thread-read-state-v1':{unreadByIdentity:{a:{'local:x':[],'local:y':[]}}}}),null);
  assert.equal(parseLocalUnreadIds(fixture([1 as any])),null);
  assert.deepEqual([...parseLocalUnreadIds(fixture([]))!],[]);
});
