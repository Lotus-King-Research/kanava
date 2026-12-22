import {test, expect} from '@playwright/test';
import {chooseProject, goToPassage} from './navigation_helpers';

const headers = {'X-Kanava-Client': 'kanava-local-v1'};

test('Mark Ready in the inspector accepts a first draft and marks it Ready', async ({page}) => {
  const created = await page.request.post('/api/projects', {
    headers: {...headers, 'X-Operation-Id': crypto.randomUUID()},
    data: {title: 'Draft acceptance first draft', text: 'བོད་ཡིག།', auto_process: false}
  });
  expect(created.ok(), await created.text()).toBeTruthy();
  const fixture = await created.json();
  // Segmented without translating: passage 1 has no accepted revision.
  await page.request.post(
    `/__test/reader/segment/${fixture.project.project_id}/${fixture.source_edition.active_text_version_id}`,
    {headers}
  );
  const errors: string[] = [];
  page.on('pageerror', e => errors.push(e.message));
  await page.goto('/');
  await chooseProject(page, 'Draft acceptance first draft');
  await goToPassage(page, 1);
  const passage = page.getByRole('textbox', {name: 'Translation passage 1', exact: true});
  const row = page.locator('.pair-row[data-segment="1"]');
  await row.hover();
  await row.getByRole('button', {name: 'Review', exact: true}).click();
  const inspector = page.locator('#passage-inspector'),
    ready = inspector.locator('.inspector-ready');
  await expect(ready).toBeDisabled();
  // With Review already open the button must follow typing, without waiting for autosave or polling.
  await passage.fill('First draft');
  expect(await ready.isEnabled()).toBe(true);
  await passage.fill('   ');
  expect(await ready.isDisabled()).toBe(true);
  await passage.fill('Tibetan writing.');
  expect(await ready.isEnabled()).toBe(true);
  await expect(inspector.locator('.inspector-sentence')).toHaveText(
    'Mark Ready accepts this draft as its first revision.'
  );
  const writes: string[] = [];
  page.on('request', request => {
    if (request.method() === 'POST' && /\/segments\/1\/(commit|ready)$/.test(request.url()))
      writes.push(request.url().split('/').at(-1)!);
  });
  await expect(ready).toBeEnabled();
  await ready.click();
  const eid = fixture.editions[0].translation_edition_id;
  await expect(page.getByText(/^Passage 1 marked Ready\./)).toBeVisible();
  expect(writes).toEqual(['ready']);
  expect(await page.evaluate(() => performance.getEntriesByName('kanava.ready.save').length)).toBe(1);
  const state = await (await page.request.get(`/api/editions/${eid}/segments/1`)).json();
  expect(state.head.revision).toBe(1);
  expect(state.head.target_text).toBe('Tibetan writing.');
  expect(state.ready).toBe(true);
  expect(errors).toEqual([]);
});

test('On Options, Mark Ready follows the editor (#512)', async ({page}) => {
  const created = await page.request.post('/api/projects', {
    headers: {...headers, 'X-Operation-Id': crypto.randomUUID()},
    data: {title: 'Draft acceptance options', text: 'བོད་ཡིག།', auto_process: false}
  });
  expect(created.ok(), await created.text()).toBeTruthy();
  const fixture = await created.json();
  await page.request.post(
    `/__test/reader/segment/${fixture.project.project_id}/${fixture.source_edition.active_text_version_id}`,
    {headers}
  );
  // A saved draft and no accepted revision.
  const eid = fixture.editions[0].translation_edition_id;
  const saved = await page.request.put(`/api/editions/${eid}/segments/1/draft`, {
    headers,
    data: {
      client_id: crypto.randomUUID(),
      operation_id: crypto.randomUUID(),
      expected_sequence: 0,
      expected_parent_revision: 0,
      text: 'First draft'
    }
  });
  expect(saved.ok(), await saved.text()).toBeTruthy();
  const errors: string[] = [];
  page.on('pageerror', e => errors.push(e.message));
  await page.goto('/');
  await chooseProject(page, 'Draft acceptance options');
  await goToPassage(page, 1);
  const passage = page.getByRole('textbox', {name: 'Translation passage 1', exact: true});
  await expect(passage).toHaveText('First draft');
  const row = page.locator('.pair-row[data-segment="1"]');
  await row.hover();
  await row.getByRole('button', {name: 'Review', exact: true}).click();
  const inspector = page.locator('#passage-inspector'),
    ready = inspector.locator('.inspector-ready');
  await inspector.getByRole('tab', {name: /^Options/}).click();
  await expect(ready).toHaveText('Mark Ready');
  await expect(ready).toBeEnabled();
  // An emptied editor leaves nothing to accept: Mark Ready waits.
  await passage.fill('   ');
  expect(await ready.textContent()).toBe('Mark Ready');
  expect(await ready.isDisabled()).toBe(true);
  await passage.fill('Tibetan writing.');
  expect(await ready.isEnabled()).toBe(true);
  const writes: string[] = [];
  page.on('request', request => {
    if (request.method() === 'POST' && /\/segments\/1\/(commit|ready)$/.test(request.url()))
      writes.push(request.url().split('/').at(-1)!);
  });
  await ready.click();
  await expect(page.getByText(/^Passage 1 marked Ready\./)).toBeVisible();
  expect(writes).toEqual(['ready']);
  const state = await (await page.request.get(`/api/editions/${eid}/segments/1`)).json();
  expect(state.head.target_text).toBe('Tibetan writing.');
  expect(state.ready).toBe(true);
  expect(errors).toEqual([]);
});

