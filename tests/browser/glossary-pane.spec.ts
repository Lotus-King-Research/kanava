import {readFile} from 'node:fs/promises';
import {test, expect, type Page} from '@playwright/test';
import {
  answersRead,
  answersTaken,
  chooseProject,
  collectionSettings,
  countAnswers,
  glossaryAdvanced,
  glossaryTerms,
  menuCommand
} from './navigation_helpers';
const headers = {'X-Kanava-Client': 'glossary-pane-test'};
async function open(page: Page) {
  const p = await (await page.request.post('/__test/alignment/project', {headers})).json();
  const id = 'glossary-' + crypto.randomUUID();
  await page.request.put(`/api/policies/${id}`, {
    headers: {...headers, 'X-Operation-Id': crypto.randomUUID()},
    data: {
      name: 'Project words',
      scope: 'project',
      scope_id: p.project.project_id,
      expected_revision: 0,
      entries: [],
      guidelines: {},
      active: true
    }
  });
  await page.goto('/');
  await chooseProject(page, new RegExp(p.project.title));
  await menuCommand(page, 'Glossary');
  await expect(page.getByLabel('Glossary collection', {exact: true})).toHaveValue(id);
  return {p, id};
}
const pane = (page: Page) => page.locator('.glossary-pane');

test('glossary is consistent and collection-first; help replaces only the pane content', async ({page}) => {
  await open(page);
  await expect(page.locator('.fullscreen-view .pane-header .pane-title')).toHaveText('Glossary');
  await expect(pane(page).getByLabel('Tibetan', {exact: true})).toBeVisible();
  await expect(pane(page).getByLabel('English', {exact: true})).toBeVisible();
  await expect(pane(page).getByLabel('Meaning and scope', {exact: true})).toBeHidden();
  await expect(pane(page).getByRole('button', {name: 'Edit collection', exact: true})).toBeVisible();
  await expect(pane(page).locator('.policy-editor')).toHaveCount(0);
  await page.getByRole('button', {name: 'About Glossary', exact: true}).click();
  await expect(pane(page).locator('.glossary-help')).toBeVisible();
  await expect(pane(page).locator('.glossary-content')).toBeHidden();
  await expect(pane(page)).toContainText('Choose once for the project');
  await expect(pane(page)).toContainText('Padma is reference material');
  await pane(page).getByRole('button', {name: 'Back to glossary', exact: true}).click();
  await expect(pane(page).getByLabel('Tibetan', {exact: true})).toBeVisible();
});

test('quick entry saves one word and optional fields; search opens that exact table row', async ({page}) => {
  const {id} = await open(page);
  await pane(page).getByLabel('Tibetan', {exact: true}).fill('ཀ་དག་');
  await pane(page).getByLabel('English', {exact: true}).fill('Primordial purity');
  await pane(page).getByRole('button', {name: 'More word details', exact: true}).click();
  await pane(page).getByLabel('Meaning and scope', {exact: true}).fill('Exact é notes.');
  await pane(page).getByRole('button', {name: 'Add word', exact: true}).click();
  await expect(pane(page).locator('.glossary-quick-status')).toHaveText('Word added · saved');
  const data = await (await page.request.get(`/api/policies/${id}/table`)).json();
  expect(data.rows).toHaveLength(1);
  expect(data.rows[0].cells.slice(0, 3)).toEqual(['ཀ་དག་', 'Primordial purity', 'Exact é notes.']);
  await pane(page).getByRole('searchbox', {name: 'Search glossary words', exact: true}).fill('PURITY');
  await expect(pane(page).locator('.glossary-word')).toHaveCount(1);
  await pane(page).getByRole('button', {name: 'Edit word in table', exact: true}).click();
  await expect(page.getByRole('textbox', {name: 'Tibetan row 1', exact: true})).toBeFocused();
  // The table closes to the Glossary, and Esc from there to the text.
  await page.getByRole('button', {name: 'Close glossary table', exact: true}).click();
  await expect(page.locator('.glossary-table-workspace')).toHaveCount(0);
  await expect(page.locator('.fullscreen-view[data-view=glossary]')).toBeVisible();
  await page.keyboard.press('Escape');
  await expect(page.getByRole('textbox', {name: 'Translation passage 1', exact: true})).toHaveText(
    'Tibetan text.'
  );
});

test('Padma collections are visible without pretending unavailable files are installed', async ({page}) => {
  const {id, p} = await open(page);
  const menu = page.getByLabel('Glossary collection', {exact: true});
  expect(await menu.locator('option[value^="padma:"]').count()).toBe(21);
  await menu.selectOption('padma:mahavyutpatti');
  await expect(pane(page).locator('.glossary-collection-state')).toContainText('read-only');
  await expect(pane(page).locator('.glossary-collection-state')).toContainText('not installed');
  await expect(pane(page).getByRole('button', {name: 'Add word', exact: true})).toHaveCount(0);
  const eid = await page.getByLabel('Translation edition', {exact: true}).inputValue();
  expect(
    (
      await (
        await page.request.get(`/api/projects/${p.project.project_id}/glossary?edition_id=${eid}`)
      ).json()
    ).selected_id
  ).toBe(id);
  await menu.selectOption(id);
  await expect(pane(page).getByRole('button', {name: 'Add word', exact: true})).toBeVisible();
});

test('icon tooltip appears after half a second and dismisses on activation', async ({page}) => {
  await open(page);
  const info = page.getByRole('button', {name: 'About Glossary', exact: true});
  await info.hover();
  await page.waitForTimeout(300);
  await expect(page.getByRole('tooltip')).toBeHidden();
  await expect(page.getByRole('tooltip')).toHaveText('About Glossary');
  await expect(page.getByRole('tooltip')).toBeVisible();
  await info.click();
  await expect(page.getByRole('tooltip')).toBeHidden();
});

test('an uncertain quick addition replays once and keeps the next word being typed', async ({page}) => {
  const {id} = await open(page);
  let first = true;
  const operations: string[] = [];
  await page.route(`**/api/policies/${id}/table`, async route => {
    if (route.request().method() !== 'PATCH') return route.continue();
    operations.push(route.request().postDataJSON().operation_id);
    const response = await route.fetch();
    if (first) {
      first = false;
      return route.abort('failed');
    }
    await route.fulfill({response});
  });
  await pane(page).getByLabel('Tibetan', {exact: true}).fill('ཆོས་');
  await pane(page).getByLabel('English', {exact: true}).fill('Dharma');
  await pane(page).getByRole('button', {name: 'Add word', exact: true}).click();
  await expect(pane(page).locator('.glossary-quick-status')).toContainText('Addition unconfirmed.');
  await pane(page).getByLabel('English', {exact: true}).fill('A later rendering');
  await pane(page).getByRole('button', {name: 'Add word', exact: true}).click();
  await expect(pane(page).locator('.glossary-quick-status')).toHaveText('Word added · saved');
  expect(operations[0]).toBe(operations[1]);
  const data = await (await page.request.get(`/api/policies/${id}/table`)).json();
  expect(data.rows).toHaveLength(1);
  expect(data.rows[0].cells[1]).toBe('Dharma');
  await expect(pane(page).getByLabel('English', {exact: true})).toHaveValue('A later rendering');
});

