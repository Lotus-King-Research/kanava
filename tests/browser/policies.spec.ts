import {legacyGlossary} from './navigation_helpers';
import {chooseProject} from './navigation_helpers';
import {test, expect, type Page} from '@playwright/test';
const headers = {'X-Kanava-Client': 'policy-management-fixture'};
async function open(page: Page) {
  const project = await (await page.request.post('/__test/alignment/project', {headers})).json();
  await page.goto('/');await chooseProject(page, new RegExp(project.project.title));
  await expect(page.getByRole('textbox', {name: 'Translation passage 1', exact: true})).toBeVisible();
  const eid = await page.getByLabel('Translation edition', {exact: true}).inputValue();
  await page.getByRole('button', {name: 'Guidelines', exact: true}).click();
  await expect(page.getByRole('textbox', {name: 'Style and voice', exact: true})).toBeVisible();
  return {project, eid};
}
async function save(page: Page, revision: number) {
  await page.getByRole('button', {name: 'Save policy revision', exact: true}).click();
  await expect(page.locator('.policy-save-status')).toHaveText(`Saved revision ${revision}`);
}

test('policy editing recovers across panel switches and reload, with terms, references and edition copies', async ({page}) => {
  const {eid} = await open(page);
  await page.getByLabel('Collection name', {exact: true}).fill('Working terminology');
  await page.getByRole('textbox', {name: 'Style and voice', exact: true}).fill('Use plain, precise English.');
  await page.getByRole('button', {name: 'Glossary', exact: true}).click();await legacyGlossary(page);
  await page.getByRole('button', {name: '+ Add term', exact: true}).click();
  await page.getByLabel('Tibetan term', {exact: true}).fill('བོད་');await page.getByLabel('Preferred translation', {exact: true}).fill('Tibetan');
  await page.getByLabel('Target language', {exact: true}).fill('en');
  await page.getByLabel('Aliases', {exact: true}).fill('bod');
  await page.getByRole('button', {name: 'Add reference', exact: true}).click();await page.getByLabel('Reference title', {exact: true}).fill('Terminology note');
  await page.getByLabel('Referenced passage', {exact: true}).fill('An exact supplied quotation.');
  await page.reload();await page.getByRole('button', {name: 'Glossary', exact: true}).click();await legacyGlossary(page);
  await page.locator('.glossary-entry summary').click();await expect(page.getByLabel('Aliases', {exact: true})).toHaveValue('bod');
  await expect(page.getByLabel('Referenced passage', {exact: true})).toHaveText('An exact supplied quotation.');await save(page, 1);
  await page.getByRole('button', {name: 'Guidelines', exact: true}).click();await expect(page.getByRole('textbox', {name: 'Style and voice', exact: true})).toHaveText('Use plain, precise English.');
  await page.getByRole('button', {name: 'Duplicate collection', exact: true}).click();await page.getByLabel('Collection scope', {exact: true}).selectOption('edition');await save(page, 1);
  const policies = await (await page.request.get('/api/policies')).json();const copy = policies.find((p: any) => p.name === 'Working terminology copy' && p.scope_id === eid);
  expect(copy.entries[0].references[0].passage).toBe('An exact supplied quotation.');expect(copy.guidelines.style).toBe('Use plain, precise English.');
  await page.getByRole('button', {name: 'Used by', exact: true}).click();await expect(page.getByRole('dialog', {name: 'Collection usage', exact: true})).toContainText('Readable translation');
});

test('history compares complete retained policies, restores as a new revision and rejects a stale restore', async ({page}) => {
  await open(page);const style = page.getByRole('textbox', {name: 'Style and voice', exact: true});await style.fill('First style.');await save(page, 1);
  await style.fill('Second style.');await save(page, 2);
  await page.getByRole('button', {name: 'Revision history', exact: true}).click();const history = page.getByRole('dialog', {name: 'Collection revision history', exact: true});
  await history.getByRole('button', {name: /^Revision 1 ·/}).click();await expect(history).toContainText('First style.');await expect(history).toContainText('Second style.');
  await history.getByRole('button', {name: 'Restore as new revision', exact: true}).click();await expect(style).toHaveText('First style.');await expect(page.locator('.policy-save-status')).toHaveText('Saved revision 3');
  const policyId = await page.getByLabel('Collection', {exact: true}).inputValue();
  await page.getByRole('button', {name: 'Revision history', exact: true}).click();await history.getByRole('button', {name: /^Revision 2 ·/}).click();
  const p = (await (await page.request.get(`/api/policies/${policyId}/revisions/3`)).json()).policy;
  await page.request.put(`/api/policies/${policyId}`, {headers: {...headers, 'X-Operation-Id': crypto.randomUUID()}, data: {name: p.name, scope: p.scope, scope_id: p.scope_id, expected_revision: 3, entries: p.entries, guidelines: {...p.guidelines, style: 'Another window.'}, active: true}});
  await history.getByRole('button', {name: 'Restore as new revision', exact: true}).click();await expect(page.getByText('This item changed since it was opened.', {exact: true})).toBeVisible();
  expect((await (await page.request.get(`/api/policies/${policyId}/revisions/4`)).json()).policy.guidelines.style).toBe('Another window.');
  await page.screenshot({path: 'test-results/policy-history.png'});
});

