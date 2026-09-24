import {legacyNotes} from './navigation_helpers';
import {chooseProject} from './navigation_helpers';
import {test, expect, type Page} from '@playwright/test';
const headers = {'X-Kanava-Client': 'qc-regression'};
async function phonetics(page: Page) {
  const p = await (await page.request.post('/__test/alignment/project', {headers})).json();
  const path = `/api/source-editions/${p.source_edition.source_edition_id}/phonetics/1`;
  await page.request.post(path + '/generate', {headers, data: {}});
  await page.goto('/'); await chooseProject(page, new RegExp(p.project.title));
  await page.getByRole('button', {name: 'Inspect passage 1', exact: true}).click();
  await page.locator('.segment-row[data-segment="1"]').hover();await page.locator('.segment-row[data-segment="1"]').getByRole('button', {name: 'Alignment', exact: true}).click();
  await page.getByRole('button', {name: 'Edit KVP phonetics', exact: true}).click();
  const text = page.getByRole('textbox', {name: 'Phonetic text', exact: true});
  await expect(text).toBeVisible(); return {p, path, text};
}
const saved = async (page: Page) => expect(page.locator('.phonetic-save-status')).toHaveText('Phonetic draft saved');

test('QC typing while phonetic acceptance responds is retained as a new draft', async ({page}) => {
  const {path, text} = await phonetics(page);
  await text.fill('First accepted rendering.');
  await page.getByRole('textbox', {name: 'Reason for phonetic correction', exact: true}).fill('QC explicit edit');
  await saved(page);
  let release!: () => void, started!: () => void;
  const hold = new Promise<void>(resolve => {release = resolve;});
  const sent = new Promise<void>(resolve => {started = resolve;});
  await page.route('**/phonetics/1/draft/accept', async route => {
    const response = await route.fetch(); started(); await hold; await route.fulfill({response});
  });
  await page.getByRole('button', {name: 'Accept phonetic correction', exact: true}).click(); await sent;
  await text.fill('Later typing must survive.'); release();
  // Keep interception installed while the follow-up draft request is acknowledged.
  await expect(text).toHaveText('Later typing must survive.'); await saved(page);
  const current = await (await page.request.get(path)).json();
  expect(current.revision.output_text).toBe('First accepted rendering.');
  await page.reload(); await page.getByRole('button', {name: 'Inspect passage 1', exact: true}).click();
  await page.locator('.segment-row[data-segment="1"]').hover();await page.locator('.segment-row[data-segment="1"]').getByRole('button', {name: 'Alignment', exact: true}).click();
  await page.getByRole('button', {name: 'Edit KVP phonetics', exact: true}).click();
  await expect(text).toHaveText('Later typing must survive.');
});

test('QC accepting an engine candidate refreshes a clean phonetic session', async ({page}) => {
  const {path, text} = await phonetics(page);
  const original = await text.innerText();
  await text.fill('Human corrected text.');
  await page.getByRole('textbox', {name: 'Reason for phonetic correction', exact: true}).fill('QC correction');
  await saved(page); await page.getByRole('button', {name: 'Accept phonetic correction', exact: true}).click();
  await expect(page.locator('.inspector-body')).toContainText('KVP revision 2');
  await page.getByRole('button', {name: 'Compare phonetic candidate', exact: true}).first().click();
  await page.getByRole('button', {name: 'Accept reviewed phonetic candidate', exact: true}).click();
  await expect.poll(async () => (await (await page.request.get(path)).json()).revision.revision).toBe(3);
  await expect(text).toHaveText(original);
  await text.fill('A correction after candidate adoption.'); await saved(page);
  await expect(page.locator('.phonetic-workbench .finding')).toHaveCount(0);
});