test('creating a glossary selects it for the project and all-collection search stays attributed', async ({
  page
}) => {
  const {id, p} = await open(page);
  const keyword = 'Independent term ' + crypto.randomUUID();
  await pane(page).getByRole('button', {name: 'New collection', exact: true}).click();
  await page.getByLabel('Glossary name', {exact: true}).fill('Second glossary');
  await page.getByRole('button', {name: 'Create and use', exact: true}).click();
  await expect(page.locator('dialog[open]')).toHaveCount(0);
  const selected = await page.getByLabel('Glossary collection', {exact: true}).inputValue();
  expect(selected).not.toBe(id);
  await pane(page).getByLabel('Tibetan', {exact: true}).fill('ཆོས་');
  await pane(page).getByLabel('English', {exact: true}).fill(keyword);
  await pane(page).getByRole('button', {name: 'Add word', exact: true}).click();
  await expect(pane(page).locator('.glossary-quick-status')).toHaveText('Word added · saved');
  await page.reload();
  await menuCommand(page, 'Glossary');
  await expect(page.getByLabel('Glossary collection', {exact: true})).toHaveValue(selected);
  let release!: () => void, arrived!: () => void;
  const held = new Promise<void>(r => (release = r)),
    sent = new Promise<void>(r => (arrived = r));
  await page.route('**/api/projects/*/glossary', async route => {
    if (route.request().method() !== 'PUT') return route.continue();
    const response = await route.fetch();
    arrived();
    await held;
    await route.fulfill({response});
  });
  await page.getByLabel('Glossary collection', {exact: true}).selectOption(id);
  await sent;
  await pane(page).getByLabel('Search in', {exact: true}).selectOption('all');
  await pane(page).getByRole('searchbox', {name: 'Search glossary words', exact: true}).fill(keyword);
  release();
  await expect(pane(page).getByRole('searchbox', {name: 'Search glossary words', exact: true})).toHaveValue(
    keyword
  );
  await expect(pane(page).locator('.glossary-word')).toHaveCount(1);
  await expect(pane(page).locator('.glossary-word')).toContainText('Second glossary');
  const eid = await page.getByLabel('Translation edition', {exact: true}).inputValue();
  expect(
    (
      await (
        await page.request.get(`/api/projects/${p.project.project_id}/glossary?edition_id=${eid}`)
      ).json()
    ).selected_id
  ).toBe(id);
});

test('recovery link opens actionable recovery and incomplete rows continue safely in the table', async ({
  page
}) => {
  const {id, p} = await open(page);
  const eid = await page.getByLabel('Translation edition', {exact: true}).inputValue();
  await page.request.put('/api/policy-drafts/' + crypto.randomUUID(), {
    headers: {...headers, 'X-Operation-Id': crypto.randomUUID()},
    data: {
      client_id: 'earlier-window',
      project_id: p.project.project_id,
      translation_edition_id: eid,
      expected_sequence: 0,
      policy: {
        policy_id: id,
        name: 'Project words',
        scope: 'project',
        scope_id: p.project.project_id,
        revision: 1,
        entries: [
          {
            entry_id: 'unfinished',
            headword: '',
            preferred: '',
            language: '',
            definition: 'Do not lose this note.'
          }
        ],
        guidelines: {},
        active: true
      }
    }
  });
  await page.reload();
  await menuCommand(page, 'Glossary');
  await pane(page)
    .getByRole('button', {name: /unfinished draft.*Review and recover/})
    .first()
    .click();
  const modal = page.getByRole('dialog', {name: 'Recover unsaved changes', exact: true});
  await expect(modal).toBeVisible();
  await modal.getByRole('button', {name: /Project words · library draft/}).click();
  await modal.getByRole('button', {name: 'Copy draft into this window', exact: true}).click();
  await expect(modal).toHaveCount(0);
  // Opening the table never applies a draft: the recovered one is applied in Collection settings first.
  await pane(page).getByRole('button', {name: 'Edit collection', exact: true}).click();
  await expect(
    page.getByText('Apply or discard the draft in Collection settings before editing the collection table.', {
      exact: true
    })
  ).toBeVisible();
  await expect(page.locator('.glossary-table-workspace')).toHaveCount(0);
  await page.locator('.glossary-settings').getByRole('button', {name: 'Apply changes', exact: true}).click();
  await expect(page.locator('.policy-save-status')).toHaveText('Saved revision 2');
  await pane(page).getByRole('button', {name: 'Edit collection', exact: true}).click();
  await expect(page.getByRole('textbox', {name: 'Meaning and scope row 1', exact: true})).toHaveValue(
    'Do not lose this note.'
  );
  await page.getByRole('textbox', {name: 'Tibetan row 1', exact: true}).fill('ཆོས་');
  await page.getByRole('textbox', {name: 'English row 1', exact: true}).fill('Dharma');
  await expect(page.locator('.glossary-table-status')).toHaveText('All changes saved');
});

test('Enter adds a complete word and rejected input can be corrected without a stuck retry', async ({
  page
}) => {
  const {id} = await open(page);
  let reject = true;
  const operations: string[] = [];
  await page.route(`**/api/policies/${id}/table`, async route => {
    if (route.request().method() !== 'PATCH') return route.continue();
    operations.push(route.request().postDataJSON().operation_id);
    if (reject) {
      reject = false;
      return route.fulfill({
        status: 422,
        contentType: 'application/json',
        body: JSON.stringify({code: 'SCHEMA_INVALID', message: 'Correct this word before adding it.'})
      });
    }
    await route.continue();
  });
  const tibetan = pane(page).getByLabel('Tibetan', {exact: true}),
    english = pane(page).getByLabel('English', {exact: true});
  await tibetan.fill('ཆོས་');
  await tibetan.press('Enter');
  await expect(english).toBeFocused();
  await english.fill('First attempt');
  await english.press('Enter');
  await expect(pane(page).locator('.glossary-quick-status')).toContainText('Check the fields');
  await english.fill('Corrected rendering');
  await english.press('Enter');
  await expect(pane(page).locator('.glossary-quick-status')).toHaveText('Word added · saved');
  expect(operations).toHaveLength(2);
  expect(operations[0]).not.toBe(operations[1]);
  const table = await (await page.request.get(`/api/policies/${id}/table`)).json();
  expect(table.rows).toHaveLength(1);
  expect(table.rows[0].cells[1]).toBe('Corrected rendering');
});

