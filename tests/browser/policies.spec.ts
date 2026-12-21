import {readFile} from 'node:fs/promises';
import {
  answersRead,
  answersTaken,
  countAnswers,
  glossaryAdvanced,
  glossaryTerms,
  menuCommand,
  openGuidelines
} from './navigation_helpers';
import {chooseProject} from './navigation_helpers';
import {test, expect, type Page} from '@playwright/test';
const headers = {'X-Kanava-Client': 'policy-management-fixture'};
async function open(page: Page) {
  const project = await (await page.request.post('/__test/alignment/project', {headers})).json();
  await page.goto('/');
  await chooseProject(page, new RegExp(project.project.title));
  await expect(page.getByRole('textbox', {name: 'Translation passage 1', exact: true})).toBeVisible();
  const eid = await page.getByLabel('Translation edition', {exact: true}).inputValue();
  await openGuidelines(page);
  await expect(page.getByRole('textbox', {name: 'Style and voice', exact: true})).toBeVisible();
  return {project, eid};
}
async function save(page: Page, revision: number) {
  await page.getByRole('button', {name: 'Apply changes', exact: true}).click();
  await expect(page.locator('.policy-save-status')).toHaveText(`Saved revision ${revision}`);
}

test('policy editing recovers across panel switches and reload, with terms, references and edition copies', async ({
  page
}) => {
  const {eid} = await open(page);
  const style = page.getByRole('textbox', {name: 'Style and voice', exact: true});
  await page.getByLabel('Collection name', {exact: true}).fill('Working terminology');
  await style.fill('Use plain English.');
  await save(page, 1);
  // Created, the collection is the one the Glossary shows. An unapplied guidelines change and the terms added in the
  // Glossary are one draft, kept through both panel switches and a reload until it is applied.
  await style.fill('Use plain, precise English.');
  await expect(page.locator('.policy-save-status')).toHaveText(
    'Changes saved · apply them to use them in translation.'
  );
  await menuCommand(page, 'Glossary');
  await glossaryTerms(page);
  await page.getByRole('button', {name: '+ Add term', exact: true}).click();
  await page.getByLabel('Tibetan term', {exact: true}).fill('བོད་');
  await page.getByLabel('Preferred translation', {exact: true}).fill('Tibetan');
  await page.getByLabel('Target language', {exact: true}).fill('en');
  await page.getByLabel('Aliases', {exact: true}).fill('bod');
  await page.getByRole('button', {name: 'Add reference', exact: true}).click();
  await page.getByLabel('Reference title', {exact: true}).fill('Terminology note');
  await page.getByLabel('Referenced passage', {exact: true}).fill('An exact supplied quotation.');
  await page.reload();
  await menuCommand(page, 'Glossary');
  await glossaryTerms(page);
  await page.locator('.glossary-entry summary').click();
  await expect(page.getByLabel('Aliases', {exact: true})).toHaveValue('bod');
  await expect(page.getByLabel('Referenced passage', {exact: true})).toHaveText(
    'An exact supplied quotation.'
  );
  await openGuidelines(page);
  await expect(style).toHaveText('Use plain, precise English.');
  await save(page, 2);
  const policyId = await page.getByLabel('Collection', {exact: true}).inputValue();
  const applied = (await (await page.request.get(`/api/policies/${policyId}/revisions/2`)).json()).policy;
  expect(applied.guidelines.style).toBe('Use plain, precise English.');
  expect(applied.entries.map((e: any) => e.aliases)).toEqual([['bod']]);
  await page.getByRole('button', {name: 'Duplicate collection', exact: true}).click();
  await page.getByLabel('Applies to', {exact: true}).selectOption('edition');
  await save(page, 1);
  const policies = await (await page.request.get('/api/policies')).json();
  const copy = policies.find((p: any) => p.name === 'Working terminology copy' && p.scope_id === eid);
  expect(copy.entries[0].references[0].passage).toBe('An exact supplied quotation.');
  expect(copy.guidelines.style).toBe('Use plain, precise English.');
  await page.getByRole('button', {name: 'Used by', exact: true}).click();
  await expect(page.getByRole('dialog', {name: 'Collection usage', exact: true})).toContainText(
    'Readable translation'
  );
});

test('Guidelines opens on the collection this project has in use, and a shared one only when chosen (weak spots E4)', async ({
  page
}) => {
  // A shared collection applies to every project: opened by default, writing here would change them all.
  const shared = await libraryCollection(page, 'shared-in-use');
  await open(page);
  const collection = page.getByLabel('Collection', {exact: true}),
    create = page.getByRole('button', {name: 'New collection', exact: true});
  await expect(collection.locator('option:checked')).toHaveText('New collection · not saved yet');
  await expect(create).toBeHidden();
  await expect(collection.locator(`option[value="${shared}"]`)).toHaveCount(1);
  await page.getByLabel('Collection name', {exact: true}).fill('Own instructions');
  await page.getByRole('textbox', {name: 'Style and voice', exact: true}).fill('Use plain English.');
  await save(page, 1);
  const own = await collection.inputValue();
  await page.reload();
  await openGuidelines(page);
  await expect(collection).toHaveValue(own);
  await expect(page.locator('.policy-save-status')).toHaveText('Saved revision 1');
  await expect(page.getByRole('textbox', {name: 'Style and voice', exact: true})).toHaveText(
    'Use plain English.'
  );
  await create.click();
  await expect(collection.locator('option:checked')).toHaveText('New collection · not saved yet');
  await expect(page.locator('.policy-save-status')).toHaveText('Not saved yet');
  await expect(create).toBeHidden();
});