test('shared collection selection distinguishes all, none and selected and survives reload', async ({page}) => {
  const {project, eid} = await open(page);const policyId = 'shared-' + crypto.randomUUID();
  expect((await page.request.put(`/api/policies/${policyId}`, {headers: {...headers, 'X-Operation-Id': crypto.randomUUID()}, data: {name: policyId, scope: 'global'}})).ok()).toBeTruthy();
  await page.getByRole('button', {name: 'Glossary', exact: true}).click();await legacyGlossary(page);await page.getByText('Shared glossary collections for this project', {exact: true}).click();
  await page.getByLabel('Shared collection selection', {exact: true}).selectOption('selected');await page.getByLabel(policyId, {exact: true}).uncheck();
  await page.getByRole('button', {name: 'Apply shared collections', exact: true}).click();
  await expect.poll(async () => (await (await page.request.get(`/api/editions/${eid}/policy-context`)).json()).selection).not.toContain(policyId);
  await page.reload();await page.getByRole('button', {name: 'Glossary', exact: true}).click();await legacyGlossary(page);await page.getByText('Shared glossary collections for this project', {exact: true}).click();
  await expect(page.getByLabel('Shared collection selection', {exact: true})).toHaveValue('selected');await page.getByLabel(policyId, {exact: true}).check();
  await page.getByRole('button', {name: 'Apply shared collections', exact: true}).click();
  await expect.poll(async () => (await (await page.request.get(`/api/policies/${policyId}/usage`)).json()).editions.filter((e: any) => e.project_id === project.project.project_id).length).toBe(2);
  await page.getByText('Shared glossary collections for this project', {exact: true}).click();await page.getByLabel('Shared collection selection', {exact: true}).selectOption('all');
  await page.getByRole('button', {name: 'Apply shared collections', exact: true}).click();
  await expect.poll(async () => (await (await page.request.get(`/api/editions/${eid}/policy-context`)).json()).selection).toBeNull();
});

test('a delayed policy save cannot replace another panel or edition', async ({page}) => {
  const {project, eid: current} = await open(page);await page.getByRole('textbox', {name: 'Style and voice', exact: true}).fill('The original edition policy.');
  let release!: () => void;const held = new Promise<void>(resolve => {release = resolve;});let received!: () => void;const sent = new Promise<void>(resolve => {received = resolve;});
  await page.route('**/api/policy-drafts/*/apply', async route => {const response = await route.fetch();received();await held;await route.fulfill({response});});
  await page.getByRole('button', {name: 'Save policy revision', exact: true}).click();await sent;
  const other = project.editions.find((e: any) => e.translation_edition_id !== current).translation_edition_id;
  // Leave Guidelines while the save is in flight, then move to another edition's passage notes.
  await page.getByRole('button', {name: 'Close guidelines', exact: true}).click();release();
  await expect(page.getByText('Policy revision saved.', {exact: true})).toBeVisible();await expect(page.locator('.fullscreen-view')).toHaveCount(0);
  await page.getByLabel('Translation edition', {exact: true}).selectOption(other);const row = page.locator('[data-segment="1"]');await row.hover();await row.getByRole('button', {name: 'Annotations', exact: true}).click();
  await expect(page.getByRole('tab', {name: /^Notes/})).toHaveAttribute('aria-selected', 'true');await expect(page.locator('.policy-pane')).toHaveCount(0);
});