test('QC reverting the inspector width before the debounce leaves no phantom recovery copy', async ({page}) => {
  const p = await (await page.request.post('/__test/alignment/project', {headers})).json();
  await page.goto('/'); await chooseProject(page, new RegExp(p.project.title));
  const layout = page.getByRole('dialog',{name:'Workspace layout',exact:true}), save = async () => {await page.getByRole('button', {name: 'Save workspace layout', exact: true}).click();await expect(layout).toHaveCount(0);};
  try {
    await page.getByRole('button', {name: 'Workspace', exact: true}).click(); await save();
    await page.getByRole('button', {name: 'Workspace', exact: true}).click();
    const width=layout.getByLabel('Inspector width',{exact:true});
    await width.fill('500');await width.dispatchEvent('input'); await save();
    await page.getByRole('button',{name:'Workspace',exact:true}).click();
    await layout.getByLabel('Inspector width',{exact:true}).evaluate((node:HTMLInputElement)=>{
      const value=node.value;node.value='600';node.dispatchEvent(new Event('input',{bubbles:true}));
      node.value=value;node.dispatchEvent(new Event('input',{bubbles:true}));
    });
    await save();
    // The width is an appearance parameter: once saved, no workspace journal or appearance recovery copy remains.
    expect(await page.evaluate(pid => Object.keys(localStorage).filter(key =>
      key.startsWith('kanava-workspace-journal:') && key.endsWith(':' + pid) || key.startsWith('kanava-appearance:')), p.project.project_id)).toEqual([]);
    await page.reload();
    await expect(page.getByRole('textbox', {name: 'Translation passage 1', exact: true})).toBeVisible();
    await expect(page.getByRole('dialog', {name: 'Recover workspace choices', exact: true})).toHaveCount(0);
    await page.getByRole('textbox', {name: 'Translation passage 1', exact: true}).click(); await page.getByRole('button', {name: 'Research', exact: true}).click();
    await expect(page.locator('.inspector')).toHaveCSS('width', '500px');
  } finally {
    // The width is shared by every project: put the default back for the tests that follow.
    await page.keyboard.press('Escape'); await page.getByRole('button', {name: 'Workspace', exact: true}).click();
    await page.getByRole('button', {name: 'Use the default width', exact: true}).click(); await save();
  }
});

for (const reload of [false, true]) test(`QC lost phonetic acceptance acknowledgement replays exactly once, reload=${reload}`, async ({page}) => {
  const {path, text} = await phonetics(page);
  await text.fill('Explicitly accepted despite lost response.');
  await page.getByRole('textbox', {name: 'Reason for phonetic correction', exact: true}).fill('QC replay');
  await saved(page); const payloads: unknown[] = []; let dropped = false;
  await page.route('**/phonetics/1/draft/accept', async route => {
    payloads.push(route.request().postDataJSON());
    if (!dropped) {dropped = true; await route.fetch(); await route.abort('failed');}
    else await route.continue();
  });
  await page.getByRole('button', {name: 'Accept phonetic correction', exact: true}).click();
  await expect(page.locator('#notifications')).toContainText('Failed to fetch');
  if (reload) {
    await page.reload(); await page.getByRole('button', {name: 'Inspect passage 1', exact: true}).click();
    await page.locator('.segment-row[data-segment="1"]').hover();await page.locator('.segment-row[data-segment="1"]').getByRole('button', {name: 'Alignment', exact: true}).click();
    await page.getByRole('button', {name: 'Edit KVP phonetics', exact: true}).click();
  } else await page.getByRole('button', {name: 'Retry phonetic draft save', exact: true}).click();
  await saved(page);
  // Reload also flushes beforeunload; that aborted request must replay the same identity.
  expect(payloads.length).toBeGreaterThanOrEqual(2); expect(payloads.length).toBeLessThanOrEqual(reload ? 3 : 2);
  for (const payload of payloads) expect(payload).toEqual(payloads[0]);
  const current = await (await page.request.get(path)).json();
  expect(current.revision.revision).toBe(2); expect(current.revision.output_text).toBe('Explicitly accepted despite lost response.');
  await text.fill('Editable after acknowledgement recovery.'); await saved(page);
  await expect(text).toHaveText('Editable after acknowledgement recovery.');
});

