import {test,expect,type Page} from '@playwright/test';
import {chooseProject} from './navigation_helpers';
const headers={'X-Kanava-Client':'glossary-pane-test'};
async function open(page:Page){
  const p=await(await page.request.post('/__test/alignment/project',{headers})).json();
  const id='glossary-'+crypto.randomUUID();
  await page.request.put(`/api/policies/${id}`,{headers:{...headers,'X-Operation-Id':crypto.randomUUID()},data:{name:'Project words',scope:'project',scope_id:p.project.project_id,expected_revision:0,entries:[],guidelines:{},active:true}});
  await page.goto('/');await chooseProject(page,new RegExp(p.project.title));
  await page.getByRole('button',{name:'Glossary',exact:true}).click();
  await expect(page.getByLabel('Glossary collection',{exact:true})).toHaveValue(id);
  return {p,id};
}
const pane=(page:Page)=>page.locator('.glossary-pane');

test('glossary is consistent and collection-first; help replaces only the pane content',async({page})=>{
  await open(page);await expect(page.locator('.fullscreen-view .pane-header .pane-title')).toHaveText('Glossary');
  await expect(pane(page).getByLabel('Tibetan',{exact:true})).toBeVisible();await expect(pane(page).getByLabel('English',{exact:true})).toBeVisible();
  await expect(pane(page).getByLabel('Meaning and scope',{exact:true})).toBeHidden();
  await expect(pane(page).getByRole('button',{name:'Edit collection',exact:true})).toBeVisible();
  await expect(pane(page).locator('.policy-editor')).toHaveCount(0);
  await page.getByRole('button',{name:'About Glossary',exact:true}).click();
  await expect(pane(page).locator('.glossary-help')).toBeVisible();await expect(pane(page).locator('.glossary-content')).toBeHidden();
  await expect(pane(page)).toContainText('Choose once for the project');await expect(pane(page)).toContainText('Padma is reference material');
  await pane(page).getByRole('button',{name:'Back to glossary',exact:true}).click();await expect(pane(page).getByLabel('Tibetan',{exact:true})).toBeVisible();
});

test('quick entry saves one word and optional fields; search opens that exact table row',async({page})=>{
  const {id}=await open(page);
  await pane(page).getByLabel('Tibetan',{exact:true}).fill('ཀ་དག་');await pane(page).getByLabel('English',{exact:true}).fill('Primordial purity');
  await pane(page).getByRole('button',{name:'More word details',exact:true}).click();await pane(page).getByLabel('Meaning and scope',{exact:true}).fill('Exact é notes.');
  await pane(page).getByRole('button',{name:'Add word',exact:true}).click();await expect(pane(page).locator('.glossary-quick-status')).toHaveText('Word added · saved');
  const data=await(await page.request.get(`/api/policies/${id}/table`)).json();expect(data.rows).toHaveLength(1);expect(data.rows[0].cells.slice(0,3)).toEqual(['ཀ་དག་','Primordial purity','Exact é notes.']);
  await pane(page).getByRole('searchbox',{name:'Search glossary words',exact:true}).fill('PURITY');await expect(pane(page).locator('.glossary-word')).toHaveCount(1);
  await pane(page).getByRole('button',{name:'Edit word in table',exact:true}).click();await expect(page.getByRole('textbox',{name:'Tibetan row 1',exact:true})).toBeFocused();
  // The table closes to the Glossary, and Esc from there to the text.
  await page.getByRole('button',{name:'Close glossary table',exact:true}).click();await expect(page.locator('.glossary-table-workspace')).toHaveCount(0);await expect(page.locator('.fullscreen-view[data-view=glossary]')).toBeVisible();
  await page.keyboard.press('Escape');await expect(page.getByRole('textbox',{name:'Translation passage 1',exact:true})).toHaveText('Tibetan text.');
});

test('Padma collections are visible without pretending unavailable files are installed',async({page})=>{
  const {id,p}=await open(page);const menu=page.getByLabel('Glossary collection',{exact:true});
  expect(await menu.locator('option[value^="padma:"]').count()).toBe(21);
  await menu.selectOption('padma:mahavyutpatti');await expect(pane(page).locator('.glossary-collection-state')).toContainText('read-only');
  await expect(pane(page).locator('.glossary-collection-state')).toContainText('not downloaded');
  await expect(pane(page).getByRole('button',{name:'Add word',exact:true})).toHaveCount(0);
  const eid=await page.getByLabel('Translation edition',{exact:true}).inputValue();
  expect((await(await page.request.get(`/api/projects/${p.project.project_id}/glossary?edition_id=${eid}`)).json()).selected_id).toBe(id);
  await menu.selectOption(id);await expect(pane(page).getByRole('button',{name:'Add word',exact:true})).toBeVisible();
});

