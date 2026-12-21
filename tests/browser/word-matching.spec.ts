import {test, expect} from '@playwright/test';
import {readFile} from 'node:fs/promises';
import {chooseProject, goToPassage, menuCommand, newProject, openProjectSettings} from './navigation_helpers';

const headers = {'X-Kanava-Client': 'kanava-local-v1'};

test('Word matching is chosen at project setup and switched in Settings', async ({page}) => {
  await page.goto('/');
  const form = await newProject(page);
  // Word matching is its own switch after the pipeline's, as Settings has it.
  const words = form.getByRole('switch', {name: 'Word matching', exact: true});
  await expect(form.getByRole('switch')).toHaveText([
    'Auto-translate',
    'Auto-review',
    'Auto-fix',
    'Final edit',
    'Prepare for sign-off',
    'Word matching'
  ]);
  await expect(words).toHaveAttribute('aria-checked', 'false');
  const include = form.getByRole('checkbox', {name: 'Include Word translation'});
  await include.check();
  await expect(words).toHaveAttribute('aria-checked', 'true');
  await include.uncheck();
  await expect(words).toHaveAttribute('aria-checked', 'false');
  await words.click();
  // An explicit choice survives changes in which editions to create.
  await include.check();
  await include.uncheck();
  await expect(words).toHaveAttribute('aria-checked', 'true');
  await expect(form.getByText(/^Links each English word to its Tibetan words\./)).toBeVisible();
  // Fully automatic switches the automation stages, never word matching.
  const automatic = form.getByRole('checkbox', {name: 'Fully automatic', exact: true});
  await automatic.check();
  await expect(words).toHaveAttribute('aria-checked', 'true');
  await automatic.uncheck();
  await expect(words).toHaveAttribute('aria-checked', 'true');
  await words.click();
  await expect(words).toHaveAttribute('aria-checked', 'false');
  // Nor switches it back on.
  await automatic.check();
  await expect(words).toHaveAttribute('aria-checked', 'false');
  await automatic.uncheck();
  await expect(words).toHaveAttribute('aria-checked', 'false');
  await form.getByRole('textbox', {name: 'Title', exact: true}).fill('Word matching setup');
  await form.getByRole('textbox', {name: 'Tibetan source', exact: true}).fill('བོད་ཡིག།');
  const creation = page.waitForResponse(
    r => r.request().method() === 'POST' && r.url().endsWith('/api/projects')
  );
  await form.getByRole('button', {name: 'Create project', exact: true}).click();
  const {project} = await (await creation).json();
  expect(project.word_matching).toBe(false);
  // Settings is the open project's: wait until the new project has opened.
  await expect(page.locator(`#app[data-project="${project.project_id}"]`)).toHaveCount(1);

  const settings = await openProjectSettings(page, 'Processing');
  const processing = settings.getByRole('region', {name: 'Processing', exact: true});
  const toggle = processing.getByRole('switch', {name: 'Word matching', exact: true});
  await expect(toggle).toHaveAttribute('aria-checked', 'false');
  const saved = page.waitForResponse(
    r => r.request().method() === 'PATCH' && r.url().endsWith(`/api/projects/${project.project_id}/pipeline`)
  );
  await toggle.click();
  expect((await (await saved).json()).pipeline.word_matching).toBe(true);
  await expect(toggle).toHaveAttribute('aria-checked', 'true');
  expect(
    (await (await page.request.get(`/api/projects/${project.project_id}/pipeline`)).json()).word_matching
  ).toBe(true);
});