test('QC note typing after Save stays open and checkpoints as the next revision', async ({page}) => {
  const p = await (await page.request.post('/__test/alignment/project', {headers})).json();
  await page.goto('/'); await chooseProject(page, new RegExp(p.project.title));
  await page.getByRole('button', {name: 'Notes', exact: true}).click();await legacyNotes(page);
  await page.getByRole('button', {name: 'New note', exact: true}).click();
  const modal = page.getByRole('dialog', {name: 'New annotation', exact: true});
  const body = modal.getByRole('textbox', {name: 'Note body', exact: true});
  await body.fill('The first explicit note revision.');
  let release!: () => void, entered!: () => void;
  const hold = new Promise<void>(resolve => {release = resolve;}), sent = new Promise<void>(resolve => {entered = resolve;});
  await page.route('**/annotations/*', async route => {
    if (route.request().method() !== 'PUT') return route.continue();
    const response = await route.fetch(); entered(); await hold; await route.fulfill({response});
  });
  await modal.getByRole('button', {name: 'Save note', exact: true}).click(); await sent;
  await body.fill('The later note typing must survive.'); release();
  await expect(modal).toBeVisible(); await expect(body).toHaveText('The later note typing must survive.');
  await expect(modal.getByRole('button', {name: 'Save note', exact: true})).toBeEnabled();
  await modal.getByRole('button', {name: 'Save note', exact: true}).click(); await expect(modal).toHaveCount(0);
  const result = await (await page.request.get(`/api/projects/${p.project.project_id}/editorial/notes`)).json();
  expect(result.entries).toHaveLength(1); expect(result.entries[0].entity_version).toBe(2);
  expect(result.entries[0].body).toBe('The later note typing must survive.');
});

test('QC bibliography metadata edits preserve unchanged quotation formatting', async ({page}) => {
  const p = await (await page.request.post('/__test/alignment/project', {headers})).json();
  const marks = [{start: 0, end: 6, kind: 'bold', href: null}];
  const ref = await page.request.put(`/api/projects/${p.project.project_id}/bibliography/${p.project.project_id}-qc-formatted`, {
    headers, data: {operation_id: crypto.randomUUID(), expected_version: 0,
      reference: {title: 'Original reference', passage: 'Quoted source.', passage_marks: marks}}});
  expect(ref.ok()).toBeTruthy();
  await page.goto('/'); await chooseProject(page, new RegExp(p.project.title));
  await page.getByRole('button', {name: 'Notes', exact: true}).click();await legacyNotes(page);
  await page.getByRole('button', {name: 'Bibliography', exact: true}).click();
  await page.getByRole('button', {name: 'Edit resource', exact: true}).click();
  await page.getByRole('textbox', {name: 'Reference title', exact: true}).fill('Corrected reference title');
  await page.getByRole('button', {name: 'Save resource', exact: true}).click();
  await expect(page.getByRole('dialog', {name: 'Edit bibliography reference', exact: true})).toHaveCount(0);
  const data = await (await page.request.get(`/api/projects/${p.project.project_id}/editorial/resources/bibliography`)).json();
  expect(data.entries[0].reference.title).toBe('Corrected reference title');
  expect(data.entries[0].reference.passage_marks).toEqual(marks);
});