test('Export collection from Guidelines keeps the unfinished rows saved in the collection table', async ({
  page
}) => {
  const {project} = await open(page);
  const policyId = 'table-' + crypto.randomUUID();
  expect(
    (
      await page.request.put(`/api/policies/${policyId}`, {
        headers: {...headers, 'X-Operation-Id': crypto.randomUUID()},
        data: {
          name: 'Table words',
          scope: 'project',
          scope_id: project.project.project_id,
          expected_revision: 0,
          entries: [{entry_id: 'word', headword: 'ཆོས་', preferred: 'Dharma', language: 'en'}],
          guidelines: {},
          active: true
        }
      })
    ).ok()
  ).toBeTruthy();
  expect(
    (
      await page.request.patch(`/api/policies/${policyId}/table`, {
        headers: {...headers, 'X-Operation-Id': crypto.randomUUID()},
        data: {
          operation_id: crypto.randomUUID(),
          client_id: 'fixture',
          language: 'en',
          patches: [
            {
              entry_id: 'unfinished',
              before: null,
              after: ['', '', 'Retained partial row', '', '', '', '', ''],
              after_id: null
            }
          ]
        }
      })
    ).ok()
  ).toBeTruthy();
  await page.reload();
  await openGuidelines(page);
  await page.getByLabel('Collection', {exact: true}).selectOption(policyId);
  await expect(page.getByLabel('Collection name', {exact: true})).toHaveValue('Table words');
  await page.getByRole('button', {name: 'Export collection', exact: true}).click();
  const download = page.waitForEvent('download');
  await page
    .getByRole('dialog', {name: 'Export collection', exact: true})
    .getByRole('button', {name: 'Download CSV', exact: true})
    .click();
  const csv = await readFile((await (await download).path())!, 'utf8');
  expect(csv).toContain('"ཆོས་","Dharma"');
  expect(csv).toContain('Retained partial row');
});

test('a recovered draft of a collection not created yet keeps its terms, and their undo, in Guidelines', async ({
  page
}) => {
  const {project, eid} = await open(page);
  const policyId = 'unsaved-' + crypto.randomUUID();
  expect(
    (
      await page.request.put('/api/policy-drafts/' + crypto.randomUUID(), {
        headers: {...headers, 'X-Operation-Id': crypto.randomUUID()},
        data: {
          client_id: 'earlier-window',
          project_id: project.project.project_id,
          translation_edition_id: eid,
          expected_sequence: 0,
          policy: {
            policy_id: policyId,
            name: 'Not created yet',
            scope: 'project',
            scope_id: project.project.project_id,
            revision: 0,
            entries: [{entry_id: 'term', headword: 'བོད་', preferred: 'Tibetan', language: 'en'}],
            guidelines: {},
            active: true
          }
        }
      })
    ).ok()
  ).toBeTruthy();
  await page.reload();
  await openGuidelines(page);
  await page.getByRole('button', {name: 'Recover unsaved changes', exact: true}).click();
  const modal = page.getByRole('dialog', {name: 'Recover unsaved changes', exact: true});
  await modal.getByRole('button', {name: /^Not created yet · library draft/}).click();
  await modal.getByRole('button', {name: 'Copy draft into this window', exact: true}).click();
  await expect(modal).toHaveCount(0);
  await expect(page.getByLabel('Collection name', {exact: true})).toHaveValue('Not created yet');
  await page.locator('.glossary-term-fields > summary').click();
  await page.locator('.glossary-entry summary').click();
  const preferred = page.getByLabel('Preferred translation', {exact: true});
  await preferred.fill('Tibetan language');
  await page.getByRole('button', {name: 'Undo change', exact: true}).click();
  // The Glossary shows saved collections only, so the undone term stays in view here.
  await expect(preferred).toHaveValue('Tibetan');
  await expect(page.getByRole('textbox', {name: 'Style and voice', exact: true})).toBeVisible();
  await expect(page.locator('.fullscreen-view[data-view=glossary]')).toHaveCount(0);
});