test('duplicating a collection with unfinished rows replays one atomic creation after a lost response', async ({
  page
}) => {
  const {id, p: project} = await open(page);
  await page.request.patch(`/api/policies/${id}/table`, {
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
  });
  await pane(page).getByRole('button', {name: 'Advanced', exact: true}).click();
  await pane(page).getByRole('button', {name: 'Duplicate collection', exact: true}).click();
  let first = true;
  const operations: string[] = [];
  await page.route('**/glossary/collections', async route => {
    operations.push(route.request().headers()['x-operation-id']);
    const response = await route.fetch();
    if (first) {
      first = false;
      await route.abort();
    } else await route.fulfill({response});
  });
  const modal = page.getByRole('dialog', {name: 'Duplicate collection', exact: true});
  await modal.getByRole('button', {name: 'Duplicate and use', exact: true}).click();
  await expect(modal.getByRole('button', {name: 'Duplicate and use', exact: true})).toBeEnabled();
  await modal.getByRole('button', {name: 'Duplicate and use', exact: true}).click();
  await expect(modal).toHaveCount(0);
  expect(operations).toHaveLength(2);
  expect(operations[0]).toBe(operations[1]);
  const destination = await page.getByLabel('Glossary collection', {exact: true}).inputValue();
  expect(destination).not.toBe(id);
  const copy = await (await page.request.get(`/api/policies/${destination}/table`)).json();
  expect(copy.rows).toHaveLength(1);
  expect(copy.rows[0].cells[2]).toBe('Retained partial row');
  const policies = await (await page.request.get('/api/policies?summary=true')).json();
  expect(
    policies.filter(
      (p: {name: string; scope_id: string}) =>
        p.name === 'Project words copy' && p.scope_id === project.project.project_id
    )
  ).toHaveLength(1);
});

test('collection actions wait for selection saving before opening the table', async ({page}) => {
  const {id} = await open(page);
  let arrived!: () => void, release!: () => void;
  const sent = new Promise<void>(resolve => (arrived = resolve)),
    held = new Promise<void>(resolve => (release = resolve));
  await page.route('**/api/projects/*/glossary', async route => {
    if (route.request().method() !== 'PUT') return route.continue();
    const response = await route.fetch();
    arrived();
    await held;
    await route.fulfill({response});
  });
  try {
    await page.getByLabel('Glossary collection', {exact: true}).selectOption(id);
    await sent;
    const table = pane(page).getByRole('button', {name: 'Edit collection', exact: true});
    await expect(table).toBeDisabled();
    const click = table.click();
    release();
    await click;
    await expect(page.locator('.glossary-table-workspace')).toBeVisible();
  } finally {
    release();
  }
});

