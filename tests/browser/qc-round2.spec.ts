import {test, expect, type Page} from '@playwright/test';
import {chooseProject, menuCommand} from './navigation_helpers';
import {reloadOnReview, showReview} from './view_helpers';
const headers = {'X-Kanava-Client': 'qc-round2'};
const pane = (page: Page) => page.locator('.glossary-pane');
const cells = (source = '', target = '') => [source, target, '', '', '', '', '', ''];
async function open(page: Page) {
  const p = await (await page.request.post('/__test/pairs/project', {headers})).json();
  const ids = [crypto.randomUUID(), crypto.randomUUID()];
  for (const [i, id] of ids.entries()) {
    const r = await page.request.put(`/api/policies/${id}`, {
      headers: {...headers, 'X-Operation-Id': crypto.randomUUID()},
      data: {
        name: `QC collection ${i + 1}`,
        scope: 'project',
        scope_id: p.project.project_id,
        expected_revision: 0,
        entries: [],
        guidelines: {},
        active: true
      }
    });
    expect(r.ok()).toBeTruthy();
  }
  await page.goto('/');
  await chooseProject(page, new RegExp(p.project.title));
  await menuCommand(page, 'Glossary');
  await page.getByLabel('Glossary collection', {exact: true}).selectOption(ids[0]);
  await expect(pane(page).getByRole('button', {name: 'Edit collection', exact: true})).toBeEnabled();
  return {p, ids};
}
async function quick(page: Page, source: string, target: string) {
  await pane(page).getByLabel('Tibetan', {exact: true}).fill(source);
  await pane(page).getByLabel('English', {exact: true}).fill(target);
}
async function holdSave(page: Page, id: string) {
  let done!: () => void, arrived!: () => void;
  const held = new Promise<void>(r => (done = r)),
    sent = new Promise<void>(r => (arrived = r));
  let first = true;
  await page.route(`**/api/policies/${id}/table`, async route => {
    if (route.request().method() !== 'PATCH' || !first) return route.continue();
    first = false;
    const response = await route.fetch();
    arrived();
    await held;
    await route.fulfill({response});
  });
  return {sent, release: () => done()};
}

test('QC collection switching during quick add does not leave the next Add button disabled', async ({
  page
}) => {
  const {ids} = await open(page),
    held = await holdSave(page, ids[0]);
  await quick(page, 'བོད་', 'First word');
  await pane(page).getByRole('button', {name: 'Add word', exact: true}).click();
  await held.sent;
  await page.getByLabel('Glossary collection', {exact: true}).selectOption(ids[1]);
  await expect(page.getByLabel('Glossary collection', {exact: true})).toHaveValue(ids[1]);
  await quick(page, 'སེམས་', 'Second word');
  held.release();
  await expect(pane(page).getByRole('button', {name: 'Add word', exact: true})).toBeEnabled();
  await pane(page).getByRole('button', {name: 'Add word', exact: true}).click();
  await expect(pane(page).locator('.glossary-quick-status')).toHaveText('Word added · saved');
  expect((await (await page.request.get(`/api/policies/${ids[1]}/table`)).json()).rows[0].cells[1]).toBe(
    'Second word'
  );
});

test('QC a late quick-add acknowledgement cannot erase newer recovery in a reopened pane', async ({page}) => {
  const {ids} = await open(page),
    held = await holdSave(page, ids[0]);
  await quick(page, 'བོད་', 'Posted word');
  await pane(page).getByRole('button', {name: 'Add word', exact: true}).click();
  await held.sent;
  // Leave the Glossary view and come back to it.
  await page.getByRole('button', {name: 'Close Glossary', exact: true}).click();
  await menuCommand(page, 'Glossary');
  await expect(pane(page).getByLabel('English', {exact: true})).toHaveValue('Posted word');
  await quick(page, 'སེམས་', 'Later unsent word');
  const delivered = page.waitForResponse(
    r => r.request().method() === 'PATCH' && r.url().endsWith(`/policies/${ids[0]}/table`)
  );
  held.release();
  await delivered;
  await page.waitForTimeout(150);
  await page.reload();
  await menuCommand(page, 'Glossary');
  await expect(pane(page).getByLabel('English', {exact: true})).toHaveValue('Later unsent word');
  await expect(pane(page).getByLabel('Tibetan', {exact: true})).toHaveValue('སེམས་');
});

