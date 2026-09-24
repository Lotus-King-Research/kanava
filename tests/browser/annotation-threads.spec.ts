import {test,expect,type Page} from '@playwright/test';
import {chooseProject} from './navigation_helpers';
const headers={'X-Kanava-Client':'thread-fixture'};
async function open(page:Page){const p=await(await page.request.post('/__test/alignment/project',{headers})).json();await page.goto('/');await chooseProject(page,new RegExp(p.project.title));return p;}
const row=(page:Page,id:number)=>page.locator(`.pair-row[data-segment="${id}"]`);
const pane=(page:Page)=>page.locator('.thread-pane');
async function pair(page:Page,id=1){await row(page,id).hover();await row(page,id).getByRole('button',{name:'Annotations',exact:true}).click();await expect(pane(page).locator('.thread-context')).toHaveText(`Passage ${String(id).padStart(2,'0')}`);}
const projectNotes=(page:Page)=>page.getByRole('dialog',{name:'Notes',exact:true}).locator('.thread-pane');
async function post(page:Page,body:string,scope=pane(page)){const reviewer=scope.locator(':scope > .thread-composer').getByRole('button',{name:'Assign to Reviewer',exact:true});if(await reviewer.getAttribute('aria-pressed')!=='true')await reviewer.click();await scope.getByRole('textbox',{name:'Write an annotation',exact:true}).fill(body);await scope.getByRole('button',{name:'Post annotation',exact:true}).click();await expect(scope.locator('.thread-card').filter({hasText:body})).toBeVisible();}

test('pair annotations and project Notes are two views of the same threads',async({page})=>{
  await open(page);await pair(page);await post(page,'Clarify the first passage.');
  const card=pane(page).locator('.thread-card');await card.getByRole('button',{name:'Comments',exact:true}).click();
  await card.getByRole('textbox',{name:'Write a comment',exact:true}).fill('A reviewer comment.');await card.getByRole('button',{name:'Post comment',exact:true}).click();await expect(card.locator('.thread-comment')).toHaveCount(1);
  await card.getByRole('button',{name:'Reply to comment',exact:true}).click();await card.getByRole('textbox',{name:'Write a comment',exact:true}).fill('A nested reply.');await card.getByRole('button',{name:'Post comment',exact:true}).click();await expect(card.locator('.thread-comment')).toHaveCount(2);
  // The project's notes are a dialog; choosing a thread's passage opens that passage's Notes tab.
  await pane(page).getByRole('button',{name:'All project notes',exact:true}).click();const notes=projectNotes(page);await expect(notes.locator('.thread-context')).toHaveText('Project notes');await expect(notes.locator('.thread-card')).toContainText('Clarify the first passage.');
  await post(page,'Project-wide convention.',notes);await notes.locator('.thread-card').filter({hasText:'Clarify the first passage.'}).getByRole('button',{name:'Passage 01',exact:true}).click();
  await expect(page.getByRole('dialog',{name:'Notes',exact:true})).toHaveCount(0);await expect(page.getByRole('tab',{name:/^Notes/})).toHaveAttribute('aria-selected','true');await expect(pane(page).locator('.thread-context')).toHaveText('Passage 01');
  await pair(page,2);await expect(pane(page).locator('.thread-card')).toHaveCount(0);await pair(page,1);await expect(pane(page).locator('.thread-card')).toHaveCount(1);
  await expect(row(page,1).getByRole('button',{name:'Annotations',exact:true})).toHaveAttribute('data-open','true');
});

test('annotation toggle is reversible and unfinished text survives another row and reload',async({page})=>{
  await open(page);await pair(page);const editor=pane(page).getByRole('textbox',{name:'Write an annotation',exact:true});await editor.fill('Unsent exact é བོད་ draft.');
  await row(page,1).hover();await row(page,1).getByRole('button',{name:'Annotations',exact:true}).click();await expect(page.locator('.inspector')).toBeHidden();
  await pair(page,2);await expect(editor).toHaveValue('');await pair(page,1);await expect(editor).toHaveValue('Unsent exact é བོད་ draft.');
  await page.reload();await pair(page,1);await expect(editor).toHaveValue('Unsent exact é བོད་ draft.');
});

test('open completed and closed remain distinct with a retained closure reason',async({page})=>{
  await open(page);await pair(page);await post(page,'Resolve a wording question.');const card=pane(page).locator('.thread-card');
  await card.getByRole('button',{name:'Complete annotation',exact:true}).click();await expect(card).toHaveAttribute('data-state','completed');
  await card.getByRole('button',{name:'Reopen annotation',exact:true}).click();await expect(card).toHaveAttribute('data-state','open');
  await card.getByRole('button',{name:'Close without completion',exact:true}).click();const modal=page.getByRole('dialog',{name:'Close without completion',exact:true});
  await modal.getByRole('textbox',{name:'Reason for closing',exact:true}).fill('Duplicate of the preceding discussion.');await modal.getByRole('button',{name:'Close annotation',exact:true}).click();
  await expect(modal).toHaveCount(0);await expect(card).toHaveAttribute('data-state','closed');await expect(card.locator('.thread-closure')).toHaveText('Duplicate of the preceding discussion.');
  await page.getByRole('button',{name:'Notes',exact:true}).click();await expect(projectNotes(page).locator('.thread-card')).toHaveAttribute('data-state','closed');
});