test('the Glossary is one editor: each collection action once, for the collection its menu shows', async ({
  page
}) => {
  const {id, p} = await open(page);
  const place = page.locator('.fullscreen-view[data-view=glossary]');
  await page.request.patch(`/api/policies/${id}/table`, {
    headers: {...headers, 'X-Operation-Id': crypto.randomUUID()},
    data: {
      operation_id: crypto.randomUUID(),
      client_id: 'fixture',
      language: 'en',
      patches: [
        {entry_id: 'word', before: null, after: ['ཆོས་', 'Dharma', '', '', '', '', '', ''], after_id: null}
      ]
    }
  });
  await glossaryTerms(page);
  for (const name of [
    'New collection',
    'Edit collection',
    'Duplicate collection',
    'Import collection',
    'Export collection',
    'Used by',
    'Revision history',
    'Recover unsaved changes',
    'Apply changes',
    '+ Add term'
  ])
    await expect(place.getByRole('button', {name, exact: true})).toHaveCount(1);
  await expect(place.getByText('Shared collections for this project', {exact: true})).toHaveCount(1);
  // One collection menu: Collection settings follow it and have none of their own.
  await expect(place.getByLabel('Collection', {exact: true})).toHaveCount(0);
  await expect(place.getByLabel('Collection name', {exact: true})).toHaveValue('Project words');
  await expect(place.getByLabel('Applies to', {exact: true})).toHaveValue('project');
  await expect(place.getByLabel('Collection active', {exact: true})).toBeChecked();
  // Export collection offers both forms.
  const modal = page.getByRole('dialog', {name: 'Export collection', exact: true});
  await place.getByRole('button', {name: 'Export collection', exact: true}).click();
  const csv = page.waitForEvent('download');
  await modal.getByRole('button', {name: 'Download CSV', exact: true}).click();
  const table = await csv;
  expect(table.suggestedFilename()).toBe('Project words.csv');
  expect(await readFile((await table.path())!, 'utf8')).toContain('"ཆོས་","Dharma"');
  await expect(modal).toHaveCount(0);
  await place.getByRole('button', {name: 'Export collection', exact: true}).click();
  const json = page.waitForEvent('download');
  await modal.getByRole('button', {name: 'Download JSON', exact: true}).click();
  const whole = await json;
  expect(whole.suggestedFilename()).toBe('Project words.json');
  const exported = JSON.parse(await readFile((await whole.path())!, 'utf8'));
  expect(exported.name).toBe('Project words');
  expect(exported.entries.map((e: {preferred: string}) => e.preferred)).toEqual(['Dharma']);
  expect(exported.guidelines).toBeDefined();
  // Both kinds of recovery are in Recover unsaved changes.
  await place.getByRole('button', {name: 'Recover unsaved changes', exact: true}).click();
  const recovery = page.getByRole('dialog', {name: 'Recover unsaved changes', exact: true});
  await expect(recovery.getByRole('button', {name: 'Recovery history', exact: true})).toBeVisible();
  await recovery.getByRole('button', {name: 'Close', exact: true}).click();
  // An import shows the collection it made without choosing it for the project, and offers its use. This project uses
  // only the Library collections it selects, none yet, so a Library collection imported here applies once it is used.
  const eid = await page.getByLabel('Translation edition', {exact: true}).inputValue();
  const selected = async () =>
    (
      await (
        await page.request.get(`/api/projects/${p.project.project_id}/glossary?edition_id=${eid}`)
      ).json()
    ).selected_id;
  expect(
    (
      await page.request.put(`/api/projects/${p.project.project_id}/glossary`, {
        headers: {...headers, 'X-Operation-Id': crypto.randomUUID()},
        data: {expected_version: 0, collection_id: id}
      })
    ).ok()
  ).toBeTruthy();
  expect(
    (
      await page.request.put(`/api/projects/${p.project.project_id}/shared-policies`, {
        headers: {...headers, 'X-Operation-Id': crypto.randomUUID()},
        data: {expected_version: 0, collection_ids: []}
      })
    ).ok()
  ).toBeTruthy();
  const shared = place.locator('.shared-collections'),
    sharedSummary = shared.locator(':scope > summary');
  await sharedSummary.click();
  await expect(shared.getByLabel('Shared collection selection', {exact: true})).toHaveValue('selected');
  await sharedSummary.click();
  await place.getByRole('button', {name: 'Import collection', exact: true}).click();
  const importing = page.getByRole('dialog', {name: 'Import glossary or guidelines', exact: true});
  await importing.getByLabel('Paste glossary data', {exact: true}).fill('Tibetan,English\nབོད་,Tibetan');
  await importing.getByRole('button', {name: 'Inspect input', exact: true}).click();
  await importing.getByLabel('Map Tibetan term', {exact: true}).selectOption('Tibetan');
  await importing.getByLabel('Map Preferred translation', {exact: true}).selectOption('English');
  await importing.getByLabel('Imported collection name', {exact: true}).fill('Imported words');
  await importing.getByLabel('Import into', {exact: true}).selectOption('global');
  await importing.getByRole('button', {name: 'Preview import', exact: true}).click();
  await importing.getByRole('button', {name: 'Accept import', exact: true}).click();
  await expect(importing).toHaveCount(0);
  const menu = page.getByLabel('Glossary collection', {exact: true});
  await expect(menu.locator('option:checked')).toHaveText('Imported words');
  await expect(pane(page).locator('.glossary-collection-state')).toContainText(
    'Not in use for this project · 1 word'
  );
  await expect(place.getByLabel('Collection name', {exact: true})).toHaveValue('Imported words');
  // Importing chose nothing: the project keeps its glossary, and the import does not apply to this edition.
  expect(await selected()).toBe(id);
  await expect(
    place.getByText('This collection is not applied to this edition.', {exact: true})
  ).toBeVisible();
  // Shared collections, opened before the import, read the Library again: the imported collection is a choice.
  await sharedSummary.click();
  await expect(shared.getByLabel('Imported words', {exact: true})).toBeVisible();
  await sharedSummary.click();
  // Export collection exports the collection the menu shows, not the project's glossary.
  await place.getByRole('button', {name: 'Export collection', exact: true}).click();
  const importedCsv = page.waitForEvent('download');
  await modal.getByRole('button', {name: 'Download CSV', exact: true}).click();
  const importedTable = await importedCsv;
  expect(importedTable.suggestedFilename()).toBe('Imported words.csv');
  const importedRows = await readFile((await importedTable.path())!, 'utf8');
  expect(importedRows).toContain('"བོད་","Tibetan"');
  expect(importedRows).not.toContain('Dharma');
  await place.getByRole('button', {name: 'Export collection', exact: true}).click();
  const importedJson = page.waitForEvent('download');
  await modal.getByRole('button', {name: 'Download JSON', exact: true}).click();
  const importedWhole = await importedJson;
  expect(importedWhole.suggestedFilename()).toBe('Imported words.json');
  const importedCollection = JSON.parse(await readFile((await importedWhole.path())!, 'utf8'));
  expect(importedCollection.name).toBe('Imported words');
  expect(importedCollection.entries.map((e: {preferred: string}) => e.preferred)).toEqual(['Tibetan']);
  await pane(page).getByRole('button', {name: 'Use for this project', exact: true}).click();
  await expect(pane(page).locator('.glossary-collection-state')).toHaveText(
    'In use for this project · 1 word'
  );
  expect(await selected()).toBe(await menu.inputValue());
  // Collection settings are read again for the new use: the collection now applies to this edition.
  await expect(
    place.getByText(
      'Applied to this edition. Edition overrides take precedence over project and shared terms.',
      {exact: true}
    )
  ).toBeVisible();
  await expect(place.getByText('This collection is not applied to this edition.', {exact: true})).toHaveCount(
    0
  );
});

test('choosing a collection shows it in use, and an older read of the collections never brings back the earlier choice', async ({
  page
}) => {
  const {id, p} = await open(page);
  const second = 'second-' + crypto.randomUUID();
  const project = p.project.project_id;
  await page.request.patch(`/api/policies/${id}/table`, {
    headers: {...headers, 'X-Operation-Id': crypto.randomUUID()},
    data: {
      operation_id: crypto.randomUUID(),
      client_id: 'fixture',
      language: 'en',
      patches: [
        {entry_id: 'word', before: null, after: ['ཆོས་', 'Dharma', '', '', '', '', '', ''], after_id: null}
      ]
    }
  });
  expect(
    (
      await page.request.put(`/api/policies/${second}`, {
        headers: {...headers, 'X-Operation-Id': crypto.randomUUID()},
        data: {
          name: 'Second words',
          scope: 'project',
          scope_id: project,
          expected_revision: 0,
          entries: [],
          guidelines: {},
          active: true
        }
      })
    ).ok()
  ).toBeTruthy();
  expect(
    (
      await page.request.put(`/api/projects/${project}/glossary`, {
        headers: {...headers, 'X-Operation-Id': crypto.randomUUID()},
        data: {expected_version: 0, collection_id: id}
      })
    ).ok()
  ).toBeTruthy();
  await page.reload();
  await menuCommand(page, 'Glossary');
  const menu = page.getByLabel('Glossary collection', {exact: true}),
    state = pane(page).locator('.glossary-collection-state');
  await expect(menu).toHaveValue(id);
  await expect(state).toHaveText('In use for this project · 1 word');
  // Applying a draft reads the collections again; that read is held until the menu has chosen another collection.
  await collectionSettings(page);
  await page
    .locator('.glossary-settings')
    .getByLabel('Collection name', {exact: true})
    .fill('Project words, renamed');
  let holding = false,
    arrived!: () => void,
    release!: () => void;
  const sent = new Promise<void>(r => (arrived = r)),
    held = new Promise<void>(r => (release = r));
  await page.route(
    url => url.pathname === `/api/projects/${project}/glossary`,
    async route => {
      if (route.request().method() !== 'GET' || !holding) return route.continue();
      holding = false;
      const response = await route.fetch();
      arrived();
      await held;
      await route.fulfill({response});
    }
  );
  try {
    holding = true;
    await page
      .locator('.glossary-settings')
      .getByRole('button', {name: 'Apply changes', exact: true})
      .click();
    await sent;
    await menu.selectOption(second);
    // The chosen collection is in use at once: there is nothing to choose again.
    await expect(state).toHaveText('In use for this project · 0 words');
    await expect(pane(page).getByRole('button', {name: 'Use for this project', exact: true})).toHaveCount(0);
    const delivered = page.waitForResponse(
      response =>
        new URL(response.url()).pathname === `/api/projects/${project}/glossary` &&
        response.request().method() === 'GET'
    );
    release();
    await delivered;
  } finally {
    release();
  }
  await expect
    .poll(async () => (await (await page.request.get(`/api/policies/${id}/revisions/3`)).json()).policy?.name)
    .toBe('Project words, renamed');
  await expect(menu).toHaveValue(second);
  await expect(state).toHaveText('In use for this project · 0 words');
  // Copy word goes to the glossary the menu chose, not to the one the held read named.
  await pane(page).getByLabel('Search in', {exact: true}).selectOption('all');
  await pane(page).getByRole('searchbox', {name: 'Search glossary words', exact: true}).fill('Dharma');
  // Other tests' collections hold the same word; this one's carries the name applied above.
  await pane(page)
    .locator('.glossary-word')
    .filter({hasText: 'Project words, renamed'})
    .getByRole('button', {name: 'Copy word to selected glossary', exact: true})
    .click();
  await expect(menu).toHaveValue(second);
  await expect(pane(page).getByLabel('Tibetan', {exact: true})).toHaveValue('ཆོས་');
});

