import {expect, test, type APIRequestContext, type Browser, type Page} from '@playwright/test';
import {textReady} from './navigation_helpers';

// Two people on one shared project (#400): each sees their own work as You and the other's under that person's username.
// The test server names the account behind a request by the cookie kanava-test-person (scripts/serve_test.py), as hosted
// routing does by the session; the naming itself is the library's own. Fixtures are synthetic; nothing calls a model.
const headers = {'X-Kanava-Client': 'shared-names'};
const people = {owner: 'person-first', editor: 'person-second'};

async function person(browser: Browser, baseURL: string, account: string) {
  const context = await browser.newContext({
    baseURL,
    viewport: {width: 1920, height: 1000},
    serviceWorkers: 'block'
  });
  await context.addCookies([{name: 'kanava-test-person', value: account, url: baseURL}]);
  return context.newPage();
}
/** Saves `text` as passage 1's draft, word links as accepted before, and accepts it as the next revision. */
async function revise(request: APIRequestContext, eid: string, text: string) {
  const path = `/api/editions/${eid}/segments/1`,
    state = await (await request.get(path)).json();
  const saved = await request.put(`${path}/draft`, {
    headers,
    data: {
      client_id: 'shared-names',
      operation_id: crypto.randomUUID(),
      expected_sequence: state.draft?.sequence ?? 0,
      expected_parent_revision: state.head.revision,
      text,
      source_token_snapshot_id: state.source_tokens.token_snapshot_id,
      alignment: state.head.alignment,
      marks: []
    }
  });
  expect(saved.ok(), await saved.text()).toBeTruthy();
  const draft = await saved.json(),
    operation = crypto.randomUUID();
  const committed = await request.post(`${path}/commit`, {
    headers: {...headers, 'X-Operation-Id': operation},
    data: {
      operation_id: operation,
      expected_sequence: draft.sequence,
      expected_parent_revision: state.head.revision,
      reason: 'Edit'
    }
  });
  expect(committed.ok(), await committed.text()).toBeTruthy();
  return state.head.revision + 1;
}
async function note(
  request: APIRequestContext,
  pid: string,
  eid: string,
  body: string,
  parent_id: string | null = null
) {
  const response = await request.post(`/api/projects/${pid}/threads`, {
    headers,
    data: {
      operation_id: crypto.randomUUID(),
      note_id: crypto.randomUUID(),
      edition_id: eid,
      segment_id: 1,
      body,
      parent_id,
      assigned_to: 'reviewer'
    }
  });
  expect(response.ok(), await response.text()).toBeTruthy();
  return (await response.json()).annotation_id as string;
}
const row = (page: Page) => page.locator('.pair-row[data-segment="1"]');
const versions = (page: Page) => page.getByRole('region', {name: 'Translation versions', exact: true});
const authors = (page: Page, text: string) =>
  versions(page)
    .locator('.version-entry')
    .filter({has: page.locator('.version-text', {hasText: text})})
    .locator('.version-author')
    .allInnerTexts();

/** What one person reads of passage 1: who made each version, who marked it Ready, and who wrote each note. */
async function reads(
  page: Page,
  pid: string,
  eid: string,
  thread: string,
  own: string,
  theirs: string,
  other: string
) {
  await page.goto(`/?project=${pid}&edition=${eid}&view=editor`);
  await textReady(page);
  await row(page).hover();
  await row(page).getByRole('button', {name: 'History', exact: true}).click();
  await expect.poll(() => authors(page, theirs)).toEqual([other, other, other]);
  await expect.poll(() => authors(page, own)).toEqual(['You', 'You', 'You']);
  await expect(versions(page).locator('.history-event[data-event^="ready:"] .conv-who')).toHaveText(
    other === 'second' ? 'second' : 'You'
  );
  await row(page).hover();
  await row(page).getByRole('button', {name: 'Review', exact: true}).click();
  const conversation = page.locator('#passage-inspector .conversation'),
    card = conversation.locator(`[data-thread="note:${thread}"]`);
  await expect(card.locator('.conv-message .conv-who')).toHaveText(
    other === 'second' ? ['second', 'You'] : ['You', 'first']
  );
  await expect(conversation.locator('.conv-colophon')).toContainText(
    other === 'second' ? 'second marked it Ready.' : 'You marked it Ready.'
  );
}

test('a shared project names the other person by username and keeps You for the person reading', async ({
  browser,
  baseURL
}) => {
  const owner = await person(browser, baseURL!, people.owner),
    editor = await person(browser, baseURL!, people.editor);
  try {
    const p = await (await owner.request.post('/__test/alignment/project', {headers})).json();
    const pid = p.project.project_id as string,
      eid = p.editions[0].translation_edition_id as string;
    // Earlier specs can install library-wide glossaries in the shared test server.
    const selection = await owner.request.put(`/api/projects/${pid}/shared-policies`, {
      headers: {...headers, 'X-Operation-Id': crypto.randomUUID()},
      data: {expected_version: 0, collection_ids: []}
    });
    expect(selection.ok(), await selection.text()).toBeTruthy();
    await revise(owner.request, eid, 'Tibetan script.');
    const revision = await revise(editor.request, eid, 'Tibetan letters.');
    const ready = await editor.request.post(`/api/editions/${eid}/segments/1/ready`, {
      headers: {...headers, 'X-Operation-Id': crypto.randomUUID()},
      data: {revision, ready: true, acknowledge_findings: true}
    });
    expect(ready.ok(), await ready.text()).toBeTruthy();
    const thread = await note(editor.request, pid, eid, 'Is “letters” right here?');
    await note(owner.request, pid, eid, 'Script reads better.', thread);

    // The owner reads the editor's work under their username, and their own as You; the editor, the other way round.
    await reads(owner, pid, eid, thread, 'Tibetan script.', 'Tibetan letters.', 'second');
    await reads(editor, pid, eid, thread, 'Tibetan letters.', 'Tibetan script.', 'first');
  } finally {
    await owner.context().close();
    await editor.context().close();
  }
});