test('history compares complete retained policies, restores as a new revision and rejects a stale restore', async ({
  page
}) => {
  await open(page);
  const style = page.getByRole('textbox', {name: 'Style and voice', exact: true});
  await style.fill('First style.');
  await save(page, 1);
  await style.fill('Second style.');
  await save(page, 2);
  await page.getByRole('button', {name: 'Revision history', exact: true}).click();
  const history = page.getByRole('dialog', {name: 'Collection revision history', exact: true});
  await history.getByRole('button', {name: /^Revision 1 ·/}).click();
  await expect(history).toContainText('First style.');
  await expect(history).toContainText('Second style.');
  await history.getByRole('button', {name: 'Restore as new revision', exact: true}).click();
  await expect(style).toHaveText('First style.');
  await expect(page.locator('.policy-save-status')).toHaveText('Saved revision 3');
  const policyId = await page.getByLabel('Collection', {exact: true}).inputValue();
  await page.getByRole('button', {name: 'Revision history', exact: true}).click();
  await history.getByRole('button', {name: /^Revision 2 ·/}).click();
  const p = (await (await page.request.get(`/api/policies/${policyId}/revisions/3`)).json()).policy;
  await page.request.put(`/api/policies/${policyId}`, {
    headers: {...headers, 'X-Operation-Id': crypto.randomUUID()},
    data: {
      name: p.name,
      scope: p.scope,
      scope_id: p.scope_id,
      expected_revision: 3,
      entries: p.entries,
      guidelines: {...p.guidelines, style: 'Another window.'},
      active: true
    }
  });
  await history.getByRole('button', {name: 'Restore as new revision', exact: true}).click();
  await expect(page.getByText('This item changed since it was opened.', {exact: true})).toBeVisible();
  expect(
    (await (await page.request.get(`/api/policies/${policyId}/revisions/4`)).json()).policy.guidelines.style
  ).toBe('Another window.');
  await page.screenshot({path: 'test-results/policy-history.png'});
});

test('shared collection selection distinguishes all, none and selected and survives reload', async ({
  page
}) => {
  const {project, eid} = await open(page);
  const policyId = 'shared-' + crypto.randomUUID();
  expect(
    (
      await page.request.put(`/api/policies/${policyId}`, {
        headers: {...headers, 'X-Operation-Id': crypto.randomUUID()},
        data: {name: policyId, scope: 'global'}
      })
    ).ok()
  ).toBeTruthy();
  await menuCommand(page, 'Glossary');
  await glossaryAdvanced(page);
  await page.getByText('Shared collections for this project', {exact: true}).click();
  await page.getByLabel('Shared collection selection', {exact: true}).selectOption('selected');
  await page.getByLabel(policyId, {exact: true}).uncheck();
  await page.getByRole('button', {name: 'Apply shared collections', exact: true}).click();
  await expect
    .poll(
      async () => (await (await page.request.get(`/api/editions/${eid}/policy-context`)).json()).selection
    )
    .not.toContain(policyId);
  await page.reload();
  await menuCommand(page, 'Glossary');
  await glossaryAdvanced(page);
  await page.getByText('Shared collections for this project', {exact: true}).click();
  await expect(page.getByLabel('Shared collection selection', {exact: true})).toHaveValue('selected');
  await page.getByLabel(policyId, {exact: true}).check();
  await page.getByRole('button', {name: 'Apply shared collections', exact: true}).click();
  await expect
    .poll(
      async () =>
        (await (await page.request.get(`/api/policies/${policyId}/usage`)).json()).editions.filter(
          (e: any) => e.project_id === project.project.project_id
        ).length
    )
    .toBe(2);
  await page.getByText('Shared collections for this project', {exact: true}).click();
  await page.getByLabel('Shared collection selection', {exact: true}).selectOption('all');
  await page.getByRole('button', {name: 'Apply shared collections', exact: true}).click();
  await expect
    .poll(
      async () => (await (await page.request.get(`/api/editions/${eid}/policy-context`)).json()).selection
    )
    .toBeNull();
});

test('a delayed policy save cannot replace another panel or edition', async ({page}) => {
  const {project, eid: current} = await open(page);
  await page
    .getByRole('textbox', {name: 'Style and voice', exact: true})
    .fill('The original edition policy.');
  let release!: () => void;
  const held = new Promise<void>(resolve => {
    release = resolve;
  });
  let received!: () => void;
  const sent = new Promise<void>(resolve => {
    received = resolve;
  });
  await page.route('**/api/policy-drafts/*/apply', async route => {
    const response = await route.fetch();
    received();
    await held;
    await route.fulfill({response});
  });
  await page.getByRole('button', {name: 'Apply changes', exact: true}).click();
  await sent;
  const other = project.editions.find(
    (e: any) => e.translation_edition_id !== current
  ).translation_edition_id;
  // Leave Guidelines while the save is in flight, then move to another edition's passage notes.
  await page.getByRole('button', {name: 'Close Guidelines', exact: true}).click();
  release();
  await expect(page.getByText('Changes applied.', {exact: true})).toBeVisible();
  await expect(page.locator('.fullscreen-view')).toHaveCount(0);
  await page.getByLabel('Translation edition', {exact: true}).selectOption(other);
  const row = page.locator('[data-segment="1"]');
  await row.hover();
  await row.getByRole('button', {name: 'Review', exact: true}).click();
  await expect(page.getByRole('tab', {name: /^Review/})).toHaveAttribute('aria-selected', 'true');
  await expect(page.locator('.policy-pane')).toHaveCount(0);
});

