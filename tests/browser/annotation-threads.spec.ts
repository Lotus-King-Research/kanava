import {test,expect,type Page} from '@playwright/test';
import {chooseProject, menuCommand} from './navigation_helpers';
const headers={'X-Kanava-Client':'thread-fixture'};
async function open(page:Page){const p=await(await page.request.post('/__test/alignment/project',{headers})).json();await page.goto('/');await chooseProject(page,new RegExp(p.project.title));return p;}
const row=(page:Page,id:number)=>page.locator(`.pair-row[data-segment="${id}"]`);
// A passage's notes are threads in its Review tab, the passage conversation.
const pane=(page:Page)=>page.locator('#passage-inspector .conversation');
const title=(page:Page)=>page.locator('#passage-inspector .inspector-header .pane-title');
async function pair(page:Page,id=1){await row(page,id).hover();await row(page,id).getByRole('button',{name:'Annotations',exact:true}).click();await expect(title(page)).toHaveText(`Passage ${String(id).padStart(2,'0')}`);await expect(pane(page)).toBeVisible();}
const start=(page:Page)=>pane(page).getByRole('textbox',{name:'Start a new thread',exact:true});
const thread=(page:Page,text:string)=>pane(page).locator('.conv-thread').filter({hasText:text});
async function post(page:Page,body:string){await start(page).fill(body);await pane(page).locator('.conv-start').getByRole('button',{name:'Add note',exact:true}).click();await expect(thread(page,body)).toBeVisible();}
async function reply(card:ReturnType<typeof thread>,body:string){await card.getByRole('textbox',{name:'Reply in this thread',exact:true}).fill(body);await card.getByRole('button',{name:'Reply',exact:true}).click();await expect(card).toContainText(body);}
const projectNotes=(page:Page)=>page.getByRole('region', {name: 'Notes', exact: true}).locator('.thread-pane');
async function postNote(scope:ReturnType<typeof projectNotes>,body:string){const reviewer=scope.locator(':scope > .thread-composer').getByRole('button',{name:'Assign to Reviewer',exact:true});if(await reviewer.getAttribute('aria-pressed')!=='true')await reviewer.click();await scope.getByRole('textbox',{name:'Write an annotation',exact:true}).fill(body);await scope.getByRole('button',{name:'Post note',exact:true}).click();await expect(scope.locator('.thread-card').filter({hasText:body})).toBeVisible();}

test('pair annotations and project Notes are two views of the same threads',async({page})=>{
  await open(page);await pair(page);await post(page,'Clarify the first passage.');
  const card=thread(page,'Clarify the first passage.');await reply(card,'A reviewer comment.');await expect(card.locator('.conv-message')).toHaveCount(2);
  // A message can be answered on its own; the reply says whom it answers.
  const comment=card.locator('.conv-message').nth(1);await comment.hover();await comment.getByRole('button',{name:'Reply to You',exact:true}).click();await expect(card.locator('.conv-replying')).toContainText('Replying to You');
  await reply(card,'A nested reply.');await expect(card.locator('.conv-message')).toHaveCount(3);await expect(card.locator('.conv-message').nth(2)).toContainText('to You');
  // The project's notes are a dialog; choosing a thread's passage opens that passage's conversation.
  await pane(page).getByRole('button',{name:'All project notes',exact:true}).click();const notes=projectNotes(page);await expect(notes.locator('.thread-context')).toHaveText('Project notes');await expect(notes.locator('.thread-card')).toContainText('Clarify the first passage.');
  await postNote(notes,'Project-wide convention.');await notes.locator('.thread-card').filter({hasText:'Clarify the first passage.'}).getByRole('button',{name:'Passage 01',exact:true}).click();
  await expect(page.getByRole('region', {name: 'Notes', exact: true})).toHaveCount(0);await expect(page.getByRole('tab',{name:/^Review/})).toHaveAttribute('aria-selected','true');await expect(title(page)).toHaveText('Passage 01');await expect(thread(page,'Clarify the first passage.')).toBeVisible();
  await pair(page,2);await expect(pane(page).locator('.conv-thread[data-status]')).toHaveCount(0);await pair(page,1);await expect(pane(page).locator('.conv-thread[data-status]')).toHaveCount(1);
  await expect(row(page,1).getByRole('button',{name:'Annotations',exact:true})).toHaveAttribute('data-open','true');
});

test('annotation toggle is reversible and unfinished text survives another row and reload',async({page})=>{
  await open(page);await pair(page);await start(page).fill('Unsent exact é བོད་ draft.');
  await row(page,1).hover();await row(page,1).getByRole('button',{name:'Annotations',exact:true}).click();await expect(page.locator('.inspector')).toBeHidden();
  await pair(page,2);await expect(start(page)).toHaveValue('');await pair(page,1);await expect(start(page)).toHaveValue('Unsent exact é བོད་ draft.');
  await page.reload();await pair(page,1);await expect(start(page)).toHaveValue('Unsent exact é བོད་ draft.');
});

