import {test,expect,type Page,type Locator} from '@playwright/test';
import {chooseProject, menuCommand} from './navigation_helpers';
const headers={'X-Kanava-Client':'assignment-test'};
const roles=(root:Locator)=>({ai:root.getByRole('button',{name:'Assign to Translator · AI',exact:true}),human:root.getByRole('button',{name:'Assign to Reviewer',exact:true})});
// The passage conversation's new thread, and the project notes' composer, which keeps the classic assignment icons.
const pane=(page:Page)=>page.locator('#passage-inspector .conversation');
const start=(page:Page)=>pane(page).locator('.conv-start');
const notesComposer=(page:Page)=>page.getByRole('region', {name: 'Notes', exact: true}).locator('.thread-pane > .thread-composer');
async function annotations(page:Page){await page.locator('.pair-row[data-segment="1"]').hover();await page.locator('.pair-row[data-segment="1"]').getByRole('button',{name:'Annotations',exact:true}).click();await expect(start(page)).toBeVisible();}
async function open(page:Page){
  const project=await(await page.request.post('/__test/alignment/project',{headers})).json();
  await page.goto('/');await chooseProject(page,new RegExp(project.project.title));await annotations(page);
  return {pid:project.project.project_id,eid:await page.getByLabel('Translation edition',{exact:true}).inputValue()};
}
async function submit(page:Page,body:string,send='Add note'){await start(page).getByRole('textbox',{name:'Start a new thread',exact:true}).fill(body);await start(page).getByRole('button',{name:send,exact:true}).click();const card=pane(page).locator('.conv-thread[data-status]');await expect(card).toHaveCount(1);return card;}
async function unassigned(root:Locator){const {ai,human}=roles(root);await expect(ai).toHaveAttribute('aria-pressed','false');await expect(human).toHaveAttribute('aria-pressed','false');}

test('a new thread asks no one until you ask the translator, and the project notes keep their Translator default',async({page})=>{
  const {pid,eid}=await open(page);const ask=start(page).getByRole('button',{name:'Ask the translator',exact:true});
  await start(page).getByRole('textbox',{name:'Start a new thread',exact:true}).focus();
  await expect(ask).toHaveAttribute('aria-pressed','false');await expect(start(page).getByRole('button',{name:'Add note',exact:true})).toBeVisible();
  await ask.click();await expect(ask).toHaveAttribute('aria-pressed','true');await expect(start(page).getByRole('button',{name:'Send',exact:true})).toBeVisible();
  await expect(start(page).getByText('The translator replies here, and any change it makes is saved as a draft.',{exact:true})).toBeVisible();
  // The choice is kept on this device with the unsent thread.
  await page.reload();await annotations(page);await expect(ask).toHaveAttribute('aria-pressed','true');await ask.click();await expect(ask).toHaveAttribute('aria-pressed','false');
  const card=await submit(page,'A note for review.');await expect(card).toHaveAttribute('data-assigned','reviewer');
  const data=await(await page.request.get(`/api/projects/${pid}/threads?edition_id=${eid}`)).json();expect(data.entries[0].task).toBeNull();
  // The project notes' composer defaults to Translator and either assignment can toggle off.
  await menuCommand(page, 'Notes');const {ai,human}=roles(notesComposer(page));
  await expect(ai).toHaveAttribute('aria-pressed','true');await expect(human).toHaveAttribute('aria-pressed','false');
  await expect(ai).toHaveAttribute('data-tooltip','Unassign Translator · AI');await ai.hover();await expect(page.getByRole('tooltip')).toHaveText('Unassign Translator · AI');
  await ai.click();await unassigned(notesComposer(page));await expect(notesComposer(page)).toContainText('Unassigned');
  await human.click();await expect(human).toHaveAttribute('aria-pressed','true');await expect(ai).toHaveAttribute('aria-pressed','false');
  await expect(human).toHaveAttribute('data-tooltip','Unassign Reviewer');await human.click();await unassigned(notesComposer(page));
  await expect(page.getByRole('region', {name: 'Notes', exact: true}).locator('.thread-assignment')).toHaveText('Reviewer');
});

test('saved assignments change without editing the post, and Unassign cancels pending translator work',async({page})=>{
  const {pid,eid}=await open(page);const card=await submit(page,'Assignment may change without editing this post.');
  const ask=card.getByRole('button',{name:'Ask the translator',exact:true}),more=card.getByRole('button',{name:'More',exact:true});
  await expect(ask).toHaveAttribute('aria-pressed','false');
  await more.click();await card.getByRole('button',{name:'Unassign',exact:true}).click();await expect(card).toHaveAttribute('data-assigned','unassigned');
  await ask.click();await expect(card).toHaveAttribute('data-assigned','translator');await expect(ask).toHaveAttribute('aria-pressed','true');
  await expect(card.locator('.conv-state')).toHaveText('Translator writing…');
  await card.getByRole('button',{name:'Unassign',exact:true}).click();await expect(card).toHaveAttribute('data-assigned','unassigned');await expect(ask).toHaveAttribute('aria-pressed','false');
  const data=await(await page.request.get(`/api/projects/${pid}/threads?edition_id=${eid}`)).json();expect(data.entries[0].task.state).toBe('cancelled');expect(data.entries[0].state).toBe('open');
  await card.getByRole('button',{name:'Post history',exact:true}).click();const history=page.getByRole('dialog',{name:'Post revision history',exact:true});
  await expect(history.locator('.thread-card')).toHaveCount(4);await expect(history.locator('.thread-card').first()).toContainText('Unassigned');
  await history.getByRole('button',{name:'Close',exact:true}).click();await page.reload();await annotations(page);
  await expect(pane(page).locator('.conv-thread[data-status]')).toHaveAttribute('data-assigned','unassigned');
});

test('asking the translator queues once and keyboard withdrawal survives comments',async({page})=>{
  const {pid,eid}=await open(page);await start(page).getByRole('textbox',{name:'Start a new thread',exact:true}).focus();await start(page).getByRole('button',{name:'Ask the translator',exact:true}).click();
  const card=await submit(page,'Ask the translator about this passage.','Send');await expect(card).toHaveAttribute('data-assigned','translator');
  const ask=card.getByRole('button',{name:'Ask the translator',exact:true});await ask.focus();await ask.press('Space');await expect(card).toHaveAttribute('data-assigned','reviewer');
  await card.getByRole('textbox',{name:'Reply in this thread',exact:true}).fill('This comment does not assign anyone.');
  await card.getByRole('button',{name:'Reply',exact:true}).click();await expect(card.locator('.conv-message')).toHaveCount(2);await expect(card).toHaveAttribute('data-assigned','reviewer');
  const data=await(await page.request.get(`/api/projects/${pid}/threads?edition_id=${eid}`)).json();expect(data.entries[0].task.state).toBe('cancelled');
  expect(data.entries[0].assigned_to).toBe('reviewer');expect(data.entries[0].actor).toBe('local-user');
});