test('a delayed policy load stays out of the panel opened afterwards', async ({page}) => {
  await open(page);
  await page.getByRole('button', {name: 'Close Guidelines', exact: true}).click();
  let release!: () => void;
  const held = new Promise<void>(resolve => {
    release = resolve;
  });
  let received!: () => void;
  const sent = new Promise<void>(resolve => {
    received = resolve;
  });
  await page.route('**/api/projects/*/glossary?edition_id=*', async route => {
    const response = await route.fetch();
    received();
    await held;
    await route.fulfill({response});
  });
  // Leave the Glossary view while it is still loading, for a passage's notes.
  await menuCommand(page, 'Glossary');
  await sent;
  await page.keyboard.press('Escape');
  await expect(page.locator('.fullscreen-view')).toHaveCount(0);
  const row = page.locator('[data-segment="1"]');
  await row.hover();
  await row.getByRole('button', {name: 'Review', exact: true}).click();
  const delivered = page.waitForResponse(r => r.url().includes('/glossary?edition_id='));
  release();
  await delivered;
  await expect(page.locator('.policy-pane')).toHaveCount(0);
  await expect(page.getByRole('tab', {name: /^Review/})).toHaveAttribute('aria-selected', 'true');
});

test('a stale policy save retains the local draft for comparison and recovery', async ({page}) => {
  await open(page);
  const style = page.getByRole('textbox', {name: 'Style and voice', exact: true});
  await style.fill('Accepted initial policy.');
  await save(page, 1);
  const policyId = await page.getByLabel('Collection', {exact: true}).inputValue();
  const p = (await (await page.request.get(`/api/policies/${policyId}/revisions/1`)).json()).policy;
  await style.fill('My uncommitted policy.');
  await page.request.put(`/api/policies/${policyId}`, {
    headers: {...headers, 'X-Operation-Id': crypto.randomUUID()},
    data: {
      name: p.name,
      scope: p.scope,
      scope_id: p.scope_id,
      expected_revision: 1,
      entries: p.entries,
      guidelines: {...p.guidelines, style: 'Another window policy.'},
      active: true
    }
  });
  await page.getByRole('button', {name: 'Apply changes', exact: true}).click();
  await expect(page.getByText('This item changed since it was opened.', {exact: true})).toBeVisible();
  await expect(style).toHaveText('My uncommitted policy.');
  await page.reload();
  await openGuidelines(page);
  await expect(style).toHaveText('My uncommitted policy.');
  await page.getByRole('button', {name: 'Discard changes', exact: true}).click();
  await expect(style).toHaveText('Another window policy.');
});

test('a lost policy-save acknowledgement replays the same operation after reload', async ({page}) => {
  await open(page);
  await page
    .getByRole('textbox', {name: 'Style and voice', exact: true})
    .fill('Recover the committed policy.');
  let policyId = '';
  await page.route('**/api/policy-drafts/*/apply', async route => {
    const response = await route.fetch();
    policyId = (await response.json()).policy.policy_id;
    await route.abort('failed');
  });
  await page.getByRole('button', {name: 'Apply changes', exact: true}).click();
  await expect(page.getByText('Failed to fetch', {exact: true})).toBeVisible();
  await page.unroute('**/api/policy-drafts/*/apply');
  await page.reload();
  await openGuidelines(page);
  await expect(page.getByRole('textbox', {name: 'Style and voice', exact: true})).toHaveText(
    'Recover the committed policy.'
  );
  await save(page, 1);
  expect((await (await page.request.get(`/api/policies/${policyId}/history`)).json()).items).toHaveLength(1);
});

test('policy recovery remains independent in two browser windows', async ({page, context}) => {
  const {project} = await open(page);
  await page.getByRole('textbox', {name: 'Style and voice', exact: true}).fill('Saved starting policy.');
  await save(page, 1);
  const policyId = await page.getByLabel('Collection', {exact: true}).inputValue();
  const second = await context.newPage();
  try {
    await second.goto('/');
    await chooseProject(second, new RegExp(project.project.title));
    await openGuidelines(second);
    // Guidelines opens on the collection in use. Choosing it again here would draw it again under the typing below; the
    // next test covers typing while a collection is drawn again.
    await expect(second.getByLabel('Collection', {exact: true})).toHaveValue(policyId);
    await second
      .getByRole('textbox', {name: 'Style and voice', exact: true})
      .fill('Second window unsaved policy.');
    await page
      .getByRole('textbox', {name: 'Style and voice', exact: true})
      .fill('First window accepted policy.');
    await save(page, 2);
    await second.reload();
    await openGuidelines(second);
    await expect(second.getByRole('textbox', {name: 'Style and voice', exact: true})).toHaveText(
      'Second window unsaved policy.'
    );
    await second.getByRole('button', {name: 'Apply changes', exact: true}).click();
    await expect(second.getByText('This item changed since it was opened.', {exact: true})).toBeVisible();
  } finally {
    await second.close();
  }
});

/** Holds the page's next read of this window's policy drafts: the read is answered, and the page takes the answer in
 * only once released, as holdAnswer below does for the library's answers. */