test('a delayed policy load stays out of the panel opened afterwards', async ({page}) => {
  await open(page);await page.getByRole('button', {name: 'Close guidelines', exact: true}).click();
  let release!: () => void;const held = new Promise<void>(resolve => {release = resolve;});let received!: () => void;const sent = new Promise<void>(resolve => {received = resolve;});
  await page.route('**/api/projects/*/glossary?edition_id=*', async route => {const response = await route.fetch();received();await held;await route.fulfill({response});});
  // Leave the Glossary view while it is still loading, for a passage's notes.
  await page.getByRole('button', {name: 'Glossary', exact: true}).click();await sent;await page.keyboard.press('Escape');await expect(page.locator('.fullscreen-view')).toHaveCount(0);
  const row = page.locator('[data-segment="1"]');await row.hover();await row.getByRole('button', {name: 'Annotations', exact: true}).click();
  const delivered = page.waitForResponse(r => r.url().includes('/glossary?edition_id='));release();await delivered;await expect(page.locator('.policy-pane')).toHaveCount(0);await expect(page.getByRole('tab', {name: /^Notes/})).toHaveAttribute('aria-selected', 'true');
});

test('a stale policy save retains the local draft for comparison and recovery', async ({page}) => {
  await open(page);const style = page.getByRole('textbox', {name: 'Style and voice', exact: true});await style.fill('Accepted initial policy.');await save(page, 1);
  const policyId = await page.getByLabel('Collection', {exact: true}).inputValue();const p = (await (await page.request.get(`/api/policies/${policyId}/revisions/1`)).json()).policy;
  await style.fill('My uncommitted policy.');
  await page.request.put(`/api/policies/${policyId}`, {headers: {...headers, 'X-Operation-Id': crypto.randomUUID()}, data: {name: p.name, scope: p.scope, scope_id: p.scope_id, expected_revision: 1, entries: p.entries, guidelines: {...p.guidelines, style: 'Another window policy.'}, active: true}});
  await page.getByRole('button', {name: 'Save policy revision', exact: true}).click();await expect(page.getByText('This item changed since it was opened.', {exact: true})).toBeVisible();await expect(style).toHaveText('My uncommitted policy.');
  await page.reload();await page.getByRole('button', {name: 'Guidelines', exact: true}).click();await expect(style).toHaveText('My uncommitted policy.');
  await page.getByRole('button', {name: 'Discard unsaved changes', exact: true}).click();await expect(style).toHaveText('Another window policy.');
});


test('a lost policy-save acknowledgement replays the same operation after reload', async ({page}) => {
  await open(page);await page.getByRole('textbox', {name: 'Style and voice', exact: true}).fill('Recover the committed policy.');
  let policyId = '';await page.route('**/api/policy-drafts/*/apply', async route => {const response = await route.fetch();policyId = (await response.json()).policy.policy_id;await route.abort('failed');});
  await page.getByRole('button', {name: 'Save policy revision', exact: true}).click();await expect(page.getByText('Failed to fetch', {exact: true})).toBeVisible();await page.unroute('**/api/policy-drafts/*/apply');
  await page.reload();await page.getByRole('button', {name: 'Guidelines', exact: true}).click();await expect(page.getByRole('textbox', {name: 'Style and voice', exact: true})).toHaveText('Recover the committed policy.');await save(page, 1);
  expect((await (await page.request.get(`/api/policies/${policyId}/history`)).json()).items).toHaveLength(1);
});

test('policy recovery remains independent in two browser windows', async ({page, context}) => {
  const {project} = await open(page);await page.getByRole('textbox', {name: 'Style and voice', exact: true}).fill('Saved starting policy.');await save(page, 1);
  const policyId = await page.getByLabel('Collection', {exact: true}).inputValue();const second = await context.newPage();
  try {
    await second.goto('/');await chooseProject(second, new RegExp(project.project.title));await second.getByRole('button', {name: 'Guidelines', exact: true}).click();await second.getByLabel('Collection', {exact: true}).selectOption(policyId);
    await second.getByRole('textbox', {name: 'Style and voice', exact: true}).fill('Second window unsaved policy.');
    await page.getByRole('textbox', {name: 'Style and voice', exact: true}).fill('First window accepted policy.');await save(page, 2);
    await second.reload();await second.getByRole('button', {name: 'Guidelines', exact: true}).click();await expect(second.getByRole('textbox', {name: 'Style and voice', exact: true})).toHaveText('Second window unsaved policy.');
    await second.getByRole('button', {name: 'Save policy revision', exact: true}).click();await expect(second.getByText('This item changed since it was opened.', {exact: true})).toBeVisible();
  } finally {await second.close();}
});