test('Edit collection waits for this window’s draft after a reload, before Collection settings have opened', async ({
  page
}) => {
  await open(page);
  await collectionSettings(page);
  await page
    .locator('.glossary-settings')
    .getByLabel('Collection name', {exact: true})
    .fill('Project words, renamed');
  await expect(page.locator('.policy-save-status')).toHaveText(
    'Changes saved · apply them to use them in translation.'
  );
  await page.reload();
  await menuCommand(page, 'Glossary');
  await expect(pane(page).getByRole('button', {name: 'Edit collection', exact: true})).toBeVisible();
  await expect(page.locator('.glossary-settings .policy-editor')).toHaveCount(0);
  await pane(page).getByRole('button', {name: 'Edit collection', exact: true}).click();
  await expect(
    page.getByText('Apply or discard the draft in Collection settings before editing the collection table.', {
      exact: true
    })
  ).toBeVisible();
  await expect(page.locator('.glossary-table-workspace')).toHaveCount(0);
  await expect(page.locator('.glossary-settings').getByLabel('Collection name', {exact: true})).toHaveValue(
    'Project words, renamed'
  );
});

test('a retired collection stays in the menu for its terms and settings, and is never put in use', async ({
  page
}) => {
  const {id, p} = await open(page);
  const retired = 'retired-' + crypto.randomUUID();
  expect(
    (
      await page.request.put(`/api/policies/${retired}`, {
        headers: {...headers, 'X-Operation-Id': crypto.randomUUID()},
        data: {
          name: 'Retired words',
          scope: 'project',
          scope_id: p.project.project_id,
          expected_revision: 0,
          entries: [{entry_id: 'old', headword: 'བོད་', preferred: 'Tibetan', aliases: ['bod']}],
          guidelines: {},
          active: false
        }
      })
    ).ok()
  ).toBeTruthy();
  await page.reload();
  await menuCommand(page, 'Glossary');
  const menu = page.getByLabel('Glossary collection', {exact: true});
  await expect(menu.locator(`option[value="${retired}"]`)).toBeEnabled();
  await menu.selectOption(retired);
  await expect(pane(page).locator('.glossary-collection-state')).toContainText('Retired · 1 word');
  await expect(pane(page).getByLabel('Tibetan', {exact: true})).toHaveCount(0);
  await expect(pane(page).getByRole('button', {name: 'Edit collection', exact: true})).toBeVisible();
  await glossaryTerms(page);
  await page.locator('.glossary-entry summary').click();
  await expect(page.getByLabel('Aliases', {exact: true})).toHaveValue('bod');
  await expect(page.getByLabel('Collection active', {exact: true})).not.toBeChecked();
  const eid = await page.getByLabel('Translation edition', {exact: true}).inputValue();
  expect(
    (
      await (
        await page.request.get(`/api/projects/${p.project.project_id}/glossary?edition_id=${eid}`)
      ).json()
    ).selected_id
  ).toBe(id);
});

// Review follow-up for #242 (#244).
/** A request held on its way back: `sent` once the library has answered it, `release` to deliver that answer. */
function hold() {
  let release!: () => void, arrived!: () => void;
  const until = new Promise<void>(r => (release = r)),
    sent = new Promise<void>(r => (arrived = r));
  return {until, sent, release, arrived};
}
async function twoCollections(page: Page) {
  const {id, p} = await open(page);
  const second = 'second-' + crypto.randomUUID();
  const project = p.project.project_id;
  expect(
    (
      await page.request.put(`/api/policies/${second}`, {
        headers: {...headers, 'X-Operation-Id': crypto.randomUUID()},
        data: {
          name: 'Second words',
          scope: 'project',
          scope_id: project,
          expected_revision: 0,
          entries: [],
          guidelines: {},
          active: true
        }
      })
    ).ok()
  ).toBeTruthy();
  expect(
    (
      await page.request.put(`/api/projects/${project}/glossary`, {
        headers: {...headers, 'X-Operation-Id': crypto.randomUUID()},
        data: {expected_version: 0, collection_id: id}
      })
    ).ok()
  ).toBeTruthy();
  await page.reload();
  await menuCommand(page, 'Glossary');
  const menu = page.getByLabel('Glossary collection', {exact: true});
  await expect(menu).toHaveValue(id);
  return {
    id,
    second,
    project,
    menu,
    state: pane(page).locator('.glossary-collection-state'),
    settings: page.locator('.glossary-settings')
  };
}
async function selectedFor(page: Page, project: string) {
  const eid = await page.getByLabel('Translation edition', {exact: true}).inputValue();
  return (await (await page.request.get(`/api/projects/${project}/glossary?edition_id=${eid}`)).json())
    .selected_id;
}