test('Ready after accepting never undoes another window marking the new revision Ready', async ({page}) => {
  const created = await page.request.post('/api/projects', {
    headers: {...headers, 'X-Operation-Id': crypto.randomUUID()},
    data: {title: 'Draft acceptance Ready race', text: 'བོད་ཡིག།', auto_process: false}
  });
  expect(created.ok(), await created.text()).toBeTruthy();
  const fixture = await created.json();
  await page.request.post(
    `/__test/reader/segment/${fixture.project.project_id}/${fixture.source_edition.active_text_version_id}`,
    {headers}
  );
  await page.goto('/');
  await chooseProject(page, 'Draft acceptance Ready race');
  await goToPassage(page, 1);
  const passage = page.getByRole('textbox', {name: 'Translation passage 1', exact: true});
  await passage.fill('Tibetan writing.');
  const row = page.locator('.pair-row[data-segment="1"]');
  await expect(row.locator('.save-status')).toHaveAttribute('data-activity', 'saved');
  // Another window marks the accepted revision Ready while the atomic save is answering.
  let eid = '';
  await page.route(/\/segments\/1\/ready$/, async route => {
    const response = await route.fetch();
    eid = /\/editions\/([^/]+)\//.exec(route.request().url())![1];
    const other = await page.request.post(`/api/editions/${eid}/segments/1/ready`, {
      headers: {...headers, 'X-Operation-Id': crypto.randomUUID()},
      data: {revision: 1, acknowledge_findings: true}
    });
    expect(other.ok(), await other.text()).toBeTruthy();
    await route.fulfill({response});
  });
  await row.hover();
  await row.getByRole('button', {name: 'Review', exact: true}).click();
  await page.locator('#passage-inspector .inspector-ready').click();
  await expect(page.getByText(/^Passage 1 marked Ready\./)).toBeVisible();
  await expect(row).toHaveAttribute('data-ready', 'true');
  // No stale Mark Ready is left to undo the other window's mark (#308).
  await expect(row.locator('.ready-action')).toHaveAttribute('aria-label', 'Ready');
  await expect(page.locator('#passage-inspector .inspector-ready')).toHaveText('Reopen review');
  const state = await (await page.request.get(`/api/editions/${eid}/segments/1`)).json();
  expect(state.head.revision).toBe(1);
  expect(state.ready).toBe(true);
});

test('Accept draft accepts an edit as the next revision and leaves Ready alone', async ({page}) => {
  const project = await (await page.request.post('/__test/pairs/project', {headers})).json();
  await page.goto('/');
  await chooseProject(page, new RegExp(project.project.title));
  const passage = page.getByRole('textbox', {name: 'Translation passage 1', exact: true});
  await expect(passage).toBeVisible();
  const eid = await page.getByLabel('Translation edition', {exact: true}).inputValue();
  const row = page.locator('.pair-row[data-segment="1"]');
  await row.hover();
  await row.getByRole('button', {name: 'Review', exact: true}).click();
  const inspector = page.locator('#passage-inspector'),
    accept = inspector.getByRole('button', {name: 'Accept draft', exact: true});
  // An accepted passage has nothing waiting.
  await expect(inspector.locator('.inspector-ready')).toHaveText('Mark Ready');
  await expect(accept).toBeHidden();
  // The link follows typing, as Mark Ready does, and goes when the wording is the accepted one again.
  await passage.fill('Tibetan writing.');
  await expect(accept).toBeVisible();
  await passage.fill('Tibetan text.');
  await expect(accept).toBeHidden();
  await passage.fill('Tibetan writing.');
  await expect(accept).toBeVisible();
  const writes: string[] = [];
  page.on('request', request => {
    if (request.method() === 'POST' && /\/segments\/1\/(commit|ready)$/.test(request.url()))
      writes.push(request.url().split('/').at(-1)!);
  });
  await accept.click();
  await expect(page.getByText('Draft accepted.', {exact: true})).toBeVisible();
  expect(writes).toEqual(['commit']);
  const state = await (await page.request.get(`/api/editions/${eid}/segments/1`)).json();
  expect(state.head.revision).toBe(2);
  expect(state.head.target_text).toBe('Tibetan writing.');
  expect(state.head.origin).toBe('human');
  expect(state.accept_on_ready).toBe(false);
  expect(state.ready).toBe(false);
  // The passage reads as translated again, and Ready is still the person's to give.
  await expect(row.locator('.passage-state')).toHaveAttribute('aria-label', 'Translated');
  await expect(accept).toBeHidden();
  await expect(inspector.locator('.inspector-ready')).toHaveText('Mark Ready');
});
