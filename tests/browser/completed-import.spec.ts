import {test, expect, type Page} from '@playwright/test';
import {chooseProject, textReady, newProject} from './navigation_helpers';

// Match the existing local test client's explicit mutation identification.
test.use({extraHTTPHeaders: {'X-Kanava-Client': 'completed-ui-tests'}});

// Only the new routes are mocked: base main does not yet contain completed_packages.py.
// Native project opening, Library and editor run against the isolated browser fixture server.
const inspectURL = '**/api/completed-packages/inspect',
  importURL = '**/api/completed-packages/import';
const summary = {
  valid: true,
  pairs: [{pair_id: 'p1'}, {pair_id: 'p2'}],
  notes: 3,
  fine_alignment: 'absent',
  native_state: 'unaccepted_draft',
  jobs_created: 0
};
const packageData = (title = 'Completed fixture') => ({
  manifest: {
    schema: 'kanava-completed/1',
    profile: 'paired-text/2',
    title,
    source_revision: 'fixture',
    source: 'source.md',
    translation: 'translation.md',
    plan: 'plan.json',
    golden: 'golden.json',
    coverage: 'coverage.json',
    notes: 'notes.json',
    note_document: 'notes.md',
    historical_notes: [],
    source_layers: 'layers.json',
    supplements: 'supplements.json',
    evidence: [],
    pair_ids: ['p1', 'p2'],
    policy: {
      name: 'Fixture policy',
      revision: 'fixture',
      glossary: 'glossary.csv',
      standard: 'standard.md',
      context: []
    }
  },
  files: [{path: 'source.md', sha256: '0'.repeat(64), data: 'Zml4dHVyZQ=='}]
});
const upload = (title?: string) => ({
  name: 'completed.json',
  mimeType: 'application/json',
  buffer: Buffer.from(JSON.stringify(packageData(title)))
});
const modal = (page: Page) => page.getByRole('dialog', {name: 'New project', exact: true});
const file = (page: Page) => modal(page).getByLabel('Completed-work file', {exact: true});
const inspect = (page: Page) => modal(page).getByRole('button', {name: 'Inspect file', exact: true});
const submit = (page: Page) => modal(page).getByRole('button', {name: 'Import', exact: true});
async function open(page: Page) {
  await page.goto('/');
  await newProject(page, 'Completed work');
  await file(page).setInputFiles(upload());
}
async function checked(page: Page) {
  await inspect(page).click();
  await expect(submit(page)).toBeEnabled();
}
function latch() {
  let release!: () => void;
  const promise = new Promise<void>(resolve => {
    release = resolve;
  });
  return {promise, release};
}
async function fixture(page: Page) {
  const response = await page.request.post('/__test/alignment/project');
  expect(response.ok()).toBeTruthy();
  return response.json();
}

test('inspection is read-only; explicit Import opens the returned project and closes both dialogs', async ({
  page
}) => {
  const p = await fixture(page),
    current = await fixture(page),
    receipt = {project_id: p.project.project_id, edition_id: p.editions[0].translation_edition_id};
  let inspections = 0;
  const mutations: string[] = [];
  await page.route('**/api/**', async route => {
    const path = new URL(route.request().url()).pathname;
    if (
      route.request().method() === 'POST' &&
      (path === '/api/projects' || /\/(process|review|jobs|translate)(\/|$)/.test(path))
    )
      mutations.push(path);
    await route.continue();
  });
  await page.route(inspectURL, route => {
    inspections++;
    expect(route.request().postDataJSON()).toEqual(packageData());
    return route.fulfill({json: summary});
  });
  let imports = 0;
  await page.route(importURL, route => {
    imports++;
    expect(route.request().postDataJSON().package).toEqual(packageData());
    return route.fulfill({json: receipt});
  });
  await page.goto('/');
  await chooseProject(page, new RegExp(current.project.title));
  await page.locator('.bar-title').click();
  const library = page.getByRole('region', {name: 'Library', exact: true});
  // New project is how every project starts, completed work among them.
  await expect(library.getByRole('button', {name: 'New project', exact: true})).toBeVisible();
  await newProject(page, 'Completed work');
  await expect(file(page)).toBeFocused();
  await file(page).setInputFiles(upload());
  await expect(submit(page)).toBeDisabled();
  mutations.length = 0;
  await checked(page);
  await expect(modal(page)).toContainText('Completed fixture');
  await expect(modal(page)).toContainText('2 pairs · 3 notes · One English edition');
  await expect(modal(page)).toContainText('Fine alignment: missing');
  await expect(modal(page)).toContainText('Imports as a draft. External reviews are kept as evidence.');
  await expect(modal(page)).toContainText('No translation or review queued.');
  expect(inspections).toBe(1);
  expect(imports).toBe(0);
  expect(mutations).toEqual([]);
  await submit(page).click();
  await expect(page.locator('dialog[open]')).toHaveCount(0);
  await textReady(page);
  await expect(page.locator('#app')).toHaveAttribute('data-project', receipt.project_id);
  expect(imports).toBe(1);
  await expect(page.locator('.bar-title')).toBeFocused();
});

