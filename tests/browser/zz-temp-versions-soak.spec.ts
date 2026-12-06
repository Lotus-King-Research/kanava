// TEMPORARY: CI soak for the translation-versions.spec.ts:116 flake. Removed before merge.
import {test,expect,type Page} from '@playwright/test';
import {chooseProject} from './navigation_helpers';
const headers={'X-Kanava-Client':'versions-fixture'};
async function setup(page:Page){const p=await(await page.request.post('/__test/alignment/project',{headers})).json();await page.goto('/');await chooseProject(page,new RegExp(p.project.title));return p;}
const pair=(page:Page,id=1)=>page.locator(`.pair-row[data-segment="${id}"]`);
// Versions are the first section of the passage inspector's History tab.
const pane=(page:Page)=>page.getByRole('region',{name:'Translation versions',exact:true});
const inspected=(page:Page)=>page.locator('#passage-inspector .inspector-header .pane-title');
async function open(page:Page,id=1){await pair(page,id).hover();await pair(page,id).getByRole('button',{name:'History',exact:true}).click();await expect(pane(page).locator('.version-entry')).not.toHaveCount(0);await page.evaluate(async()=>{await Promise.all(document.getAnimations().map(a=>a.finished.catch(()=>{})));});}
async function saved(page:Page,text:string){const target=page.getByRole('textbox',{name:'Translation passage 1',exact:true});await target.fill(text);await expect(pair(page).locator('.save-status')).toHaveAttribute('data-activity','saved');}

for(let run=0;run<12;run++)test(`TEMP soak ${run}: newer version during older-page request`,async({page})=>{
  
  await page.addInitScript(()=>{const log:string[]=(window as any).__log=[];const t0=performance.now();const L=(m:string)=>log.push(Math.round(performance.now()-t0)+' '+m);const f=window.fetch;window.fetch=async(...a:any[])=>{const u=String(a[0]);if(u.includes('versions')||u.includes('/segments/'))L('fetch> '+u.replace(/.*editions\/[^/]+/,''));const r=await f.apply(window,a as any).catch((e:any)=>{L('fetch! '+u+' '+e);throw e;});if(!r.ok)L('fetch status '+r.status+' '+u);if(u.includes('versions')||u.includes('/segments/'))L('fetch< '+u.replace(/.*editions\/[^/]+/,''));return r;};new MutationObserver(ms=>{for(const m of ms){for(const n of m.addedNodes)if(n instanceof HTMLElement&&(n.id==='translation-versions'||n.querySelector?.('#translation-versions')))L('pane added');for(const n of m.removedNodes)if(n instanceof HTMLElement&&(n.id==='translation-versions'||n.querySelector?.('#translation-versions')))L('pane removed');if(m.type==='attributes'&&m.target instanceof HTMLElement&&(m.target.classList.contains('version-more')||m.target.classList.contains('version-fresh')||m.target.id==='translation-versions'||m.target.id==='passage-inspector'||m.target.classList.contains('inspector-shell')))L((m.target.className||m.target.id)+' '+m.attributeName+'='+m.target.getAttribute(m.attributeName!));}}).observe(document,{subtree:true,childList:true,attributes:true,attributeFilter:['hidden','disabled','aria-busy','inert','aria-hidden']});});
  test.info().attachments;page.on('close',()=>{});
  const maxDelay=Number(process.env.DELAY??0);if(maxDelay)await page.route('**/api/**',async route=>{await new Promise(r=>setTimeout(r,Math.random()*maxDelay));await route.fallback();});
  try{
  await setup(page);const eid=await page.getByLabel('Translation edition',{exact:true}).inputValue();
  for(let n=0;n<23;n++){const response=await page.request.put(`/api/editions/${eid}/segments/1/draft`,{headers,data:{client_id:'fixture',operation_id:crypto.randomUUID(),expected_sequence:n,expected_parent_revision:1,text:'Checkpoint '+n}});expect(response.ok()).toBe(true);}
  await open(page);let arrived!:()=>void,release!:()=>void;
  const sent=new Promise<void>(resolve=>arrived=resolve),held=new Promise<void>(resolve=>release=resolve);
  await page.route('**/versions?before=*',async route=>{const response=await route.fetch();arrived();await held;await route.fulfill({response});});
  const more=pane(page).getByRole('button',{name:'Older versions',exact:true});
  await more.click();await sent;await expect(more).toBeDisabled();
  // A newer version arrives while the older page is on its way.
  expect((await page.request.put(`/api/editions/${eid}/segments/1/draft`,{headers,data:{client_id:'fixture',operation_id:crypto.randomUUID(),expected_sequence:23,expected_parent_revision:1,text:'Checkpoint 23'}})).ok()).toBe(true);
  const returned=page.waitForResponse(r=>r.url().includes('/versions?before='));release();await returned;await page.unroute('**/versions?before=*');
  await expect(pane(page)).not.toHaveAttribute('aria-busy','true');
  // The pane then shows it on its own, or offers it where you are reading.
  const fresh=pane(page).getByRole('button',{name:/show latest$/});
  await expect.poll(async()=>{if(await fresh.isVisible())await fresh.click();return pane(page).locator('.version-entry',{hasText:'Checkpoint 23'}).count();},{timeout:10000}).toBe(1);
  // Every version can still be paged to, each once.
  for(let page_=0;page_<5&&await more.isVisible();page_++){await more.click();await expect(pane(page)).not.toHaveAttribute('aria-busy','true');}
  await expect(pane(page).locator('.version-entry')).toHaveCount(25);
  expect(new Set(await pane(page).locator('.version-entry').evaluateAll(nodes=>nodes.map(n=>n.getAttribute('data-version')))).size).toBe(25);

  }finally{console.log('TIMELINE\n'+(await page.evaluate(()=>(window as any).__log).catch(()=>['n/a'])).join('\n'));}
});