test('icon tooltip appears only after more than one second and dismisses on activation',async({page})=>{
  await open(page);const info=page.getByRole('button',{name:'About Glossary',exact:true});await info.hover();
  await page.waitForTimeout(850);await expect(page.getByRole('tooltip')).toBeHidden();
  await expect(page.getByRole('tooltip')).toHaveText('About Glossary');await expect(page.getByRole('tooltip')).toBeVisible();
  await info.click();await expect(page.getByRole('tooltip')).toBeHidden();
});

test('an uncertain quick addition replays once and keeps the next word being typed',async({page})=>{
  const {id}=await open(page);let first=true;const operations:string[]=[];
  await page.route(`**/api/policies/${id}/table`,async route=>{
    if(route.request().method()!=='PATCH')return route.continue();operations.push(route.request().postDataJSON().operation_id);
    const response=await route.fetch();if(first){first=false;return route.abort('failed');}await route.fulfill({response});
  });
  await pane(page).getByLabel('Tibetan',{exact:true}).fill('ཆོས་');await pane(page).getByLabel('English',{exact:true}).fill('Dharma');
  await pane(page).getByRole('button',{name:'Add word',exact:true}).click();await expect(pane(page).locator('.glossary-quick-status')).toContainText('Not confirmed');
  await pane(page).getByLabel('English',{exact:true}).fill('A later rendering');await pane(page).getByRole('button',{name:'Add word',exact:true}).click();
  await expect(pane(page).locator('.glossary-quick-status')).toHaveText('Word added · saved');expect(operations[0]).toBe(operations[1]);
  const data=await(await page.request.get(`/api/policies/${id}/table`)).json();expect(data.rows).toHaveLength(1);expect(data.rows[0].cells[1]).toBe('Dharma');
  await expect(pane(page).getByLabel('English',{exact:true})).toHaveValue('A later rendering');
});

test('creating a glossary selects it for the project and all-collection search stays attributed',async({page})=>{
  const {id,p}=await open(page);const keyword="Independent term "+crypto.randomUUID();
  await pane(page).getByRole('button',{name:'New glossary collection',exact:true}).click();
  await page.getByLabel('Glossary name',{exact:true}).fill('Second glossary');await page.getByRole('button',{name:'Create and use',exact:true}).click();
  await expect(page.locator('dialog[open]')).toHaveCount(0);const selected=await page.getByLabel('Glossary collection',{exact:true}).inputValue();expect(selected).not.toBe(id);
  await pane(page).getByLabel('Tibetan',{exact:true}).fill('ཆོས་');await pane(page).getByLabel('English',{exact:true}).fill(keyword);await pane(page).getByRole('button',{name:'Add word',exact:true}).click();
  await expect(pane(page).locator('.glossary-quick-status')).toHaveText('Word added · saved');
  await page.reload();await page.getByRole('button',{name:'Glossary',exact:true}).click();await expect(page.getByLabel('Glossary collection',{exact:true})).toHaveValue(selected);
  let release!:()=>void,arrived!:()=>void;const held=new Promise<void>(r=>release=r),sent=new Promise<void>(r=>arrived=r);
  await page.route('**/api/projects/*/glossary',async route=>{if(route.request().method()!=='PUT')return route.continue();const response=await route.fetch();arrived();await held;await route.fulfill({response});});
  await page.getByLabel('Glossary collection',{exact:true}).selectOption(id);await sent;await pane(page).getByLabel('Glossary search scope',{exact:true}).selectOption('all');
  await pane(page).getByRole('searchbox',{name:'Search glossary words',exact:true}).fill(keyword);release();await expect(pane(page).getByRole('searchbox',{name:'Search glossary words',exact:true})).toHaveValue(keyword);await expect(pane(page).locator('.glossary-word')).toHaveCount(1);await expect(pane(page).locator('.glossary-word')).toContainText('Second glossary');
  const eid=await page.getByLabel('Translation edition',{exact:true}).inputValue();expect((await(await page.request.get(`/api/projects/${p.project.project_id}/glossary?edition_id=${eid}`)).json()).selected_id).toBe(id);
});

test('recovery link opens actionable recovery and incomplete rows continue safely in the table',async({page})=>{
  const {id,p}=await open(page);const eid=await page.getByLabel('Translation edition',{exact:true}).inputValue();
  await page.request.put('/api/policy-drafts/'+crypto.randomUUID(),{headers:{...headers,'X-Operation-Id':crypto.randomUUID()},data:{client_id:'earlier-window',project_id:p.project.project_id,translation_edition_id:eid,expected_sequence:0,policy:{policy_id:id,name:'Project words',scope:'project',scope_id:p.project.project_id,revision:1,entries:[{entry_id:'unfinished',headword:'',preferred:'',language:'',definition:'Do not lose this note.'}],guidelines:{},active:true}}});
  await page.reload();await page.getByRole('button',{name:'Glossary',exact:true}).click();await pane(page).getByRole('button',{name:/unfinished draft.*Review and recover/}).first().click();
  const modal=page.getByRole('dialog',{name:'Recover policy drafts',exact:true});await expect(modal).toBeVisible();await modal.getByRole('button',{name:/Project words · library draft/}).click();
  await modal.getByRole('button',{name:'Copy draft into this window',exact:true}).click();await expect(modal).toHaveCount(0);
  await page.locator('.glossary-legacy').getByRole('button',{name:'Edit collection',exact:true}).click();
  await expect(page.getByRole('textbox',{name:'Meaning and scope row 1',exact:true})).toHaveValue('Do not lose this note.');
  await page.getByRole('textbox',{name:'Tibetan row 1',exact:true}).fill('ཆོས་');await page.getByRole('textbox',{name:'English row 1',exact:true}).fill('Dharma');
  await expect(page.locator('.glossary-table-status')).toHaveText('All changes saved');
});