for (const reload of [false, true]) test(`QC uncertain note save replays its original identity, reload=${reload}`, async ({page}) => {
  const p = await (await page.request.post('/__test/alignment/project', {headers})).json();
  await page.goto('/'); await chooseProject(page, new RegExp(p.project.title));
  await page.getByRole('button', {name: 'Notes', exact: true}).click();await legacyNotes(page);
  await page.getByRole('button', {name: 'New note', exact: true}).click();
  let modal = page.getByRole('dialog', {name: 'New annotation', exact: true});
  await modal.getByRole('textbox', {name: 'Note body', exact: true}).fill('A saved note whose response was lost.');
  let dropped = false; const sent: unknown[] = [];
  await page.route('**/annotations/*', async route => {
    if (route.request().method() !== 'PUT') return route.continue();
    sent.push(route.request().postDataJSON());
    if (!dropped) {dropped = true; await route.fetch(); await route.abort('failed');} else await route.continue();
  });
  await modal.getByRole('button', {name: 'Save note', exact: true}).click();
  await expect(page.locator('#notifications')).toContainText('Failed to fetch');
  if (reload) {
    await page.reload(); await page.getByRole('button', {name: 'Notes', exact: true}).click();await legacyNotes(page);
    await page.getByRole('button', {name: 'New note', exact: true}).click();
    await page.getByRole('button', {name: 'Review recovered note draft', exact: true}).click();
    await page.getByRole('button', {name: 'Use recovered note content', exact: true}).click();
    modal = page.getByRole('dialog', {name: 'New annotation', exact: true});
  }
  await modal.getByRole('button', {name: 'Save note', exact: true}).click(); await expect(modal).toHaveCount(0);
  const result = await (await page.request.get(`/api/projects/${p.project.project_id}/editorial/notes`)).json();
  expect(result.entries).toHaveLength(1); expect(result.entries[0].entity_version).toBe(1);
  expect(sent).toHaveLength(2); expect(sent[0]).toEqual(sent[1]);
});

test('QC rejected phonetic acceptance can be corrected without replaying invalid input', async ({page}) => {
  const {path, text} = await phonetics(page);
  await text.fill('Needs an explicit reason.'); await saved(page);
  await page.getByRole('button', {name: 'Accept phonetic correction', exact: true}).click();
  await expect(page.locator('#notifications')).toContainText('nonblank text and an explanation');
  await page.getByRole('textbox', {name: 'Reason for phonetic correction', exact: true}).fill('The missing explanation.');
  await saved(page); await page.getByRole('button', {name: 'Accept phonetic correction', exact: true}).click();
  await expect.poll(async () => (await (await page.request.get(path)).json()).revision.revision).toBe(2);
});

test('QC rejected empty note can be corrected and saved', async ({page}) => {
  const p = await (await page.request.post('/__test/alignment/project', {headers})).json();
  await page.goto('/'); await chooseProject(page, new RegExp(p.project.title));
  await page.getByRole('button', {name: 'Notes', exact: true}).click();await legacyNotes(page);
  await page.getByRole('button', {name: 'New note', exact: true}).click();
  const modal = page.getByRole('dialog', {name: 'New annotation', exact: true});
  await modal.getByRole('button', {name: 'Save note', exact: true}).click();
  await expect(page.locator('#notifications')).toContainText('A note needs content');
  await modal.getByRole('textbox', {name: 'Note body', exact: true}).fill('The missing note content.');
  await modal.getByRole('button', {name: 'Save note', exact: true}).click(); await expect(modal).toHaveCount(0);
  const result = await (await page.request.get(`/api/projects/${p.project.project_id}/editorial/notes`)).json();
  expect(result.entries).toHaveLength(1); expect(result.entries[0].body).toBe('The missing note content.');
});

test('QC unsaved note journals stay independent in two tabs of the same browser', async ({page}) => {
  const p = await (await page.request.post('/__test/alignment/project', {headers})).json();
  const other = await page.context().newPage();
  async function openNote(tab: Page) {
    await tab.goto('/'); await chooseProject(tab, new RegExp(p.project.title));
    await tab.getByRole('button', {name: 'Notes', exact: true}).click();await legacyNotes(tab);
    await tab.getByRole('button', {name: 'New note', exact: true}).click();
    return tab.getByRole('dialog', {name: 'New annotation', exact: true});
  }
  const first = await openNote(page); await first.getByRole('textbox', {name: 'Note body', exact: true}).fill('First tab unsaved note.');
  const second = await openNote(other); await second.getByRole('textbox', {name: 'Note body', exact: true}).fill('Second tab unsaved note.');
  await first.getByRole('button', {name: 'Close', exact: true}).click();
  await second.getByRole('button', {name: 'Close', exact: true}).click();
  for (const [tab, expected] of [[page, 'First tab unsaved note.'], [other, 'Second tab unsaved note.']] as const) {
    const modal = await openNote(tab);
    await modal.getByRole('button', {name: 'Review recovered note draft', exact: true}).click();
    await tab.getByRole('button', {name: 'Use recovered note content', exact: true}).click();
    await expect(modal.getByRole('textbox', {name: 'Note body', exact: true})).toHaveText(expected);
    await modal.getByRole('button', {name: 'Close', exact: true}).click();
  }
  const result = await (await page.request.get(`/api/projects/${p.project.project_id}/editorial/notes`)).json();
  expect(result.entries).toHaveLength(0); await other.close();
});