async function holdDraftRead(page: Page) {
  await page.evaluate(() => {
    const read = IDBObjectStore.prototype.getAll,
      state = window as unknown as {draftRead: {held: boolean; release: () => void}};
    let release!: () => void;
    const released = new Promise<void>(resolve => (release = resolve));
    state.draftRead = {held: false, release};
    IDBObjectStore.prototype.getAll = function (
      this: IDBObjectStore,
      ...args: Parameters<IDBObjectStore['getAll']>
    ) {
      const request = read.apply(this, args);
      if (!this.transaction.db.name.includes('kanava-policy-drafts')) return request;
      IDBObjectStore.prototype.getAll = read;
      state.draftRead.held = true;
      let take: IDBRequest['onsuccess'] = null;
      Object.defineProperty(request, 'onsuccess', {get: () => take, set: handler => (take = handler)});
      request.addEventListener('success', event => void released.then(() => take?.call(request, event)));
      return request;
    };
  });
  return {
    held: () =>
      page.waitForFunction(() => (window as unknown as {draftRead: {held: boolean}}).draftRead.held),
    release: () =>
      page.evaluate(() => (window as unknown as {draftRead: {release: () => void}}).draftRead.release())
  };
}

test('a policy draft typed while Guidelines draws its collection again is kept', async ({page}) => {
  await open(page);
  const style = page.getByRole('textbox', {name: 'Style and voice', exact: true});
  await style.fill('Saved starting policy.');
  await save(page, 1);
  const policyId = await page.getByLabel('Collection', {exact: true}).inputValue();
  await page.reload();
  await openGuidelines(page);
  await expect(style).toHaveText('Saved starting policy.');
  // Choosing the collection again draws it again, after reading this window's drafts. Typing in the fields still shown
  // while that read is out starts the draft, which the collection drawn again continues.
  await style.evaluate(node => node.setAttribute('data-drawn-first', ''));
  const read = await holdDraftRead(page);
  await page.getByLabel('Collection', {exact: true}).selectOption(policyId);
  await read.held();
  await page.locator('[data-drawn-first]').fill('Typed while the collection was read.');
  await read.release();
  await expect(page.locator('[data-drawn-first]')).toHaveCount(0);
  await expect(style).toHaveText('Typed while the collection was read.');
  await expect(page.locator('.policy-save-status')).toHaveText(
    'Changes saved · apply them to use them in translation.'
  );
  await page.reload();
  await openGuidelines(page);
  await expect(style).toHaveText('Typed while the collection was read.');
});

// Review follow-up for #242 (#244).
const unavailable = (message: string) => ({
  status: 503,
  contentType: 'application/json',
  body: JSON.stringify({code: 'UNAVAILABLE', message})
});
/** A GET the library answers at once whose answer reaches the page only when released (#268), or that then fails. */
async function holdAnswer(page: Page, path: string, failure?: string) {
  let release!: () => void,
    arrived!: () => void,
    holding = true;
  const held = new Promise<void>(r => (release = r)),
    sent = new Promise<void>(r => (arrived = r));
  await page.route(
    url => url.pathname === path,
    async route => {
      if (route.request().method() !== 'GET' || !holding) return route.fallback();
      holding = false;
      const response = failure === undefined ? await route.fetch() : null;
      arrived();
      await held;
      await route.fulfill(response ? {response} : unavailable(failure!));
    }
  );
  return {path, sent, release};
}
/** Releases held answers, then waits until the page has read each and run what it set off (#271). */
async function released(page: Page, ...answers: {path: string; release: () => void}[]) {
  const read = await Promise.all(answers.map(answer => answersRead(page, answer.path)));
  for (const answer of answers) answer.release();
  for (const [index, answer] of answers.entries()) await answersTaken(page, answer.path, read[index] + 1);
}
async function sharedSection(page: Page) {
  await menuCommand(page, 'Glossary');
  await glossaryAdvanced(page);
  const shared = page.locator('.shared-collections');
  return {
    shared,
    summary: shared.locator(':scope > summary'),
    mode: shared.getByLabel('Shared collection selection', {exact: true})
  };
}
async function libraryCollection(page: Page, prefix: string) {
  const policyId = prefix + '-' + crypto.randomUUID();
  expect(
    (
      await page.request.put(`/api/policies/${policyId}`, {
        headers: {...headers, 'X-Operation-Id': crypto.randomUUID()},
        data: {name: policyId, scope: 'global'}
      })
    ).ok()
  ).toBeTruthy();
  return policyId;
}

test('Shared collections changed and changed back read the Library again when they open', async ({page}) => {
  await open(page);
  await libraryCollection(page, 'shared');
  const {shared, summary, mode} = await sharedSection(page);
  await summary.click();
  await mode.selectOption('selected');
  await mode.selectOption('all');
  await summary.click();
  const later = await libraryCollection(page, 'later');
  // Opening again reads the Library: the new collection is among the choices once that read lands.
  await summary.click();
  await expect(shared.getByLabel(later, {exact: true})).toHaveCount(1);
  await mode.selectOption('selected');
  await expect(shared.getByLabel(later, {exact: true})).toBeVisible();
});

