import {test, expect, type Page} from '@playwright/test';
import {chooseProject, menuCommand} from './navigation_helpers';
const headers = {'X-Kanava-Client': 'annotation-polish'};
async function open(page: Page) {
  const p = await (await page.request.post('/__test/alignment/project', {headers})).json();
  await page.goto('/');
  await chooseProject(page, new RegExp(p.project.title));
  const eid = await page.getByLabel('Translation edition', {exact: true}).inputValue();
  return {p, pid: p.project.project_id, eid};
}
const pane = (page: Page) => page.locator('#passage-inspector .conversation');
const threads = (page: Page) => pane(page).locator('.conv-thread[data-status]');
async function showPair(page: Page, id = 1) {
  await page.locator(`.pair-row[data-segment="${id}"]`).hover();
  await page
    .locator(`.pair-row[data-segment="${id}"]`)
    .getByRole('button', {name: 'Review', exact: true})
    .click();
  await expect(page.locator('#passage-inspector .inspector-header .pane-title')).toHaveText(`Passage ${id}`);
  await expect(pane(page)).toBeVisible();
}
async function create(page: Page, pid: string, eid: string, body: string, parent_id?: string) {
  const response = await page.request.post(`/api/projects/${pid}/threads`, {
    headers,
    data: {
      operation_id: crypto.randomUUID(),
      note_id: crypto.randomUUID(),
      edition_id: eid,
      segment_id: 1,
      parent_id: parent_id ?? null,
      body,
      assigned_to: 'reviewer'
    }
  });
  expect(response.ok()).toBe(true);
  return response.json();
}
async function change(page: Page, pid: string, eid: string, note: any, patch: object) {
  const response = await page.request.patch(`/api/projects/${pid}/threads/${note.annotation_id}`, {
    headers,
    data: {
      operation_id: crypto.randomUUID(),
      edition_id: eid,
      expected_revision: note.entity_version,
      ...patch
    }
  });
  expect(response.ok()).toBe(true);
  return response.json();
}

test('background updates reach a comment and a thread state without disturbing a reply being written', async ({
  page
}) => {
  const {pid, eid} = await open(page);
  const note = await create(page, pid, eid, 'Original question.');
  const reply = await create(page, pid, eid, 'First reply.', note.annotation_id);
  await showPair(page);
  const card = threads(page);
  await expect(card.locator('.conv-message').nth(1)).toContainText('First reply.');
  const draft = card.getByRole('textbox', {name: 'Reply to this note', exact: true});
  await draft.fill('My unfinished comment.');
  await change(page, pid, eid, reply, {body: 'Reply revised elsewhere.'});
  await expect(card.locator('.conv-message').nth(1)).toContainText('Reply revised elsewhere.', {
    timeout: 10000
  });
  await expect(draft).toHaveValue('My unfinished comment.');
  await expect(draft).toBeFocused();
  // Completed elsewhere, the thread folds into the resolved group.
  await change(page, pid, eid, note, {state: 'completed'});
  await expect(card).toHaveAttribute('data-status', 'completed', {timeout: 10000});
  await expect(pane(page).locator('.conv-group')).toBeVisible();
  await expect(card.locator('.conv-state')).toHaveText('Resolved');
});

test('background polling keeps every thread and a long thread folds its middle until you open it', async ({
  page
}) => {
  const {pid, eid} = await open(page);
  const posts: any[] = [];
  for (let i = 0; i < 25; i++)
    posts.push(await create(page, pid, eid, `Question ${String(i).padStart(2, '0')}.`));
  for (let i = 0; i < 35; i++)
    await create(page, pid, eid, `Comment ${String(i).padStart(2, '0')}.`, posts[0].annotation_id);
  await showPair(page);
  await expect(threads(page)).toHaveCount(25);
  // Newest first: the order never depends on activity.
  await expect(threads(page).locator('.conv-message:first-child [data-note-field="body"]')).toHaveText(
    posts.map(p => p.body).reverse()
  );
  const card = pane(page).locator(`[data-thread="note:${posts[0].annotation_id}"]`);
  await expect(card.locator('.conv-message')).toHaveCount(5);
  await card
    .getByRole('button', {name: 'Thirty-one earlier messages', exact: true})
    .or(card.getByRole('button', {name: '31 earlier messages', exact: true}))
    .click();
  await expect(card.locator('.conv-message')).toHaveCount(36);
  await create(page, pid, eid, 'The next comment.', posts[0].annotation_id);
  await expect(card.locator('.conv-message')).toHaveCount(37, {timeout: 15000});
  await expect(threads(page)).toHaveCount(25);
});