test('a redraw while a collection choice is under way never brings back an enabled menu on the earlier collection', async ({
  page
}) => {
  const {second, project, menu, state, settings} = await twoCollections(page);
  await collectionSettings(page);
  await settings.getByLabel('Collection name', {exact: true}).fill('Project words, renamed');
  await expect(settings.locator('.policy-save-status')).toHaveText(
    'Changes saved · apply them to use them in translation.'
  );
  // Applying is held until the menu's choice is under way, and the choice's own read of the collections is held too.
  const applying = hold(),
    reading = hold();
  let holdRead = false;
  await page.route('**/api/policy-drafts/*/apply', async route => {
    const response = await route.fetch();
    applying.arrived();
    await applying.until;
    await route.fulfill({response});
  });
  await page.route(
    url => url.pathname === `/api/projects/${project}/glossary`,
    async route => {
      if (route.request().method() !== 'GET' || !holdRead) return route.continue();
      holdRead = false;
      const response = await route.fetch();
      reading.arrived();
      await reading.until;
      await route.fulfill({response});
    }
  );
  try {
    await settings.getByRole('button', {name: 'Apply changes', exact: true}).click();
    await applying.sent;
    holdRead = true;
    await menu.selectOption(second);
    await reading.sent;
    // The applied revision reads the collections again meanwhile: the pane is not drawn again under the choice, so no
    // second choice can start on the earlier collection.
    applying.release();
    await expect(settings.locator('.policy-save-status')).toHaveText('Saved revision 2');
    await expect(menu).toBeDisabled();
    await expect(menu).toHaveValue(second);
    reading.release();
  } finally {
    applying.release();
    reading.release();
  }
  await expect(menu).toBeEnabled();
  await expect(menu).toHaveValue(second);
  await expect(state).toHaveText('In use for this project · 0 words');
  expect(await selectedFor(page, project)).toBe(second);
});

test('Use for this project shows the new use and draws Collection settings again when the collections cannot be read', async ({
  page
}) => {
  const {id, second, project, menu, state, settings} = await twoCollections(page);
  await menu.selectOption(second);
  await expect(state).toHaveText('In use for this project · 0 words');
  // Another window puts the first collection back in use; this one reads the collections again when it is shown again.
  expect(
    (
      await page.request.put(`/api/projects/${project}/glossary`, {
        headers: {...headers, 'X-Operation-Id': crypto.randomUUID()},
        data: {expected_version: 2, collection_id: id}
      })
    ).ok()
  ).toBeTruthy();
  await page.evaluate(() => {
    (document.activeElement as HTMLElement | null)?.blur();
    document.dispatchEvent(new Event('visibilitychange'));
  });
  await expect(state).toContainText('Not in use for this project · 0 words');
  await collectionSettings(page);
  await expect(settings.getByLabel('Collection name', {exact: true})).toHaveValue('Second words');
  let failing = true;
  await page.route(
    url => url.pathname === `/api/projects/${project}/glossary`,
    route => {
      if (route.request().method() !== 'GET' || !failing) return route.continue();
      failing = false;
      return route.fulfill({
        status: 503,
        contentType: 'application/json',
        body: JSON.stringify({code: 'UNAVAILABLE', message: 'The collections could not be read.'})
      });
    }
  );
  await pane(page).getByRole('button', {name: 'Use for this project', exact: true}).click();
  await expect(page.getByText('The collections could not be read.', {exact: true})).toBeVisible();
  expect(failing).toBe(false);
  await expect(state).toHaveText('In use for this project · 0 words');
  await expect(settings.getByLabel('Collection name', {exact: true})).toHaveValue('Second words');
  expect(await selectedFor(page, project)).toBe(second);
});

test('an import shows its collection even when another read of the collections overtakes its own', async ({
  page
}) => {
  const {p} = await open(page);
  const project = p.project.project_id,
    settings = page.locator('.glossary-settings'),
    place = page.locator('.fullscreen-view[data-view=glossary]');
  await collectionSettings(page);
  await settings.getByLabel('Collection name', {exact: true}).fill('Project words, renamed');
  await expect(settings.locator('.policy-save-status')).toHaveText(
    'Changes saved · apply them to use them in translation.'
  );
  const applying = hold(),
    reading = hold();
  let holdRead = false;
  await page.route('**/api/policy-drafts/*/apply', async route => {
    const response = await route.fetch();
    applying.arrived();
    await applying.until;
    await route.fulfill({response});
  });
  await page.route(
    url => url.pathname === `/api/projects/${project}/glossary`,
    async route => {
      if (route.request().method() !== 'GET' || !holdRead) return route.continue();
      holdRead = false;
      const response = await route.fetch();
      reading.arrived();
      await reading.until;
      await route.fulfill({response});
    }
  );
  const importing = page.getByRole('dialog', {name: 'Import glossary or guidelines', exact: true});
  try {
    await settings.getByRole('button', {name: 'Apply changes', exact: true}).click();
    await applying.sent;
    await place.getByRole('button', {name: 'Import collection', exact: true}).click();
    await importing.getByLabel('Paste glossary data', {exact: true}).fill('Tibetan,English\nབོད་,Tibetan');
    await importing.getByRole('button', {name: 'Inspect input', exact: true}).click();
    await importing.getByLabel('Map Tibetan term', {exact: true}).selectOption('Tibetan');
    await importing.getByLabel('Map Preferred translation', {exact: true}).selectOption('English');
    await importing.getByLabel('Imported collection name', {exact: true}).fill('Imported words');
    await importing.getByLabel('Import into', {exact: true}).selectOption('global');
    await importing.getByRole('button', {name: 'Preview import', exact: true}).click();
    holdRead = true;
    await importing.getByRole('button', {name: 'Accept import', exact: true}).click();
    await reading.sent;
    // The applied revision reads the collections, and that newer read arrives first.
    applying.release();
    await expect(settings.locator('.policy-save-status')).toHaveText('Saved revision 2');
    reading.release();
  } finally {
    applying.release();
    reading.release();
  }
  await expect(importing).toHaveCount(0);
  await expect(page.getByLabel('Glossary collection', {exact: true}).locator('option:checked')).toHaveText(
    'Imported words'
  );
  await expect(pane(page).locator('.glossary-collection-state')).toContainText('1 word');
  await expect(settings.getByLabel('Collection name', {exact: true})).toHaveValue('Imported words');
});