test('Shared collections applied before a failed read hold the saved selection, so they read the Library again', async ({
  page
}) => {
  const {eid} = await open(page);
  const first = await libraryCollection(page, 'shared'),
    later = await libraryCollection(page, 'later');
  const {shared, summary, mode} = await sharedSection(page);
  await summary.click();
  await mode.selectOption('selected');
  await shared.getByLabel(later, {exact: true}).uncheck();
  let failing = true;
  await page.route(
    url => url.pathname === `/api/editions/${eid}/policy-context`,
    route => {
      if (!failing) return route.continue();
      failing = false;
      return route.fulfill({
        status: 503,
        contentType: 'application/json',
        body: JSON.stringify({code: 'UNAVAILABLE', message: 'The policy context could not be read.'})
      });
    }
  );
  await shared.getByRole('button', {name: 'Apply shared collections', exact: true}).click();
  await expect(page.getByText('The policy context could not be read.', {exact: true})).toBeVisible();
  const selection = (await (await page.request.get(`/api/editions/${eid}/policy-context`)).json()).selection;
  expect(selection).toContain(first);
  expect(selection).not.toContain(later);
  await summary.click();
  const third = await libraryCollection(page, 'third');
  await summary.click();
  await expect(shared.getByLabel(third, {exact: true})).toBeVisible();
  await expect(shared.getByLabel(later, {exact: true})).not.toBeChecked();
});

test('Shared collections opened again while an earlier read is pending show what the Library holds now', async ({
  page
}) => {
  await countAnswers(page);
  const {eid} = await open(page);
  const {shared, summary, mode} = await sharedSection(page);
  // Both halves of the first read are held, so neither settles it before the check (#271).
  const library = await holdAnswer(page, '/api/policies'),
    selection = await holdAnswer(page, `/api/editions/${eid}/policy-context`);
  try {
    await summary.click();
    await library.sent;
    await selection.sent;
    await summary.click();
    const later = await libraryCollection(page, 'later');
    // Opened again, the section reads anew and the new collection is a choice. The controls stay untouched, so only the
    // order of the reads keeps the earlier one, released now, from filling the section (#264, #266, #268).
    await summary.click();
    await expect(shared.getByLabel(later, {exact: true})).toHaveCount(1);
    await released(page, library, selection);
    await expect(shared.getByLabel(later, {exact: true})).toHaveCount(1);
    await mode.selectOption('selected');
    await expect(shared.getByLabel(later, {exact: true})).toBeVisible();
  } finally {
    library.release();
    selection.release();
  }
});

test('Export collection from Guidelines without a draft exports the collection table as saved now', async ({
  page
}) => {
  const {project} = await open(page);
  const policyId = 'table-' + crypto.randomUUID();
  expect(
    (
      await page.request.put(`/api/policies/${policyId}`, {
        headers: {...headers, 'X-Operation-Id': crypto.randomUUID()},
        data: {
          name: 'Table words',
          scope: 'project',
          scope_id: project.project.project_id,
          expected_revision: 0,
          entries: [{entry_id: 'word', headword: 'ཆོས་', preferred: 'Dharma', language: 'en'}],
          guidelines: {},
          active: true
        }
      })
    ).ok()
  ).toBeTruthy();
  await page.reload();
  await openGuidelines(page);
  await page.getByLabel('Collection', {exact: true}).selectOption(policyId);
  await expect(page.getByLabel('Collection name', {exact: true})).toHaveValue('Table words');
  await expect(page.locator('.policy-save-status')).toHaveText('Saved revision 1');
  // Another window completes a row in the table and starts another.
  expect(
    (
      await page.request.patch(`/api/policies/${policyId}/table`, {
        headers: {...headers, 'X-Operation-Id': crypto.randomUUID()},
        data: {
          operation_id: crypto.randomUUID(),
          client_id: 'fixture',
          language: 'en',
          patches: [
            {
              entry_id: 'completed',
              before: null,
              after: ['བོད་', 'Tibetan', '', '', '', '', '', ''],
              after_id: null
            },
            {
              entry_id: 'started',
              before: null,
              after: ['', '', 'Started in another window', '', '', '', '', ''],
              after_id: null
            }
          ]
        }
      })
    ).ok()
  ).toBeTruthy();
  await page.getByRole('button', {name: 'Export collection', exact: true}).click();
  const download = page.waitForEvent('download');
  await page
    .getByRole('dialog', {name: 'Export collection', exact: true})
    .getByRole('button', {name: 'Download CSV', exact: true})
    .click();
  const csv = await readFile((await (await download).path())!, 'utf8');
  expect(csv).toContain('"ཆོས་","Dharma"');
  expect(csv).toContain('"བོད་","Tibetan"');
  expect(csv).toContain('Started in another window');
});