test('composition is preserved when closing notes and the Ready shortcut keeps the current note', async ({
  page
}) => {
  const {pid, eid} = await open(page);
  await showPair(page);
  const text = pane(page).getByRole('textbox', {name: 'New note', exact: true});
  const advances: string[] = [];
  page.on('request', request => {
    if (request.url().includes(`/editions/${eid}/unresolved?`)) advances.push(request.url());
  });
  await text.fill('Still drafting.');
  await text.press('ControlOrMeta+Alt+Enter');
  await expect(page.locator('.pair-row[data-segment="1"]')).toHaveAttribute('data-ready', 'true');
  expect(
    (await (await page.request.get(`/api/projects/${pid}/threads?edition_id=${eid}`)).json()).total
  ).toBe(0);
  await text.evaluate(node => {
    node.dispatchEvent(new CompositionEvent('compositionstart', {bubbles: true}));
    (node as HTMLTextAreaElement).value = 'བོ';
    node.dispatchEvent(new InputEvent('input', {bubbles: true, isComposing: true}));
  });
  await page.locator('.inspector-header').getByRole('button', {name: 'Close inspector', exact: true}).click();
  await expect(text).toBeVisible();
  await text.evaluate(node => {
    (node as HTMLTextAreaElement).value = 'བོད་';
    node.dispatchEvent(new CompositionEvent('compositionend', {bubbles: true}));
  });
  await expect(page.locator('.inspector')).toBeHidden();
  await showPair(page);
  await expect(text).toHaveValue('བོད་');
  expect(advances).toEqual([]);
});

test('a lost original-post edit response is replayed once after reload', async ({page}) => {
  const {pid, eid} = await open(page);
  const note = await create(page, pid, eid, 'Original wording.');
  await showPair(page);
  const card = threads(page),
    edit = async () => {
      await card.getByRole('button', {name: 'More', exact: true}).click();
      await card.getByRole('button', {name: 'Edit note', exact: true}).click();
    };
  await edit();
  const text = card.getByRole('textbox', {name: 'Edit note', exact: true});
  let first = true;
  const identities: string[] = [];
  await page.route(`**/api/projects/${pid}/threads/${note.annotation_id}`, async route => {
    if (route.request().method() !== 'PATCH') return route.continue();
    identities.push(route.request().postDataJSON().operation_id);
    const response = await route.fetch();
    if (first) {
      first = false;
      await route.abort();
    } else await route.fulfill({response});
  });
  await text.fill('Changed once.');
  await card.getByRole('button', {name: 'Update note', exact: true}).click();
  await expect(card.locator('.thread-compose-status').first()).toContainText('unconfirmed');
  // A reload reopens the inspector where it was (weak spots X4), so its Review tool is not pressed again: that closes it.
  await expect(page).toHaveURL(/[?&]passage=1(&|$)/);
  await page.reload();
  await expect(page.locator('#passage-inspector .inspector-header .pane-title')).toHaveText('Passage 1');
  await expect(pane(page)).toBeVisible();
  await edit();
  await expect(text).toHaveValue('Changed once.');
  await card.getByRole('button', {name: 'Update note', exact: true}).click();
  await expect(text).toHaveCount(0);
  expect(identities).toHaveLength(2);
  expect(identities[1]).toBe(identities[0]);
  const history = await (
    await page.request.get(`/api/projects/${pid}/editorial/${note.annotation_id}/history`)
  ).json();
  expect(history.entries).toHaveLength(2);
});

test('AI completion never overwrites typing whose draft save is still in flight', async ({page}) => {
  const {pid, eid} = await open(page);
  const note = await create(page, pid, eid, 'Improve the wording.');
  await showPair(page);
  await threads(page).getByRole('button', {name: 'Ask the translator', exact: true}).click();
  await expect(threads(page).locator('.conv-state')).toHaveText('Translator writing…');
  let release!: () => void, arrived!: () => void;
  const held = new Promise<void>(r => (release = r)),
    sent = new Promise<void>(r => (arrived = r));
  await page.route(`**/api/editions/${eid}/segments/1/draft`, async route => {
    if (route.request().method() !== 'PUT') return route.continue();
    arrived();
    await held;
    await route.continue();
  });
  const target = page.getByRole('textbox', {name: 'Translation passage 1', exact: true});
  await target.fill('Human typing must survive.');
  await sent;
  await page.request.post('/__test/annotations/run', {headers});
  release();
  await expect(target).toHaveText('Human typing must survive.');
  await expect(page.locator('.pair-row[data-segment="1"] .save-status')).toHaveAttribute(
    'data-activity',
    'conflict'
  );
  const state = await (await page.request.get(`/api/editions/${eid}/segments/1`)).json();
  expect(state.draft.text).toBe('Written Tibetan.');
  expect(state.draft.origin).toBe('ai_annotation');
  expect(
    (await (await page.request.get(`/api/projects/${pid}/threads/${note.annotation_id}/comments`)).json())
      .entries
  ).toHaveLength(1);
});

test('opening an anchored note from another edition follows the same pair thread', async ({page}) => {
  const {pid, eid, p} = await open(page);
  const other = p.editions.find((e: any) => e.translation_edition_id !== eid).translation_edition_id;
  await create(page, pid, other, 'Belongs to the other edition.');
  await menuCommand(page, 'Notes');
  const notes = page.getByRole('region', {name: 'Notes', exact: true}).locator('.conv-thread');
  await expect(notes).toHaveCount(1);
  await notes.getByRole('button', {name: 'Passage 1', exact: true}).click();
  await expect(page.getByLabel('Translation edition', {exact: true})).toHaveValue(other);
  await expect(page.locator('#passage-inspector .inspector-header .pane-title')).toHaveText('Passage 1');
  await expect(threads(page)).toContainText('Belongs to the other edition.');
  await pane(page)
    .getByRole('textbox', {name: 'New note', exact: true})
    .fill('Continue in the destination pair.');
  await pane(page).locator('.conv-start').getByRole('button', {name: 'Add note', exact: true}).click();
  await expect(threads(page)).toHaveCount(2);
});
