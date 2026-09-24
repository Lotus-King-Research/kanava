import {test,expect,type Page} from '@playwright/test';
import {chooseProject} from './navigation_helpers';
const headers={'X-Kanava-Client':'annotation-polish'};
async function open(page:Page){const p=await(await page.request.post('/__test/alignment/project',{headers})).json();await page.goto('/');await chooseProject(page,new RegExp(p.project.title));const eid=await page.getByLabel('Translation edition',{exact:true}).inputValue();return {p,pid:p.project.project_id,eid};}
async function showPair(page:Page,id=1){await page.locator(`.pair-row[data-segment="${id}"]`).hover();await page.locator(`.pair-row[data-segment="${id}"]`).getByRole('button',{name:'Annotations',exact:true}).click();await expect(page.locator('.thread-context')).toHaveText(`Passage ${String(id).padStart(2,'0')}`);}
async function create(page:Page,pid:string,eid:string,body:string,parent_id?:string){const response=await page.request.post(`/api/projects/${pid}/threads`,{headers,data:{operation_id:crypto.randomUUID(),note_id:crypto.randomUUID(),edition_id:eid,segment_id:1,parent_id:parent_id??null,body,assigned_to:'reviewer'}});expect(response.ok()).toBe(true);return response.json();}
async function change(page:Page,pid:string,eid:string,note:any,patch:object){const response=await page.request.patch(`/api/projects/${pid}/threads/${note.annotation_id}`,{headers,data:{operation_id:crypto.randomUUID(),edition_id:eid,expected_revision:note.entity_version,...patch}});expect(response.ok()).toBe(true);return response.json();}

test('background updates honour status filters and edits to existing comments',async({page})=>{
  const {pid,eid}=await open(page);const note=await create(page,pid,eid,'Original question.');const reply=await create(page,pid,eid,'First reply.',note.annotation_id);
  await showPair(page);const card=page.locator('.thread-card');await card.getByRole('button',{name:'Comments',exact:true}).click();await expect(card.locator('.thread-comment')).toContainText('First reply.');
  const draft=card.getByRole('textbox',{name:'Write a comment',exact:true});await draft.fill('My unfinished comment.');
  await change(page,pid,eid,reply,{body:'Reply revised elsewhere.'});
  await expect(card.locator('.thread-comment')).toContainText('Reply revised elsewhere.',{timeout:10000});await expect(draft).toHaveValue('My unfinished comment.');await expect(draft).toBeFocused();
  await page.getByRole('button',{name:'Filter notes',exact:true}).click();await page.getByLabel('Annotation status filter',{exact:true}).selectOption('open');
  await expect(card).toHaveCount(1);await change(page,pid,eid,note,{state:'completed'});
  await expect(card).toHaveCount(0,{timeout:10000});await expect(page.locator('.thread-summary')).toHaveText('0 threads');
});

test('background polling preserves older thread pages and comment-page position',async({page})=>{
  const {pid,eid}=await open(page);const posts:any[]=[];for(let i=0;i<25;i++)posts.push(await create(page,pid,eid,`Question ${String(i).padStart(2,'0')}.`));
  for(let i=0;i<35;i++)await create(page,pid,eid,`Comment ${String(i).padStart(2,'0')}.`,posts[0].annotation_id);
  await showPair(page);await expect(page.locator('.thread-card')).toHaveCount(20);await page.getByRole('button',{name:'More threads',exact:true}).click();await expect(page.locator('.thread-card')).toHaveCount(25);
  const card=page.locator(`[data-note="${posts[0].annotation_id}"]`);await card.getByRole('button',{name:'Comments',exact:true}).click();await expect(card.locator('.thread-comment')).toHaveCount(30);await card.getByRole('button',{name:'More comments',exact:true}).click();await expect(card.locator('.thread-comment')).toHaveCount(35);
  await create(page,pid,eid,'The next comment.',posts[0].annotation_id);
  await expect(card.locator('.thread-comment')).toHaveCount(36,{timeout:15000});await expect(page.locator('.thread-card')).toHaveCount(25);
  expect(await page.locator('.thread-card>.thread-post-body p').allTextContents()).toEqual(posts.map(p=>p.body).reverse());
});