test('a lost import response retries the same operation once and blocks double submission', async ({
  page
}) => {
  const p = await fixture(page),
    hold = latch(),
    seen = latch();
  const operations: string[] = [];
  await page.route(inspectURL, route => route.fulfill({json: summary}));
  await page.route(importURL, async route => {
    const body = route.request().postDataJSON();
    operations.push(body.operation_id);
    expect(route.request().headers()['x-operation-id']).toBe(body.operation_id);
    if (operations.length === 1) {
      seen.release();
      await hold.promise;
      await route.abort('failed');
    } else
      await route.fulfill({
        json: {project_id: p.project.project_id, edition_id: p.editions[0].translation_edition_id}
      });
  });
  await open(page);
  await checked(page);
  await submit(page).evaluate(node => {
    (node as HTMLButtonElement).click();
    (node as HTMLButtonElement).click();
  });
  await seen.promise;
  await expect(submit(page)).toBeDisabled();
  expect(operations).toHaveLength(1);
  hold.release();
  await expect(modal(page)).toContainText('Retry with the same file.');
  await submit(page).click();
  await expect(modal(page)).toHaveCount(0);
  expect(operations).toHaveLength(2);
  expect(operations[0]).toBeTruthy();
  expect(new Set(operations).size).toBe(1);
});

test('inspection diagnostics and sign-in failures stay actionable without enabling Import', async ({
  page
}) => {
  let calls = 0;
  await page.route(inspectURL, route =>
    route.fulfill(
      ++calls === 1
        ? {
            status: 422,
            json: {
              code: 'COMPLETED_SCHEMA',
              message: 'Package invalid.',
              diagnostics: [{path: 'manifest.plan', code: 'PAIR_MISSING', message: 'Pair p2 is absent.'}]
            }
          }
        : calls === 2
          ? {status: 401, json: {code: 'AUTH_REQUIRED', message: 'Sign in.'}}
          : {json: summary}
    )
  );
  await open(page);
  await inspect(page).click();
  await expect(modal(page).getByRole('alert')).toContainText(
    'manifest.plan · PAIR_MISSING · Pair p2 is absent.'
  );
  await expect(submit(page)).toBeDisabled();
  await inspect(page).click();
  await expect(modal(page)).toContainText('Sign in on this origin');
  await expect(submit(page)).toBeDisabled();
  await checked(page);
  await file(page).setInputFiles({
    name: 'invalid.json',
    mimeType: 'application/json',
    buffer: Buffer.from('{')
  });
  await expect(submit(page)).toBeDisabled();
  await expect(modal(page).getByRole('heading', {name: 'Completed fixture'})).toHaveCount(0);
  await inspect(page).click();
  await expect(modal(page)).toContainText('Inspection failed');
  expect(calls).toBe(3);
});