// Review follow-ups for #263 (#264, #266).
test('Shared collections never take back a read that started before their selection was applied', async ({
  page
}) => {
  await countAnswers(page);
  const {eid} = await open(page);
  const first = await libraryCollection(page, 'shared');
  const {shared, summary, mode} = await sharedSection(page);
  await summary.click();
  await expect(mode).toHaveValue('all');
  await summary.click();
  // The read that follows applying fails, so the section stays as it is.
  let failing = false;
  await page.route(
    url => url.pathname === `/api/editions/${eid}/policy-context`,
    route => {
      if (!failing) return route.fallback();
      failing = false;
      return route.fulfill({
        status: 503,
        contentType: 'application/json',
        body: JSON.stringify({code: 'UNAVAILABLE', message: 'The policy context could not be read.'})
      });
    }
  );
  // Opened again, the section reads the Library and the selection, both answered before anything is applied and held
  // while the selection shown is changed and applied (#268).
  const library = await holdAnswer(page, '/api/policies'),
    selection = await holdAnswer(page, `/api/editions/${eid}/policy-context`);
  try {
    await summary.click();
    await library.sent;
    await selection.sent;
    failing = true;
    await mode.selectOption('selected');
    await shared.getByLabel(first, {exact: true}).uncheck();
    await shared.getByRole('button', {name: 'Apply shared collections', exact: true}).click();
    await expect(page.getByText('The policy context could not be read.', {exact: true})).toBeVisible();
    await released(page, library, selection);
    await expect(mode).toHaveValue('selected');
    await expect(shared.getByLabel(first, {exact: true})).not.toBeChecked();
  } finally {
    library.release();
    selection.release();
  }
});

test("Export collection from Guidelines with a draft exports the draft's terms and the table's unfinished rows", async ({
  page
}) => {
  const {project} = await open(page);
  const policyId = 'drafted-' + crypto.randomUUID();
  expect(
    (
      await page.request.put(`/api/policies/${policyId}`, {
        headers: {...headers, 'X-Operation-Id': crypto.randomUUID()},
        data: {
          name: 'Drafted words',
          scope: 'project',
          scope_id: project.project.project_id,
          expected_revision: 0,
          entries: [{entry_id: 'word', headword: 'ཆོས་', preferred: 'Dharma', language: 'en'}],
          guidelines: {},
          active: true
        }
      })
    ).ok()
  ).toBeTruthy();
  expect(
    (
      await page.request.patch(`/api/policies/${policyId}/table`, {
        headers: {...headers, 'X-Operation-Id': crypto.randomUUID()},
        data: {
          operation_id: crypto.randomUUID(),
          client_id: 'fixture',
          language: 'en',
          patches: [
            {
              entry_id: 'unfinished',
              before: null,
              after: ['', '', 'Retained partial row', '', '', '', '', ''],
              after_id: null
            }
          ]
        }
      })
    ).ok()
  ).toBeTruthy();
  // The term is changed in the Glossary's Collection settings; Guidelines continue that draft.
  await page.reload();
  await menuCommand(page, 'Glossary');
  await expect(page.getByLabel('Glossary collection', {exact: true})).toHaveValue(policyId);
  await glossaryTerms(page);
  await page.locator('.glossary-entry summary').click();
  await page.getByLabel('Preferred translation', {exact: true}).fill('Dharma teaching');
  await expect(page.locator('.policy-save-status')).toHaveText(
    'Changes saved · apply them to use them in translation.'
  );
  await openGuidelines(page);
  await expect(page.getByLabel('Collection name', {exact: true})).toHaveValue('Drafted words');
  await expect(page.locator('.policy-save-status')).toHaveText(
    'Changes saved · apply them to use them in translation.'
  );
  await page.getByRole('button', {name: 'Export collection', exact: true}).click();
  const download = page.waitForEvent('download');
  await page
    .getByRole('dialog', {name: 'Export collection', exact: true})
    .getByRole('button', {name: 'Download CSV', exact: true})
    .click();
  const csv = await readFile((await (await download).path())!, 'utf8');
  expect(csv).toContain('"ཆོས་","Dharma teaching"');
  expect(csv).not.toContain('"ཆོས་","Dharma"');
  expect(csv).toContain('Retained partial row');
});