// Review follow-ups for #263 (#264, #266).
test('a read of the collections overtaken by one already shown does not draw the pane again under a word being typed', async ({
  page
}) => {
  await countAnswers(page);
  const {p} = await open(page);
  const project = p.project.project_id,
    shared = page.locator('.shared-collections');
  await glossaryAdvanced(page);
  await shared.locator(':scope > summary').click();
  await expect(shared.getByLabel('Shared collection selection', {exact: true})).toBeVisible();
  // Applying shared collections reads the collections again; that read is held.
  const reading = hold();
  let holdRead = true;
  await page.route(
    url => url.pathname === `/api/projects/${project}/glossary`,
    async route => {
      if (route.request().method() !== 'GET' || !holdRead) return route.continue();
      holdRead = false;
      const response = await route.fetch();
      reading.arrived();
      await reading.until;
      await route.fulfill({response});
    }
  );
  try {
    await shared.getByRole('button', {name: 'Apply shared collections', exact: true}).click();
    await reading.sent;
    // Shown again, the window reads the collections again: that newer read is drawn, replacing the quick entry.
    const tibetan = pane(page).getByLabel('Tibetan', {exact: true}),
      before = await tibetan.elementHandle();
    await page.evaluate(() => {
      (document.activeElement as HTMLElement | null)?.blur();
      document.dispatchEvent(new Event('visibilitychange'));
    });
    await page.waitForFunction(node => !node?.isConnected, before);
    await tibetan.click();
    await tibetan.pressSequentially('བོད');
    // The held answer is released; the check waits until the page has read it and done all it does with it (#271).
    const path = `/api/projects/${project}/glossary`,
      read = await answersRead(page, path);
    reading.release();
    await answersTaken(page, path, read + 1);
    await expect(tibetan).toBeFocused();
    await expect(tibetan).toHaveValue('བོད');
  } finally {
    reading.release();
  }
});

test('Use for this project reports a failed read of the collections even when Collection settings fail to load too', async ({
  page
}) => {
  const {id, second, project, menu, state, settings} = await twoCollections(page);
  await menu.selectOption(second);
  await expect(state).toHaveText('In use for this project · 0 words');
  expect(
    (
      await page.request.put(`/api/projects/${project}/glossary`, {
        headers: {...headers, 'X-Operation-Id': crypto.randomUUID()},
        data: {expected_version: 2, collection_id: id}
      })
    ).ok()
  ).toBeTruthy();
  await page.evaluate(() => {
    (document.activeElement as HTMLElement | null)?.blur();
    document.dispatchEvent(new Event('visibilitychange'));
  });
  await expect(state).toContainText('Not in use for this project · 0 words');
  await collectionSettings(page);
  await expect(settings.getByLabel('Collection name', {exact: true})).toHaveValue('Second words');
  const unavailable = (message: string) => ({
    status: 503,
    contentType: 'application/json',
    body: JSON.stringify({code: 'UNAVAILABLE', message})
  });
  let overview = true,
    collections = true;
  await page.route(
    url => url.pathname === `/api/projects/${project}/glossary`,
    route => {
      if (route.request().method() !== 'GET' || !overview) return route.continue();
      overview = false;
      return route.fulfill(unavailable('The collections could not be read.'));
    }
  );
  await page.route(
    url => url.pathname === '/api/policies',
    route => {
      if (route.request().method() !== 'GET' || !collections) return route.continue();
      collections = false;
      return route.fulfill(unavailable('Collection settings could not be read.'));
    }
  );
  await pane(page).getByRole('button', {name: 'Use for this project', exact: true}).click();
  await expect(page.getByText('The collections could not be read.', {exact: true})).toBeVisible();
  await expect(page.getByText('Collection settings could not be read.', {exact: true})).toBeVisible();
  expect(overview || collections).toBe(false);
  await expect(state).toHaveText('In use for this project · 0 words');
});

test('an import still shows its collection when a change of use drops its read before the next read lands', async ({
  page
}) => {
  const {id, second, project, menu, state} = await twoCollections(page);
  const place = page.locator('.fullscreen-view[data-view=glossary]');
  await menu.selectOption(second);
  await expect(state).toHaveText('In use for this project · 0 words');
  expect(
    (
      await page.request.put(`/api/projects/${project}/glossary`, {
        headers: {...headers, 'X-Operation-Id': crypto.randomUUID()},
        data: {expected_version: 2, collection_id: id}
      })
    ).ok()
  ).toBeTruthy();
  await page.evaluate(() => {
    (document.activeElement as HTMLElement | null)?.blur();
    document.dispatchEvent(new Event('visibilitychange'));
  });
  await expect(state).toContainText('Not in use for this project · 0 words');
  // Use for this project is held; the import's read of the collections, and the read the change of use starts, are held too.
  const using = hold(),
    importRead = hold(),
    useRead = hold();
  let reads = 0,
    holdUse = true;
  await page.route(
    url => url.pathname === `/api/projects/${project}/glossary`,
    async route => {
      const method = route.request().method();
      if (method === 'PUT' && holdUse) {
        holdUse = false;
        const response = await route.fetch();
        using.arrived();
        await using.until;
        return route.fulfill({response});
      }
      if (method !== 'GET' || reads >= 2) return route.continue();
      const which = ++reads === 1 ? importRead : useRead;
      const response = await route.fetch();
      which.arrived();
      await which.until;
      await route.fulfill({response});
    }
  );
  const importing = page.getByRole('dialog', {name: 'Import glossary or guidelines', exact: true});
  try {
    await pane(page).getByRole('button', {name: 'Use for this project', exact: true}).click();
    await using.sent;
    await glossaryAdvanced(page);
    await place.getByRole('button', {name: 'Import collection', exact: true}).click();
    await importing.getByLabel('Paste glossary data', {exact: true}).fill('Tibetan,English\nབོད་,Tibetan');
    await importing.getByRole('button', {name: 'Inspect input', exact: true}).click();
    await importing.getByLabel('Map Tibetan term', {exact: true}).selectOption('Tibetan');
    await importing.getByLabel('Map Preferred translation', {exact: true}).selectOption('English');
    await importing.getByLabel('Imported collection name', {exact: true}).fill('Imported words');
    await importing.getByLabel('Import into', {exact: true}).selectOption('project');
    await importing.getByRole('button', {name: 'Preview import', exact: true}).click();
    await importing.getByRole('button', {name: 'Accept import', exact: true}).click();
    await importRead.sent;
    // The change of use lands, dropping the import's read; its own read waits while the import's arrives.
    using.release();
    await useRead.sent;
    importRead.release();
    await expect(importing).toHaveCount(0);
    useRead.release();
  } finally {
    using.release();
    importRead.release();
    useRead.release();
  }
  // Other tests leave Library collections of the same name, so the one shown is told apart from the earlier choice.
  await expect(menu.locator('option:checked')).toHaveText('Imported words');
  await expect(menu).not.toHaveValue(second);
});