test('With word matching off, imported English is accepted without AI and an edit is accepted at Ready', async ({
  page
}) => {
  test.setTimeout(90000);
  const input = JSON.parse(await readFile('tests/fixtures/completed-work.json', 'utf8'));
  input.manifest.title = 'Word matching off fixture';
  input.manifest.source_revision = 'pinned-word-matching-off';
  const response = await page.request.post('/api/completed-packages/import', {
    headers,
    data: {operation_id: 'word-matching-off-browser', package: input}
  });
  expect(response.ok(), await response.text()).toBeTruthy();
  const imported = await response.json();
  const off = await page.request.patch(`/api/projects/${imported.project_id}/pipeline`, {
    headers,
    data: {operation_id: 'word-matching-off-switch', stage: 'word_matching', enabled: false}
  });
  expect(off.ok(), await off.text()).toBeTruthy();
  const errors: string[] = [];
  page.on('pageerror', e => errors.push(e.message));

  await page.goto('/');
  await chooseProject(page, 'Word matching off fixture');
  await menuCommand(page, 'Processing');
  const region = page.getByRole('region', {name: 'Processing', exact: true});
  const panel = region.getByRole('region', {name: 'Imported English', exact: true});
  await expect(panel).toContainText('0 of 2 passages accepted · 2 waiting');
  await expect(panel).toContainText('without word links and without AI');
  await panel.getByRole('button', {name: 'Accept imported English', exact: true}).click();
  await expect(region.getByRole('region', {name: 'Imported English', exact: true})).toContainText('Waiting');
  // The queued run asks no model; this hook only lets it run in the shared test server.
  expect(
    (await (await page.request.post('/__test/imported-acceptance/run', {headers})).json()).processed
  ).toBeGreaterThan(0);
  await page.keyboard.press('Escape');
  await menuCommand(page, 'Processing');
  const done = page
    .getByRole('region', {name: 'Processing', exact: true})
    .getByRole('region', {name: 'Imported English', exact: true});
  await expect(done).toContainText('2 of 2 passages accepted');
  await page.keyboard.press('Escape');
  for (const sid of [1, 2]) {
    const state = await (
      await page.request.get(`/api/editions/${imported.edition_id}/segments/${sid}`)
    ).json();
    expect(state.head.alignment).toEqual([]);
    expect(state.head.origin).toBe('agent');
    expect(state.ready).toBe(false);
  }

  // An edit needs no word links: the row reads as a plain draft, and Ready accepts it first.
  await page.reload();
  await goToPassage(page, 1);
  const passage = page.getByRole('textbox', {name: 'Translation passage 1', exact: true});
  await passage.fill(`${(await passage.textContent())?.trim()} Edited.`);
  const row = page.locator('.pair-row[data-segment="1"]');
  await expect(row.locator('.save-status')).toHaveAttribute('data-activity', 'saved');
  await expect(row.locator('.passage-state')).toHaveAttribute('aria-label', 'Draft');
  await passage.press('ControlOrMeta+Alt+Enter');
  await expect(page.getByText(/^Passage 1 marked Ready\./)).toBeVisible();
  const state = await (await page.request.get(`/api/editions/${imported.edition_id}/segments/1`)).json();
  expect(state.head.revision).toBe(2);
  expect(state.head.target_text).toMatch(/ Edited\.$/);
  expect(state.head.alignment).toEqual([]);
  expect(state.ready).toBe(true);
  expect(errors).toEqual([]);
});

test('With word matching off, Mark Ready in the inspector accepts a first draft and marks it Ready', async ({
  page
}) => {
  const created = await page.request.post('/api/projects', {
    headers: {...headers, 'X-Operation-Id': crypto.randomUUID()},
    data: {title: 'Word matching first draft', text: 'བོད་ཡིག།', auto_process: false}
  });
  expect(created.ok(), await created.text()).toBeTruthy();
  const fixture = await created.json();
  expect(fixture.project.word_matching).toBe(false);
  // Segmented without translating: passage 1 has no accepted revision.
  await page.request.post(
    `/__test/reader/segment/${fixture.project.project_id}/${fixture.source_edition.active_text_version_id}`,
    {headers}
  );
  const errors: string[] = [];
  page.on('pageerror', e => errors.push(e.message));
  await page.goto('/');
  await chooseProject(page, 'Word matching first draft');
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
  expect(state.head.alignment).toEqual([]);
  expect(state.ready).toBe(true);
  expect(errors).toEqual([]);
});

test('With word matching off, Options never asks for word links: Mark Ready follows the editor (#512)', async ({
  page
}) => {
  const created = await page.request.post('/api/projects', {
    headers: {...headers, 'X-Operation-Id': crypto.randomUUID()},
    data: {title: 'Word matching off options', text: 'བོད་ཡིག།', auto_process: false}
  });
  expect(created.ok(), await created.text()).toBeTruthy();
  const fixture = await created.json();
  expect(fixture.project.word_matching).toBe(false);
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
  await chooseProject(page, 'Word matching off options');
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
  // An emptied editor leaves nothing to accept: Mark Ready waits, and no word links are asked for.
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

test('With word matching off, Ready after accepting never undoes another window marking the new revision Ready', async ({
  page
}) => {
  const created = await page.request.post('/api/projects', {
    headers: {...headers, 'X-Operation-Id': crypto.randomUUID()},
    data: {title: 'Word matching Ready race', text: 'བོད་ཡིག།', auto_process: false, word_matching: false}
  });
  expect(created.ok(), await created.text()).toBeTruthy();
  const fixture = await created.json();
  await page.request.post(
    `/__test/reader/segment/${fixture.project.project_id}/${fixture.source_edition.active_text_version_id}`,
    {headers}
  );
  await page.goto('/');
  await chooseProject(page, 'Word matching Ready race');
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