test('QC table undo never overwrites a newer same-cell change learned through a different save', async ({
  page
}) => {
  const {ids} = await open(page),
    id = ids[0],
    entry = crypto.randomUUID(),
    initial = cells('བོད་', 'Initial');
  const save = async (before: string[] | null, after: string[]) =>
    page.request.patch(`/api/policies/${id}/table`, {
      headers,
      data: {
        operation_id: crypto.randomUUID(),
        client_id: 'other',
        language: 'en',
        patches: [{entry_id: entry, before, after, after_id: null}]
      }
    });
  expect((await save(null, initial)).ok()).toBeTruthy();
  await pane(page).getByRole('button', {name: 'Edit collection', exact: true}).click();
  const english = page.getByRole('textbox', {name: 'English row 1', exact: true}),
    definition = page.getByRole('textbox', {name: 'Meaning and scope row 1', exact: true});
  await english.fill('My earlier edit');
  await expect(page.locator('.glossary-table-status')).toHaveText('All changes saved');
  const remote = cells('བོད་', 'Newer external edit');
  expect((await save(cells('བོད་', 'My earlier edit'), remote)).ok()).toBeTruthy();
  await definition.fill('Independent local definition');
  await expect(page.locator('.glossary-table-status')).toHaveText('All changes saved');
  await expect(english).toHaveValue('Newer external edit');
  await page.getByRole('button', {name: 'Undo glossary edit', exact: true}).click();
  await expect(definition).toHaveValue('');
  await page.getByRole('button', {name: 'Undo glossary edit', exact: true}).click();
  await expect(english).toHaveValue('Newer external edit');
  await expect(page.locator('.glossary-table-status')).toHaveText('All changes saved');
  expect((await (await page.request.get(`/api/policies/${id}/table`)).json()).rows[0].cells[1]).toBe(
    'Newer external edit'
  );
});

test('QC typing during a glossary response must not silently rebase over a concurrent same-cell edit', async ({
  page
}) => {
  const {ids} = await open(page),
    id = ids[0],
    entry = crypto.randomUUID(),
    initial = cells('བོད་', 'Initial');
  const save = async (before: string[] | null, after: string[]) =>
    page.request.patch(`/api/policies/${id}/table`, {
      headers,
      data: {
        operation_id: crypto.randomUUID(),
        client_id: 'other',
        language: 'en',
        patches: [{entry_id: entry, before, after, after_id: null}]
      }
    });
  expect((await save(null, initial)).ok()).toBeTruthy();
  await pane(page).getByRole('button', {name: 'Edit collection', exact: true}).click();
  const english = page.getByRole('textbox', {name: 'English row 1', exact: true});
  await expect(english).toHaveValue('Initial');
  expect((await save(initial, cells('བོད་', 'Concurrent decision'))).ok()).toBeTruthy();
  const held = await holdSave(page, id);
  await page
    .getByRole('textbox', {name: 'Meaning and scope row 1', exact: true})
    .fill('My independent definition');
  await held.sent;
  await english.fill('My later typing');
  held.release();
  await expect(page.locator('.glossary-table-status')).toContainText('Changed elsewhere');
  await expect(english).toHaveValue('My later typing');
  const saved = await (await page.request.get(`/api/policies/${id}/table`)).json();
  expect(saved.rows[0].cells[1]).toBe('Concurrent decision');
  expect(saved.rows[0].cells[2]).toBe('My independent definition');
  await page.getByRole('button', {name: 'Review conflicting changes', exact: true}).click();
  const dialog = page.getByRole('dialog', {name: 'Compare glossary changes', exact: true});
  await expect(dialog).toContainText('Concurrent decision');
  await expect(dialog).toContainText('My later typing');
});

async function notes(page: Page) {
  const p = await (await page.request.post('/__test/pairs/project', {headers})).json();
  await page.goto('/');
  await chooseProject(page, new RegExp(p.project.title));
  return p;
}
// A passage's notes are threads in its Review tab, the passage conversation.
const conversation = (page: Page) => page.locator('#passage-inspector .conversation');
async function pairNotes(page: Page, id = 1) {
  await showReview(page, id);
  await expect(page.locator('#passage-inspector .inspector-header .pane-title')).toHaveText(`Passage ${id}`);
  await expect(conversation(page)).toBeVisible();
}
const startField = (page: Page) => conversation(page).getByRole('textbox', {name: 'New note', exact: true});
const addNote = (page: Page) =>
  conversation(page).locator('.conv-start').getByRole('button', {name: 'Add note', exact: true});

test('QC a post acknowledged after returning to its pair preserves the newer unsent message', async ({
  page
}) => {
  await notes(page);
  await pairNotes(page);
  let release!: () => void, arrived!: () => void;
  const held = new Promise<void>(r => (release = r)),
    sent = new Promise<void>(r => (arrived = r));
  await page.route('**/api/projects/*/threads', async route => {
    if (route.request().method() !== 'POST') return route.continue();
    const response = await route.fetch();
    arrived();
    await held;
    await route.fulfill({response});
  });
  const text = startField(page);
  await text.fill('Posted request');
  await addNote(page).click();
  await sent;
  await pairNotes(page, 2);
  await pairNotes(page, 1);
  await text.fill('My next unsent request');
  const ack = page.waitForResponse(r => r.request().method() === 'POST' && r.url().endsWith('/threads'));
  release();
  await ack;
  await page.waitForTimeout(150);
  await reloadOnReview(page);
  await expect(text).toHaveValue('My next unsent request');
});