// Review follow-up for #267 (#268).
test("words imported into a collection are counted when a change of use drops the import's read and its own read fails", async ({
  page
}) => {
  const {id, second, project, menu, state} = await twoCollections(page);
  const place = page.locator('.fullscreen-view[data-view=glossary]');
  await menu.selectOption(second);
  await expect(state).toHaveText('In use for this project · 0 words');
  expect(
    (
      await page.request.put(`/api/projects/${project}/glossary`, {
        headers: {...headers, 'X-Operation-Id': crypto.randomUUID()},
        data: {expected_version: 2, collection_id: id}
      })
    ).ok()
  ).toBeTruthy();
  await page.evaluate(() => {
    (document.activeElement as HTMLElement | null)?.blur();
    document.dispatchEvent(new Event('visibilitychange'));
  });
  await expect(state).toContainText('Not in use for this project · 0 words');
  // Use for this project is held. The import's read of the collections is held too; the read the change of use starts fails.
  const using = hold(),
    importRead = hold();
  let reads = 0,
    holdUse = true;
  await page.route(
    url => url.pathname === `/api/projects/${project}/glossary`,
    async route => {
      const method = route.request().method();
      if (method === 'PUT' && holdUse) {
        holdUse = false;
        const response = await route.fetch();
        using.arrived();
        await using.until;
        return route.fulfill({response});
      }
      if (method !== 'GET') return route.continue();
      if (++reads === 1) {
        const response = await route.fetch();
        importRead.arrived();
        await importRead.until;
        return route.fulfill({response});
      }
      if (reads === 2)
        return route.fulfill({
          status: 503,
          contentType: 'application/json',
          body: JSON.stringify({code: 'UNAVAILABLE', message: 'The collections could not be read.'})
        });
      return route.continue();
    }
  );
  const importing = page.getByRole('dialog', {name: 'Import glossary or guidelines', exact: true});
  try {
    await pane(page).getByRole('button', {name: 'Use for this project', exact: true}).click();
    await using.sent;
    await glossaryAdvanced(page);
    await place.getByRole('button', {name: 'Import collection', exact: true}).click();
    await importing.getByLabel('Paste glossary data', {exact: true}).fill('Tibetan,English\nབོད་,Tibetan');
    await importing.getByRole('button', {name: 'Inspect input', exact: true}).click();
    await importing.getByLabel('Import destination', {exact: true}).selectOption(second);
    await importing.getByLabel('Map Tibetan term', {exact: true}).selectOption('Tibetan');
    await importing.getByLabel('Map Preferred translation', {exact: true}).selectOption('English');
    await importing.getByRole('button', {name: 'Preview import', exact: true}).click();
    await importing.getByRole('button', {name: 'Accept import', exact: true}).click();
    await importRead.sent;
    // The change of use lands, dropping the import's read; its own read fails before the import's arrives.
    using.release();
    await expect(page.getByText('The collections could not be read.', {exact: true})).toBeVisible();
    importRead.release();
    await expect(importing).toHaveCount(0);
  } finally {
    using.release();
    importRead.release();
  }
  await expect(menu).toHaveValue(second);
  await expect(state).toHaveText('In use for this project · 1 word');
});

test('Go to opens another project’s term to browse and copy, never in its table (#334)', async ({page}) => {
  await open(page);
  const other = await (await page.request.post('/__test/alignment/project', {headers})).json(),
    marker = 'Elsewhere ' + crypto.randomUUID().slice(0, 8);
  const created = await page.request.put(`/api/policies/glossary-${crypto.randomUUID()}`, {
    headers: {...headers, 'X-Operation-Id': crypto.randomUUID()},
    data: {
      name: 'Other project words',
      scope: 'project',
      scope_id: other.project.project_id,
      expected_revision: 0,
      guidelines: {},
      active: true,
      entries: [{entry_id: 'term-' + crypto.randomUUID(), headword: 'གཞན་', preferred: marker}]
    }
  });
  expect(created.ok()).toBeTruthy();
  await page.keyboard.press('Escape');
  await page.keyboard.press('ControlOrMeta+p');
  await page.keyboard.type(marker);
  const go = page.getByRole('dialog', {name: 'Search', exact: true}),
    found = go.getByRole('group', {name: 'Glossary terms'}).getByRole('option');
  await expect(found).toHaveCount(1);
  await page.keyboard.press('Enter');
  // The Glossary finds it across collections: copy is offered, editing is not, and no table opens on it.
  const card = pane(page).locator('.glossary-word');
  await expect(card).toHaveCount(1);
  await expect(card).toContainText(marker);
  await expect(card).toContainText('Other project words');
  await expect(card.getByRole('button', {name: 'Copy word to selected glossary', exact: true})).toBeVisible();
  await expect(card.getByRole('button', {name: 'Edit word in table', exact: true})).toHaveCount(0);
  await expect(page.locator('.glossary-table-workspace')).toHaveCount(0);
});

test('a word added from a French edition is saved in French and applies to it (#327)', async ({page}) => {
  const {p, id} = await open(page);
  const edition = p.editions[0],
    response = await page.request.post(`/api/projects/${p.project.project_id}/editions`, {
      headers: {...headers, 'X-Operation-Id': crypto.randomUUID()},
      data: {
        name: 'French translation',
        language: 'fr',
        purpose: 'custom',
        source_edition_id: edition.source_edition_id,
        text_version_id: edition.text_version_id
      }
    });
  expect(response.ok(), await response.text()).toBeTruthy();
  const french = (await response.json()).edition.translation_edition_id;
  await page.reload();
  await page.getByLabel('Translation edition', {exact: true}).selectOption(french);
  await menuCommand(page, 'Glossary');
  await expect(page.getByLabel('Glossary collection', {exact: true})).toHaveValue(id);
  await expect(pane(page).getByLabel('English', {exact: true})).toHaveCount(0);
  await pane(page).getByLabel('Tibetan', {exact: true}).fill('ཀ་དག་');
  await pane(page).getByLabel('French', {exact: true}).fill('pureté primordiale');
  await pane(page).getByRole('button', {name: 'Add word', exact: true}).click();
  await expect(pane(page).locator('.glossary-quick-status')).toHaveText('Word added · saved');
  // Stored in French, and the French edition's effective policy carries it.
  const context = await (await page.request.get(`/api/editions/${french}/policy-context`)).json();
  expect(JSON.stringify(context)).toContain('pureté primordiale');
});