test('choosing another file invalidates a pending inspection and a pending import response', async ({
  page
}) => {
  const p = await fixture(page),
    inspecting = latch(),
    inspected = latch(),
    importing = latch(),
    imported = latch();
  await page.route(inspectURL, async route => {
    if (route.request().postDataJSON().manifest.title === 'Completed fixture') {
      inspected.release();
      await inspecting.promise;
    }
    await route.fulfill({json: summary});
  });
  await page.route(importURL, async route => {
    imported.release();
    await importing.promise;
    await route.fulfill({
      json: {project_id: p.project.project_id, edition_id: p.editions[0].translation_edition_id}
    });
  });
  await open(page);
  await inspect(page).click();
  await inspected.promise;
  await file(page).setInputFiles(upload('Replacement'));
  await checked(page);
  inspecting.release();
  await expect(modal(page).getByRole('heading', {name: 'Completed fixture', exact: true})).toHaveCount(0);
  await expect(modal(page)).toContainText('Replacement');
  await submit(page).click();
  await imported.promise;
  await file(page).setInputFiles(upload('Third selection'));
  importing.release();
  await expect(submit(page)).toBeDisabled();
  await checked(page);
  await expect(modal(page)).toContainText('Third selection');
  await expect(page.locator('#app')).toHaveAttribute('data-project', '');
});

test('an opening failure retains the receipt; replacing the file discards it', async ({page}) => {
  const p = await fixture(page),
    current = await fixture(page),
    ids: string[] = [];
  await page.route(inspectURL, route => route.fulfill({json: summary}));
  await page.route(importURL, route => {
    ids.push(route.request().postDataJSON().operation_id);
    return route.fulfill({
      json: {project_id: p.project.project_id, edition_id: p.editions[0].translation_edition_id}
    });
  });
  await page.route(`**/api/projects/${p.project.project_id}`, route =>
    route.fulfill({status: 503, json: {code: 'TEMPORARY', message: 'Temporary opening failure.'}})
  );
  await page.goto('/');
  await chooseProject(page, new RegExp(current.project.title));
  await page.locator('.bar-title').click();
  await newProject(page, 'Completed work');
  await file(page).setInputFiles(upload());
  await checked(page);
  await submit(page).click();
  const reopen = modal(page).getByRole('button', {name: 'Open imported work', exact: true});
  await expect(reopen).toBeEnabled();
  await reopen.click();
  await expect(reopen).toBeEnabled();
  expect(ids).toHaveLength(1);
  await file(page).setInputFiles(upload('Another package'));
  await expect(reopen).toHaveCount(0);
  await expect(submit(page)).toBeDisabled();
  await checked(page);
  await page.unroute(`**/api/projects/${p.project.project_id}`);
  await page.route('**/api/editions/*/reading-index?*', route =>
    route.fulfill({status: 503, json: {code: 'TEMPORARY', message: 'Temporary text loading failure.'}})
  );
  await submit(page).click();
  await expect(reopen).toBeEnabled();
  await expect(page.locator('#app')).toHaveAttribute('data-project', p.project.project_id);
  await page.unroute('**/api/editions/*/reading-index?*');
  await reopen.click();
  await expect(modal(page)).toHaveCount(0);
  await textReady(page);
  expect(ids).toHaveLength(2);
  expect(ids[0]).not.toBe(ids[1]);
  await expect(page.locator('#app')).toHaveAttribute('data-project', p.project.project_id);
});

test('closing a pending import leaves the Library open and restores keyboard focus', async ({page}) => {
  const p = await fixture(page),
    hold = latch(),
    seen = latch();
  await page.route(inspectURL, route => route.fulfill({json: summary}));
  await page.route(importURL, async route => {
    seen.release();
    await hold.promise;
    await route.fulfill({
      json: {project_id: p.project.project_id, edition_id: p.editions[0].translation_edition_id}
    });
  });
  await open(page);
  await checked(page);
  await submit(page).click();
  await seen.promise;
  await page.keyboard.press('Escape');
  hold.release();
  await expect(modal(page)).toHaveCount(0);
  await expect(page.getByRole('button', {name: 'New project', exact: true}).first()).toBeFocused();
  await expect(page.locator('#app')).toHaveAttribute('data-project', '');
  await page.setViewportSize({width: 390, height: 844});
  expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(390);
});