test('QC a slower, older notes answer cannot revert a newer thread assignment', async ({page}) => {
  const p = await notes(page),
    eid = await page.getByLabel('Translation edition', {exact: true}).inputValue();
  const post = await (
    await page.request.post(`/api/projects/${p.project.project_id}/threads`, {
      headers,
      data: {
        operation_id: crypto.randomUUID(),
        note_id: crypto.randomUUID(),
        edition_id: eid,
        segment_id: 1,
        body: 'A reviewer question',
        assigned_to: 'reviewer'
      }
    })
  ).json();
  // Options counts what is open out of sight, reading the notes too: Review's own reads start once it has counted.
  await page.locator('.pair-row[data-segment="1"]').hover();
  await page
    .locator('.pair-row[data-segment="1"]')
    .getByRole('button', {name: 'Options', exact: true})
    .click();
  const review = page.locator('#passage-inspector').getByRole('tab', {name: /^Review/});
  await expect(review.locator('.tab-count')).toHaveText('1');
  let release!: () => void, arrived!: () => void;
  const held = new Promise<void>(r => (release = r)),
    sent = new Promise<void>(r => (arrived = r));
  let reads = 0;
  await page.route('**/api/projects/*/threads?*', async route => {
    if (route.request().method() !== 'GET' || ++reads !== 2) return route.continue();
    const response = await route.fetch();
    arrived();
    await held;
    await route.fulfill({response});
  });
  await review.click();
  const card = conversation(page).locator(`[data-thread="note:${post.annotation_id}"]`);
  await expect(card).toBeVisible();
  await sent;
  await card.getByRole('button', {name: 'Ask the translator', exact: true}).click();
  await expect(card).toHaveAttribute('data-assigned', 'translator');
  release();
  await page.waitForTimeout(300);
  await expect(card).toHaveAttribute('data-assigned', 'translator');
});

test('QC a duplicate acknowledgement cannot clear a later note after the original was already reconciled', async ({
  page
}) => {
  const p = await notes(page);
  await pairNotes(page);
  let release!: () => void, arrived!: () => void;
  const held = new Promise<void>(r => (release = r)),
    sent = new Promise<void>(r => (arrived = r));
  let first = true;
  const operations: string[] = [];
  await page.route('**/api/projects/*/threads', async route => {
    if (route.request().method() !== 'POST') return route.continue();
    operations.push(route.request().postDataJSON().operation_id);
    const response = await route.fetch();
    if (first) {
      first = false;
      arrived();
      await held;
    }
    await route.fulfill({response});
  });
  const text = startField(page);
  await text.fill('First request');
  await addNote(page).click();
  await sent;
  await pairNotes(page, 2);
  await pairNotes(page, 1);
  await addNote(page).click();
  await expect(text).toHaveValue('');
  await text.fill('Second request');
  await addNote(page).click();
  await expect(text).toHaveValue('');
  await text.fill('Third, still unsent');
  const ack = page.waitForResponse(r => r.request().method() === 'POST' && r.url().endsWith('/threads'));
  release();
  await ack;
  await page.waitForTimeout(150);
  await reloadOnReview(page);
  await expect(text).toHaveValue('Third, still unsent');
  expect(operations[0]).toBe(operations[1]);
  expect(operations[2]).not.toBe(operations[0]);
  const eid = await page.getByLabel('Translation edition', {exact: true}).inputValue();
  expect(
    (await (await page.request.get(`/api/projects/${p.project.project_id}/threads?edition_id=${eid}`)).json())
      .total
  ).toBe(2);
});

test('QC the first reply in a thread posts once and clears its field', async ({page}) => {
  const p = await notes(page),
    eid = await page.getByLabel('Translation edition', {exact: true}).inputValue();
  const post = await (
    await page.request.post(`/api/projects/${p.project.project_id}/threads`, {
      headers,
      data: {
        operation_id: crypto.randomUUID(),
        note_id: crypto.randomUUID(),
        edition_id: eid,
        segment_id: 1,
        body: 'Discuss this passage',
        assigned_to: 'reviewer'
      }
    })
  ).json();
  await pairNotes(page);
  const card = conversation(page).locator(`[data-thread="note:${post.annotation_id}"]`),
    text = card.getByRole('textbox', {name: 'Reply to this note', exact: true});
  await expect(text).toBeEditable();
  await text.fill('The first reply');
  await card.getByRole('button', {name: 'Reply', exact: true}).click();
  await expect(card.locator('.conv-message')).toHaveCount(2);
  await expect(text).toHaveValue('');
  expect(
    (
      await (
        await page.request.get(`/api/projects/${p.project.project_id}/threads/${post.annotation_id}/comments`)
      ).json()
    ).entries
  ).toHaveLength(1);
});