test('composition is preserved when closing notes and Ready shortcuts cannot submit a note',async({page})=>{
  const {pid,eid}=await open(page);await showPair(page);const text=page.getByRole('textbox',{name:'Write an annotation',exact:true});
  await text.fill('Still drafting.');await text.press('ControlOrMeta+Alt+Enter');
  expect((await(await page.request.get(`/api/projects/${pid}/threads?edition_id=${eid}`)).json()).total).toBe(0);
  await text.evaluate(node=>{node.dispatchEvent(new CompositionEvent('compositionstart',{bubbles:true}));(node as HTMLTextAreaElement).value='བོ';node.dispatchEvent(new InputEvent('input',{bubbles:true,isComposing:true}));});
  await page.locator('.inspector-header').getByRole('button',{name:'Close',exact:true}).click();await expect(text).toBeVisible();
  await text.evaluate(node=>{(node as HTMLTextAreaElement).value='བོད་';node.dispatchEvent(new CompositionEvent('compositionend',{bubbles:true}));});
  await expect(page.locator('.inspector')).toBeHidden();await showPair(page);await expect(text).toHaveValue('བོད་');
});

test('a lost original-post edit response is replayed once after reload',async({page})=>{
  const {pid,eid}=await open(page);const note=await create(page,pid,eid,'Original wording.');await showPair(page);
  const card=page.locator('.thread-card');await card.getByRole('button',{name:'Edit original post',exact:true}).click();const text=card.getByRole('textbox',{name:'Edit post',exact:true});
  let first=true;const identities:string[]=[];
  await page.route(`**/api/projects/${pid}/threads/${note.annotation_id}`,async route=>{if(route.request().method()!=='PATCH')return route.continue();identities.push(route.request().postDataJSON().operation_id);const response=await route.fetch();if(first){first=false;await route.abort();}else await route.fulfill({response});});
  await text.fill('Changed once.');await card.getByRole('button',{name:'Save edited post',exact:true}).click();await expect(card.locator('.thread-compose-status')).toContainText('unconfirmed');
  await page.reload();await showPair(page);await card.getByRole('button',{name:'Edit original post',exact:true}).click();await expect(text).toHaveValue('Changed once.');
  await card.getByRole('button',{name:'Save edited post',exact:true}).click();await expect(text).toHaveCount(0);expect(identities).toHaveLength(2);expect(identities[1]).toBe(identities[0]);
  const history=await(await page.request.get(`/api/projects/${pid}/editorial/${note.annotation_id}/history`)).json();expect(history.entries).toHaveLength(2);
});

test('AI completion never overwrites typing whose draft save is still in flight',async({page})=>{
  const {pid,eid}=await open(page);const note=await create(page,pid,eid,'Improve the wording.');await showPair(page);await page.locator('.thread-card').getByRole('button',{name:'Assign to Translator · AI',exact:true}).click();await expect(page.locator('.thread-job')).toContainText('queued');
  let release!:()=>void,arrived!:()=>void;const held=new Promise<void>(r=>release=r),sent=new Promise<void>(r=>arrived=r);
  await page.route(`**/api/editions/${eid}/segments/1/draft`,async route=>{if(route.request().method()!=='PUT')return route.continue();arrived();await held;await route.continue();});
  const target=page.getByRole('textbox',{name:'Translation passage 1',exact:true});await target.fill('Human typing must survive.');await sent;
  await page.request.post('/__test/annotations/run',{headers});release();await expect(target).toHaveText('Human typing must survive.');
  await expect(page.locator('.pair-row[data-segment="1"] .save-status')).toContainText('conflict');
  const state=await(await page.request.get(`/api/editions/${eid}/segments/1`)).json();expect(state.draft.text).toBe('Written Tibetan.');expect(state.draft.origin).toBe('ai_annotation');
  expect((await(await page.request.get(`/api/projects/${pid}/threads/${note.annotation_id}/comments`)).json()).entries).toHaveLength(1);
});

test('opening an anchored note from another edition follows the same pair thread',async({page})=>{
  const {pid,eid,p}=await open(page);const other=p.editions.find((e:any)=>e.translation_edition_id!==eid).translation_edition_id;await create(page,pid,other,'Belongs to the other edition.');
  await page.getByRole('button',{name:'Notes',exact:true}).click();await expect(page.locator('.thread-card')).toHaveCount(1);
  await page.locator('.thread-card').getByRole('button',{name:'Passage 01',exact:true}).click();await expect(page.getByLabel('Translation edition',{exact:true})).toHaveValue(other);await expect(page.locator('.thread-context')).toHaveText('Passage 01');await expect(page.locator('.thread-card')).toContainText('Belongs to the other edition.');
  await page.locator('.thread-pane > .thread-composer').getByRole('button',{name:'Assign to Reviewer',exact:true}).click();await page.getByRole('textbox',{name:'Write an annotation',exact:true}).fill('Continue in the destination pair.');await page.getByRole('button',{name:'Post annotation',exact:true}).click();await expect(page.locator('.thread-card')).toHaveCount(2);
});