test('QC legacy unscoped note journals migrate only after explicit recovery and save', async ({page}) => {
  const p = await (await page.request.post('/__test/alignment/project', {headers})).json();
  await page.goto('/'); await chooseProject(page, new RegExp(p.project.title));
  await page.getByRole('button', {name: 'Notes', exact: true}).click();await legacyNotes(page);
  await page.getByRole('button', {name: 'New note', exact: true}).click();
  let modal = page.getByRole('dialog', {name: 'New annotation', exact: true});
  await modal.getByRole('textbox', {name: 'Note body', exact: true}).fill('Legacy browser note.');
  await modal.getByRole('button', {name: 'Close', exact: true}).click();
  const legacy = await page.evaluate(pid => {
    const client = sessionStorage.getItem('kanava-client')!;
    const key = Object.keys(localStorage).find(k => k.startsWith('kanava-note:') && k.includes(pid) && k.endsWith(':new:' + client))!;
    const old = key.slice(0, -client.length - 1), value = JSON.parse(localStorage.getItem(key)!);
    delete value.id; delete value.pending; localStorage.setItem(old, JSON.stringify(value)); localStorage.removeItem(key); return old;
  }, p.project.project_id);
  await page.reload(); await page.getByRole('button', {name: 'Notes', exact: true}).click();await legacyNotes(page);
  await page.getByRole('button', {name: 'New note', exact: true}).click();
  modal = page.getByRole('dialog', {name: 'New annotation', exact: true});
  await modal.getByRole('button', {name: 'Review recovered note draft', exact: true}).click();
  await page.getByRole('button', {name: 'Use recovered note content', exact: true}).click();
  await expect(modal.getByRole('textbox', {name: 'Note body', exact: true})).toHaveText('Legacy browser note.');
  expect(await page.evaluate(key => localStorage.getItem(key), legacy)).not.toBeNull();
  await modal.getByRole('button', {name: 'Save note', exact: true}).click(); await expect(modal).toHaveCount(0);
  expect(await page.evaluate(key => localStorage.getItem(key), legacy)).toBeNull();
});

test('QC replay after a pre-commit connection loss displays the newly accepted phonetic head', async ({page}) => {
  const {path, text} = await phonetics(page); let allow = false;
  await text.fill('Acceptance not yet received by server.');
  await page.getByRole('textbox', {name: 'Reason for phonetic correction', exact: true}).fill('QC pre-commit recovery');
  await saved(page);
  await page.route('**/phonetics/1/draft/accept', route => allow ? route.continue() : route.abort('failed'));
  await page.getByRole('button', {name: 'Accept phonetic correction', exact: true}).click();
  await expect(page.locator('#notifications')).toContainText('Failed to fetch');
  expect((await (await page.request.get(path)).json()).revision.revision).toBe(1);
  await page.reload(); allow = true;
  await page.getByRole('button', {name: 'Inspect passage 1', exact: true}).click();
  await page.locator('.segment-row[data-segment="1"]').hover();await page.locator('.segment-row[data-segment="1"]').getByRole('button', {name: 'Alignment', exact: true}).click();
  await page.getByRole('button', {name: 'Edit KVP phonetics', exact: true}).click();
  await expect(page.locator('.phonetic-workbench')).toContainText('KVP revision 2');
  expect((await (await page.request.get(path)).json()).revision.revision).toBe(2);
});