test('Enter adds a complete word and rejected input can be corrected without a stuck retry',async({page})=>{
  const {id}=await open(page);let reject=true;const operations:string[]=[];
  await page.route(`**/api/policies/${id}/table`,async route=>{
    if(route.request().method()!=='PATCH')return route.continue();operations.push(route.request().postDataJSON().operation_id);
    if(reject){reject=false;return route.fulfill({status:422,contentType:'application/json',body:JSON.stringify({code:'SCHEMA_INVALID',message:'Correct this word before adding it.'})});}await route.continue();
  });
  const tibetan=pane(page).getByLabel('Tibetan',{exact:true}),english=pane(page).getByLabel('English',{exact:true});
  await tibetan.fill('ཆོས་');await tibetan.press('Enter');await expect(english).toBeFocused();
  await english.fill('First attempt');await english.press('Enter');await expect(pane(page).locator('.glossary-quick-status')).toContainText('Check the fields');
  await english.fill('Corrected rendering');await english.press('Enter');await expect(pane(page).locator('.glossary-quick-status')).toHaveText('Word added · saved');
  expect(operations).toHaveLength(2);expect(operations[0]).not.toBe(operations[1]);
  const table=await(await page.request.get(`/api/policies/${id}/table`)).json();expect(table.rows).toHaveLength(1);expect(table.rows[0].cells[1]).toBe('Corrected rendering');
});

test('duplicating a collection with unfinished rows replays one atomic creation after a lost response',async({page})=>{
  const {id,p:project}=await open(page);
  await page.request.patch(`/api/policies/${id}/table`,{headers:{...headers,'X-Operation-Id':crypto.randomUUID()},data:{operation_id:crypto.randomUUID(),client_id:'fixture',language:'en',patches:[{entry_id:'unfinished',before:null,after:['','','Retained partial row','','','','',''],after_id:null}]}});
  await pane(page).getByRole('button',{name:'Advanced',exact:true}).click();
  await pane(page).getByRole('button',{name:'Duplicate glossary collection',exact:true}).click();
  let first=true;const operations:string[]=[];
  await page.route('**/glossary/collections',async route=>{operations.push(route.request().headers()['x-operation-id']);const response=await route.fetch();if(first){first=false;await route.abort();}else await route.fulfill({response});});
  const modal=page.getByRole('dialog',{name:'Duplicate glossary',exact:true});
  await modal.getByRole('button',{name:'Duplicate and use',exact:true}).click();await expect(modal.getByRole('button',{name:'Duplicate and use',exact:true})).toBeEnabled();
  await modal.getByRole('button',{name:'Duplicate and use',exact:true}).click();await expect(modal).toHaveCount(0);
  expect(operations).toHaveLength(2);expect(operations[0]).toBe(operations[1]);
  const destination=await page.getByLabel('Glossary collection',{exact:true}).inputValue();expect(destination).not.toBe(id);
  const copy=await(await page.request.get(`/api/policies/${destination}/table`)).json();expect(copy.rows).toHaveLength(1);expect(copy.rows[0].cells[2]).toBe('Retained partial row');
  const policies=await(await page.request.get('/api/policies?summary=true')).json();expect(policies.filter((p:{name:string;scope_id:string})=>p.name==='Project words copy'&&p.scope_id===project.project.project_id)).toHaveLength(1);
});

test('collection actions wait for selection saving before opening the table',async({page})=>{
  const {id}=await open(page);let arrived!:()=>void,release!:()=>void;
  const sent=new Promise<void>(resolve=>arrived=resolve),held=new Promise<void>(resolve=>release=resolve);
  await page.route('**/api/projects/*/glossary',async route=>{
    if(route.request().method()!=='PUT')return route.continue();
    const response=await route.fetch();arrived();await held;await route.fulfill({response});
  });
  try {
    await page.getByLabel('Glossary collection',{exact:true}).selectOption(id);await sent;
    const table=pane(page).getByRole('button',{name:'Edit collection',exact:true});await expect(table).toBeDisabled();
    const click=table.click();release();await click;
    await expect(page.locator('.glossary-table-workspace')).toBeVisible();
  } finally {release();}
});