test('open completed and closed remain distinct with a retained closure reason',async({page})=>{
  await open(page);await pair(page);await post(page,'Resolve a wording question.');const card=thread(page,'Resolve a wording question.');
  await card.getByRole('button',{name:'Resolve',exact:true}).click();await expect(card).toHaveAttribute('data-status','completed');await expect(card.locator('.conv-state')).toHaveText('Resolved');
  await card.locator('.conv-thread-line').click();await card.getByRole('button',{name:'Reopen',exact:true}).click();await expect(card).toHaveAttribute('data-status','open');
  await card.getByRole('button',{name:'More',exact:true}).click();await card.getByRole('button',{name:'Close without completing…',exact:true}).click();const modal=page.getByRole('dialog',{name:'Close without completion',exact:true});
  await modal.getByRole('textbox',{name:'Reason for closing',exact:true}).fill('Duplicate of the preceding discussion.');await modal.getByRole('button',{name:'Close annotation',exact:true}).click();
  await expect(modal).toHaveCount(0);await expect(card).toHaveAttribute('data-status','closed');await expect(card.locator('.conv-state')).toHaveText('Closed');
  await card.locator('.conv-thread-line').click();await expect(card).toContainText('Closed: Duplicate of the preceding discussion.');
  await menuCommand(page, 'Notes');await expect(projectNotes(page).locator('.thread-card')).toHaveAttribute('data-state','closed');
});

test('translator assignments are automatically queued and results join the same discussion',async({page})=>{
  await open(page);await pair(page);await post(page,'Improve this translation.');const card=thread(page,'Improve this translation.');
  await card.getByRole('button',{name:'Ask the translator',exact:true}).click();await expect(card).toHaveAttribute('data-assigned','translator');
  await expect(card.locator('.conv-state')).toHaveText('Translator writing…');await expect(card.locator('.conv-writing')).toHaveText('The translator is writing…');
  await page.request.post('/__test/annotations/run',{headers});
  await expect(card).toHaveAttribute('data-status','completed',{timeout:15000});await card.locator('.conv-thread-line').click();
  await expect(card.locator('.conv-message').nth(1)).toContainText('Translator');await expect(card.locator('.conv-message').nth(1)).toContainText('revised the working draft');
  await expect(card.locator('.conv-revision ins')).toContainText('Written');
  await expect(page.getByRole('textbox',{name:'Translation passage 1',exact:true})).toHaveText('Written Tibetan.',{timeout:15000});
  const eid=await page.getByLabel('Translation edition',{exact:true}).inputValue();const state=await(await page.request.get(`/api/editions/${eid}/segments/1`)).json();expect(state.draft.origin).toBe('ai_annotation');expect(state.ready).toBe(false);expect(state.head.revision).toBe(1);
});

test('comment drafts survive background polling and no live assignment is made for reviewer notes',async({page})=>{
  await open(page);await pair(page);await post(page,'Keep this for a reviewer.');const card=thread(page,'Keep this for a reviewer.');
  const comment=card.getByRole('textbox',{name:'Reply in this thread',exact:true});await comment.fill('Still composing…');await comment.focus();await page.waitForTimeout(4000);
  await expect(comment).toHaveValue('Still composing…');await expect(comment).toBeFocused();await expect(card.locator('.conv-writing')).toHaveCount(0);await expect(card).toHaveAttribute('data-assigned','reviewer');
});

test('lost post acknowledgement replays once and does not discard newer typing',async({page})=>{
  const p=await open(page);await pair(page);const text=start(page);const send=pane(page).locator('.conv-start').getByRole('button',{name:'Add note',exact:true});
  let first=true,release!:()=>void,arrived!:()=>void;const held=new Promise<void>(r=>release=r),sent=new Promise<void>(r=>arrived=r);const operations:string[]=[];
  await page.route('**/api/projects/*/threads',async route=>{if(route.request().method()!=='POST')return route.continue();operations.push(route.request().postDataJSON().operation_id);const response=await route.fetch();if(first){first=false;arrived();await held;await route.abort();}else await route.fulfill({response});});
  await text.fill('First posted request.');await send.click();await sent;await text.fill('Newer typing remains.');release();
  await expect(pane(page).locator('.conv-start .thread-compose-status')).toContainText('unconfirmed');await send.click();
  await expect(pane(page).locator('.conv-thread[data-status]')).toHaveCount(1);await expect(text).toHaveValue('Newer typing remains.');expect(operations).toHaveLength(2);expect(operations[0]).toBe(operations[1]);
  const values=await(await page.request.get(`/api/projects/${p.project.project_id}/annotations`)).json();expect(values.filter((n:{body:string})=>n.body==='First posted request.')).toHaveLength(1);
});

test('a delayed pair-note response cannot reopen a closed pane or change another edition',async({page})=>{
  await open(page);let release!:()=>void,arrived!:()=>void;const held=new Promise<void>(r=>release=r),sent=new Promise<void>(r=>arrived=r);let first=true;
  await page.route('**/api/projects/*/threads?*',async route=>{if(!first)return route.continue();first=false;const response=await route.fetch();arrived();await held;await route.fulfill({response});});
  await row(page,1).hover();await row(page,1).getByRole('button',{name:'Annotations',exact:true}).click();await sent;await row(page,1).hover();await row(page,1).getByRole('button',{name:'Annotations',exact:true}).click();release();
  await expect(page.locator('.inspector')).toBeHidden();await expect(row(page,1).getByRole('button',{name:'Annotations',exact:true})).toHaveAttribute('aria-expanded','false');
  await pair(page,2);await expect(title(page)).toHaveText('Passage 02');
});

test('filtered notes search includes comments without turning them into duplicate top-level posts',async({page})=>{
  await open(page);await pair(page);await post(page,'Original request.');await reply(thread(page,'Original request.'),'Distinctive reply phrase.');
  // Searching and filtering live in the project's notes.
  await pane(page).getByRole('button',{name:'All project notes',exact:true}).click();const notes=projectNotes(page);
  await notes.getByRole('button',{name:'Filter notes',exact:true}).click();await notes.getByRole('searchbox',{name:'Search annotations',exact:true}).fill('distinctive');
  await expect(notes.locator('.thread-card')).toHaveCount(1);await expect(notes.locator('.thread-card')).toContainText('Original request.');
});