test('Export collection from Guidelines exports the draft it was asked for while a switch of collection finishes', async ({
  page
}) => {
  const {project} = await open(page);
  const pid = project.project.project_id,
    drafted = 'drafted-' + crypto.randomUUID(),
    other = 'other-' + crypto.randomUUID();
  for (const [policyId, name, entries] of [
    [drafted, 'Drafted words', [{entry_id: 'word', headword: 'ཆོས་', preferred: 'Dharma', language: 'en'}]],
    [other, 'Other words', []]
  ] as const)
    expect(
      (
        await page.request.put(`/api/policies/${policyId}`, {
          headers: {...headers, 'X-Operation-Id': crypto.randomUUID()},
          data: {
            name,
            scope: 'project',
            scope_id: pid,
            expected_revision: 0,
            entries,
            guidelines: {},
            active: true
          }
        })
      ).ok()
    ).toBeTruthy();
  expect(
    (
      await page.request.put(`/api/projects/${pid}/glossary`, {
        headers: {...headers, 'X-Operation-Id': crypto.randomUUID()},
        data: {expected_version: 0, collection_id: drafted}
      })
    ).ok()
  ).toBeTruthy();
  // The term is changed in the Glossary's Collection settings; Guidelines continue that draft.
  await page.reload();
  await menuCommand(page, 'Glossary');
  await expect(page.getByLabel('Glossary collection', {exact: true})).toHaveValue(drafted);
  await glossaryTerms(page);
  await page.locator('.glossary-entry summary').click();
  await page.getByLabel('Preferred translation', {exact: true}).fill('Dharma teaching');
  await expect(page.locator('.policy-save-status')).toHaveText(
    'Changes saved · apply them to use them in translation.'
  );
  await openGuidelines(page);
  await expect(page.getByLabel('Collection name', {exact: true})).toHaveValue('Drafted words');
  // Switching to the other collection first saves the draft's latest change; that save is held while Export is opened.
  let release!: () => void,
    arrived!: () => void,
    holding = false;
  const held = new Promise<void>(r => (release = r)),
    sent = new Promise<void>(r => (arrived = r));
  await page.route('**/api/policy-drafts/*', async route => {
    if (route.request().method() !== 'PUT' || !holding) return route.continue();
    holding = false;
    const response = await route.fetch();
    arrived();
    await held;
    await route.fulfill({response});
  });
  try {
    await page.getByRole('textbox', {name: 'Style and voice', exact: true}).fill('Plain English.');
    holding = true;
    await page.getByLabel('Collection', {exact: true}).selectOption(other);
    await sent;
    await page.getByRole('button', {name: 'Export collection', exact: true}).click();
    release();
    await expect(page.getByLabel('Collection name', {exact: true})).toHaveValue('Other words');
    const download = page.waitForEvent('download');
    await page
      .getByRole('dialog', {name: 'Export collection', exact: true})
      .getByRole('button', {name: 'Download CSV', exact: true})
      .click();
    const csv = await readFile((await (await download).path())!, 'utf8');
    expect(csv).toContain('"ཆོས་","Dharma teaching"');
    expect(csv).not.toContain('"ཆོས་","Dharma"');
  } finally {
    release();
  }
});

// Review follow-up for #267 (#268).
test('Shared collections refreshed while an apply of their unchanged controls is refused show the selection saved elsewhere', async ({
  page
}) => {
  await countAnswers(page);
  const {project, eid} = await open(page);
  await libraryCollection(page, 'shared');
  const {shared, summary, mode} = await sharedSection(page);
  await summary.click();
  await expect(mode).toHaveValue('all');
  await summary.click();
  // Another window saves an explicit selection: none of the Library's collections.
  const version = (await (await page.request.get(`/api/editions/${eid}/policy-context`)).json())
    .selection_version;
  expect(
    (
      await page.request.put(`/api/projects/${project.project.project_id}/shared-policies`, {
        headers: {...headers, 'X-Operation-Id': crypto.randomUUID()},
        data: {expected_version: version, collection_ids: []}
      })
    ).ok()
  ).toBeTruthy();
  // Opened again, the section reads it, held while Apply sends the controls shown, which the library refuses as out of date.
  const library = await holdAnswer(page, '/api/policies'),
    selection = await holdAnswer(page, `/api/editions/${eid}/policy-context`);
  try {
    await summary.click();
    await library.sent;
    await selection.sent;
    await shared.getByRole('button', {name: 'Apply shared collections', exact: true}).click();
    await expect(page.getByText('Settings changed in another window.', {exact: true})).toBeVisible();
    await released(page, library, selection);
    await expect(mode).toHaveValue('selected');
  } finally {
    library.release();
    selection.release();
  }
  // With the selection now current, applying succeeds.
  await shared.getByRole('button', {name: 'Apply shared collections', exact: true}).click();
  await expect(
    page.getByText('Shared collections updated. Affected passages are flagged for review.', {exact: true})
  ).toBeVisible();
});

// Review follow-up for #269 (#271).
test('Shared collections report nothing of an earlier read that fails after their selection was applied', async ({
  page
}) => {
  await countAnswers(page);
  const {eid} = await open(page);
  const first = await libraryCollection(page, 'shared');
  const context = `/api/editions/${eid}/policy-context`,
    {shared, summary, mode} = await sharedSection(page);
  await summary.click();
  await expect(mode).toHaveValue('all');
  await summary.click();
  // The read that follows applying fails, so the section stays shown as it is.
  let failing = false;
  await page.route(
    url => url.pathname === context,
    route => {
      if (!failing) return route.fallback();
      failing = false;
      return route.fulfill(unavailable('The policy context could not be read.'));
    }
  );
  // Opened again, the section reads the Library and the selection; both are held, and the Library read fails once released.
  const library = await holdAnswer(page, '/api/policies', 'The earlier Library read failed.'),
    selection = await holdAnswer(page, context);
  try {
    await summary.click();
    await library.sent;
    await selection.sent;
    failing = true;
    await mode.selectOption('selected');
    await shared.getByLabel(first, {exact: true}).uncheck();
    await shared.getByRole('button', {name: 'Apply shared collections', exact: true}).click();
    await expect(page.getByText('The policy context could not be read.', {exact: true})).toBeVisible();
    await released(page, selection, library);
    await expect(page.getByText('The earlier Library read failed.', {exact: true})).toHaveCount(0);
    await expect(mode).toHaveValue('selected');
  } finally {
    library.release();
    selection.release();
  }
});
