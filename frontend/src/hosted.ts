import {saveState} from './save_state';
import {accountDatabase, hostedAccount} from './account';
import {ApiError, forgetPlace, retryRead, sessionEnded} from './client';

const nativeStorage = window.localStorage;
const prefix = `kanava-account:${hostedAccount}:`;
const browserKey = prefix + 'kanava-browser';
const browser = nativeStorage.getItem(browserKey) ?? crypto.randomUUID();
if(hostedAccount) nativeStorage.setItem(browserKey,browser);
const recoveryKey = `kanava-browser:${browser}`;
const databases = ['kanava-drafts','kanava-source-drafts','kanava-policy-drafts','kanava-glossary-tables','kanava-policy-worker'];
interface Store {keyPath:string|string[]|null;autoIncrement:boolean;rows:unknown[]}
interface Database {name:string;version:number;stores:Record<string,Store>}
interface Snapshot {local:Record<string,string>;databases:Database[]}
let acknowledged = '';let flight:Promise<void>|null=null;let active=true;let failed=false;
if(hostedAccount)saveState.register(()=>failed?'failed':null);

function open(name:string,version?:number,stores?:Record<string,Store>):Promise<IDBDatabase>{
  return new Promise((resolve,reject)=>{const request=indexedDB.open(name,version);request.onupgradeneeded=()=>{for(const [store,definition] of Object.entries(stores??{}))if(!request.result.objectStoreNames.contains(store))request.result.createObjectStore(store,{keyPath:definition.keyPath,autoIncrement:definition.autoIncrement});};request.onsuccess=()=>resolve(request.result);request.onerror=()=>reject(request.error);});
}
async function capture():Promise<Snapshot>{
  const local:Record<string,string>={};for(let i=0;i<nativeStorage.length;i++){const key=nativeStorage.key(i);if(key?.startsWith(prefix)&&key!==browserKey)local[key.slice(prefix.length)]=nativeStorage.getItem(key)!;}
  const available=await indexedDB.databases();const saved:Database[]=[];
  for(const name of databases.map(accountDatabase)){if(!available.some(item=>item.name===name))continue;const db=await open(name);try{const stores:Record<string,Store>={};const names=[...db.objectStoreNames];if(names.length){const tx=db.transaction(names);await Promise.all(names.map(async name=>{const store=tx.objectStore(name);const rows=await new Promise<unknown[]>((resolve,reject)=>{const request=store.getAll();request.onsuccess=()=>resolve(request.result);request.onerror=()=>reject(request.error);});stores[name]={keyPath:store.keyPath,autoIncrement:store.autoIncrement,rows};}));}saved.push({name,version:db.version,stores});}finally{db.close();}}
  return {local,databases:saved};
}
export async function flushRecovery():Promise<void>{
  if(!hostedAccount||!active)return;if(flight){await flight;return flushRecovery();}
  flight=(async()=>{const snapshot=await capture(),serialized=JSON.stringify(snapshot);if(serialized===acknowledged)return;const response=await fetch('/api/account/recovery',{method:'PUT',headers:{'Content-Type':'application/json'},body:JSON.stringify({key:recoveryKey,value:snapshot})});if(response.status===401)sessionEnded();if(!response.ok)throw new Error('Workspace edits are stored on this device only.');acknowledged=serialized;failed=false;saveState.check();})().catch(error=>{failed=true;saveState.check();throw error;}).finally(()=>{flight=null;});await flight;
}
export async function startHosted():Promise<void>{
  if(!hostedAccount)return;
  const {entries}=await retryRead<{entries:{key:string;value:Snapshot}[]}>('/account/recovery').catch(error=>{
    if(error instanceof ApiError&&error.status===401)throw new Error('Sign in to restore workspace drafts.');
    throw error;
  });
  const saved=entries.find(entry=>entry.key===recoveryKey)?.value;
  if(saved){for(const [key,value] of Object.entries(saved.local))if(nativeStorage.getItem(prefix+key)===null)nativeStorage.setItem(prefix+key,value);
    for(const snapshot of saved.databases){if(!databases.map(accountDatabase).includes(snapshot.name))continue;const db=await open(snapshot.name,snapshot.version,snapshot.stores);try{const names=[...db.objectStoreNames];const counts=await Promise.all(names.map(name=>new Promise<number>((resolve,reject)=>{const request=db.transaction(name).objectStore(name).count();request.onsuccess=()=>resolve(request.result);request.onerror=()=>reject(request.error);})));if(counts.some(count=>count>0))continue;for(const [name,definition] of Object.entries(snapshot.stores)){if(!db.objectStoreNames.contains(name))continue;const count=await new Promise<number>((resolve,reject)=>{const request=db.transaction(name).objectStore(name).count();request.onsuccess=()=>resolve(request.result);request.onerror=()=>reject(request.error);});if(count)continue;await new Promise<void>((resolve,reject)=>{const tx=db.transaction(name,'readwrite'),store=tx.objectStore(name);for(const row of definition.rows){const value=row as {key:string};const key=Array.isArray(definition.keyPath)?definition.keyPath.map(field=>(row as Record<string,IDBValidKey>)[field]):definition.keyPath?(row as Record<string,IDBValidKey>)[definition.keyPath]:value.key;const existing=store.get(key);existing.onsuccess=()=>{if(!existing.result)store.put(row);};}tx.oncomplete=()=>resolve();tx.onerror=()=>reject(tx.error);});}}finally{db.close();}}
  }
  // Restore first, then let the server copy catch up while the workbench opens.
  void flushRecovery().catch(()=>{});setInterval(()=>void flushRecovery().catch(()=>{}),2000);
}
export async function signOut():Promise<void>{
  await flushRecovery();const response=await fetch('/auth/logout',{method:'POST'});if(!response.ok)throw new Error('Sign out did not complete.');active=false;forgetPlace();location.assign('/login');
}