test('translator assignments are automatically queued and results join the same discussion',async({page})=>{
  await open(page);await pair(page);await post(page,'Improve this translation.');const card=pane(page).locator('.thread-card');
  await card.getByRole('button',{name:'Assign to Translator · AI',exact:true}).click();await expect(card).toHaveAttribute('data-assigned','translator');await expect(card.locator('.thread-job')).toContainText('queued');
  await page.request.post('/__test/annotations/run',{headers});
  await expect(card).toHaveAttribute('data-state','completed',{timeout:15000});await card.getByRole('button',{name:'Comments',exact:true}).click();
  await expect(card.locator('.thread-comment')).toContainText('Translator · AI');await expect(card.locator('.thread-result')).toContainText('AI draft change');
  await expect(page.getByRole('textbox',{name:'Translation passage 1',exact:true})).toHaveText('Written Tibetan.',{timeout:15000});
  const eid=await page.getByLabel('Translation edition',{exact:true}).inputValue();const state=await(await page.request.get(`/api/editions/${eid}/segments/1`)).json();expect(state.draft.origin).toBe('ai_annotation');expect(state.ready).toBe(false);expect(state.head.revision).toBe(1);
});

test('comment drafts survive background polling and no live assignment is made for reviewer notes',async({page})=>{
  await open(page);await pair(page);await post(page,'Keep this for a reviewer.');const card=pane(page).locator('.thread-card');await card.getByRole('button',{name:'Comments',exact:true}).click();
  const comment=card.getByRole('textbox',{name:'Write a comment',exact:true});await comment.fill('Still composing…');await comment.focus();await page.waitForTimeout(4000);
  await expect(comment).toHaveValue('Still composing…');await expect(comment).toBeFocused();await expect(card.locator('.thread-job')).toBeEmpty();
});

test('lost post acknowledgement replays once and does not discard newer typing',async({page})=>{
  const p=await open(page);await pair(page);const text=pane(page).getByRole('textbox',{name:'Write an annotation',exact:true});
  let first=true,release!:()=>void,arrived!:()=>void;const held=new Promise<void>(r=>release=r),sent=new Promise<void>(r=>arrived=r);const operations:string[]=[];
  await page.route('**/api/projects/*/threads',async route=>{if(route.request().method()!=='POST')return route.continue();operations.push(route.request().postDataJSON().operation_id);const response=await route.fetch();if(first){first=false;arrived();await held;await route.abort();}else await route.fulfill({response});});
  await pane(page).locator(':scope > .thread-composer').getByRole('button',{name:'Assign to Reviewer',exact:true}).click();await text.fill('First posted request.');await pane(page).getByRole('button',{name:'Post annotation',exact:true}).click();await sent;await text.fill('Newer typing remains.');release();
  await expect(pane(page).locator('.thread-compose-status').first()).toContainText('unconfirmed');await pane(page).getByRole('button',{name:'Post annotation',exact:true}).click();
  await expect(pane(page).locator('.thread-card')).toHaveCount(1);await expect(text).toHaveValue('Newer typing remains.');expect(operations).toHaveLength(2);expect(operations[0]).toBe(operations[1]);
  const values=await(await page.request.get(`/api/projects/${p.project.project_id}/annotations`)).json();expect(values.filter((n:{body:string})=>n.body==='First posted request.')).toHaveLength(1);
});

test('a delayed pair-note response cannot reopen a closed pane or change another edition',async({page})=>{
  await open(page);let release!:()=>void,arrived!:()=>void;const held=new Promise<void>(r=>release=r),sent=new Promise<void>(r=>arrived=r);let first=true;
  await page.route('**/api/projects/*/threads?*',async route=>{if(!first)return route.continue();first=false;const response=await route.fetch();arrived();await held;await route.fulfill({response});});
  await row(page,1).hover();await row(page,1).getByRole('button',{name:'Annotations',exact:true}).click();await sent;await row(page,1).hover();await row(page,1).getByRole('button',{name:'Annotations',exact:true}).click();release();
  await expect(page.locator('.inspector')).toBeHidden();await expect(row(page,1).getByRole('button',{name:'Annotations',exact:true})).toHaveAttribute('aria-expanded','false');
  await pair(page,2);await expect(pane(page).locator('.thread-context')).toHaveText('Passage 02');
});

test('filtered notes search includes comments without turning them into duplicate top-level posts',async({page})=>{
  await open(page);await pair(page);await post(page,'Original request.');const card=pane(page).locator('.thread-card');await card.getByRole('button',{name:'Comments',exact:true}).click();
  await card.getByRole('textbox',{name:'Write a comment',exact:true}).fill('Distinctive reply phrase.');await card.getByRole('button',{name:'Post comment',exact:true}).click();await expect(card.locator('.thread-comment')).toHaveCount(1);
  await pane(page).getByRole('button',{name:'Filter notes',exact:true}).click();await pane(page).getByRole('searchbox',{name:'Search annotations',exact:true}).fill('distinctive');
  await expect(pane(page).locator('.thread-card')).toHaveCount(1);await expect(pane(page).locator('.thread-card')).toContainText('Original request.');
});
