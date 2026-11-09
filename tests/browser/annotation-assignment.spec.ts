import {test,expect,type Page,type Locator} from '@playwright/test';
import {chooseProject, menuCommand} from './navigation_helpers';
const headers={'X-Kanava-Client':'assignment-test'};
const roles=(root:Locator)=>({ai:root.getByRole('button',{name:'Assign to Translator · AI',exact:true}),human:root.getByRole('button',{name:'Assign to Reviewer',exact:true})});
const composer=(page:Page)=>page.locator('.thread-pane > .thread-composer');
async function open(page:Page){
  const project=await(await page.request.post('/__test/alignment/project',{headers})).json();
  await page.goto('/');await chooseProject(page,new RegExp(project.project.title));
  await page.locator('.pair-row[data-segment="1"]').hover();await page.locator('.pair-row[data-segment="1"]').getByRole('button',{name:'Annotations',exact:true}).click();
  await expect(composer(page)).toBeVisible();
  return {pid:project.project.project_id,eid:await page.getByLabel('Translation edition',{exact:true}).inputValue()};
}
async function submit(page:Page,body:string){await composer(page).getByRole('textbox',{name:'Write an annotation',exact:true}).fill(body);await composer(page).getByRole('button',{name:'Post note',exact:true}).click();await expect(page.locator('.thread-card')).toHaveCount(1);return page.locator('.thread-card');}
async function unassigned(root:Locator){const {ai,human}=roles(root);await expect(ai).toHaveAttribute('aria-pressed','false');await expect(human).toHaveAttribute('aria-pressed','false');}

test('new composer defaults to Translator and either assignment can toggle off',async({page})=>{
  const {pid,eid}=await open(page);const {ai,human}=roles(composer(page));
  await expect(ai).toHaveAttribute('aria-pressed','true');await expect(human).toHaveAttribute('aria-pressed','false');
  await expect(composer(page).getByText('Translation changes are saved as drafts.',{exact:true})).toBeVisible();
  await expect(ai).toHaveAttribute('data-tooltip','Unassign Translator · AI');await ai.hover();await expect(page.getByRole('tooltip')).toHaveText('Unassign Translator · AI');
  await ai.click();await unassigned(composer(page));await expect(composer(page)).toContainText('Unassigned');
  await human.click();await expect(human).toHaveAttribute('aria-pressed','true');await expect(ai).toHaveAttribute('aria-pressed','false');
  await expect(human).toHaveAttribute('data-tooltip','Unassign Reviewer');await human.click();await unassigned(composer(page));
  await page.reload();await page.locator('.pair-row[data-segment="1"]').hover();await page.locator('.pair-row[data-segment="1"]').getByRole('button',{name:'Annotations',exact:true}).click();await unassigned(composer(page));
  const card=await submit(page,'A deliberately unassigned note.');await expect(card).toHaveAttribute('data-assigned','unassigned');
  const data=await(await page.request.get(`/api/projects/${pid}/threads?edition_id=${eid}`)).json();expect(data.entries[0].task).toBeNull();
  await menuCommand(page, 'Notes');await expect(page.getByRole('dialog',{name:'Notes',exact:true}).locator('.thread-assignment')).toHaveText('Unassigned');
});

test('saved assignments are exclusive toggles and Unassigned cancels pending translator work',async({page})=>{
  const {pid,eid}=await open(page);await roles(composer(page)).human.click();const card=await submit(page,'Assignment may change without editing this post.');
  const {ai,human}=roles(card);await expect(human).toHaveAttribute('aria-pressed','true');
  await human.click();await expect(card).toHaveAttribute('data-assigned','unassigned');await unassigned(card);
  await ai.click();await expect(card).toHaveAttribute('data-assigned','translator');await expect(ai).toHaveAttribute('aria-pressed','true');await expect(human).toHaveAttribute('aria-pressed','false');
  await expect(card.locator('.thread-job')).toContainText('queued');await ai.hover();await expect(page.getByRole('tooltip')).toHaveText('Unassign Translator · AI');await ai.click();await expect(card).toHaveAttribute('data-assigned','unassigned');await unassigned(card);
  const data=await(await page.request.get(`/api/projects/${pid}/threads?edition_id=${eid}`)).json();expect(data.entries[0].task.state).toBe('cancelled');expect(data.entries[0].state).toBe('open');
  await card.getByRole('button',{name:'Post revision history',exact:true}).click();const history=page.getByRole('dialog',{name:'Post revision history',exact:true});
  await expect(history.locator('.thread-card')).toHaveCount(4);await expect(history.locator('.thread-card').first()).toContainText('Unassigned');
  await history.getByRole('button',{name:'Close',exact:true}).click();await page.reload();
  await page.locator('.pair-row[data-segment="1"]').hover();await page.locator('.pair-row[data-segment="1"]').getByRole('button',{name:'Annotations',exact:true}).click();await unassigned(page.locator('.thread-card'));
});

test('default Translator posting queues once and keyboard unassignment survives comments',async({page})=>{
  const {pid,eid}=await open(page);const card=await submit(page,'Default Translator assignment.');await expect(card).toHaveAttribute('data-assigned','translator');
  const ai=roles(card).ai;await ai.focus();await ai.press('Space');await expect(card).toHaveAttribute('data-assigned','unassigned');await unassigned(card);
  await card.getByRole('button',{name:'Comments',exact:true}).click();await card.getByRole('textbox',{name:'Write a comment',exact:true}).fill('This comment does not assign anyone.');
  await card.getByRole('button',{name:'Post comment',exact:true}).click();await expect(card.locator('.thread-comment')).toHaveCount(1);await unassigned(card);
  const data=await(await page.request.get(`/api/projects/${pid}/threads?edition_id=${eid}`)).json();expect(data.entries[0].task.state).toBe('cancelled');
  expect(data.entries[0].assigned_to).toBe('unassigned');expect(data.entries[0].actor).toBe('local-user');
});
