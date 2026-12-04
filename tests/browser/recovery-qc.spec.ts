import {test, expect, type BrowserContext, type Locator, type Page} from '@playwright/test';
import {chooseProject, menuCommand, openProjectSettings, openSettings, settingsSection} from './navigation_helpers';

/** The recovery and autosave findings of the 2026-11-21 QC (#120, #136): unsaved work survives duplicated windows,
 * other windows, a browser restart and a lost answer from the library. */
const headers = {'X-Kanava-Client': 'recovery-qc'};
type Fixture = {project: {project_id: string; title: string}; source_edition: {source_edition_id: string}};
const save = (page: Page) => page.locator('.app-bar .bar-save');
const row = (page: Page, id = 1) => page.locator(`.pair-row[data-segment="${id}"]`);
const fixture = async (page: Page, kind: 'alignment' | 'source' = 'alignment'): Promise<Fixture> => (await page.request.post(`/__test/${kind}/project`, {headers})).json();
async function project(page: Page, kind: 'alignment' | 'source' = 'alignment') {const p = await fixture(page, kind); await page.goto('/'); await chooseProject(page, new RegExp(p.project.title)); return p;}
/** Opens the project's text from a link, so nothing it last had open (a table, a source draft) opens over it. */
async function openText(page: Page, p: Fixture) {await page.goto(`/?project=${p.project.project_id}&view=editor`); await expect(page.locator('.text-scroll[data-mounted="true"]')).toBeVisible();}
/** Closes every window and opens a new one, as a browser restart does: each window's session goes, its storage stays. */
async function restart(context: BrowserContext) {for (const open of context.pages()) await open.close(); return context.newPage();}
/** The library applies the first such request, but its answer never reaches the browser. */
async function loseAnswer(page: Page, url: string, method: string) {
  let lost = false;
  await page.route(url, async route => {if (lost || route.request().method() !== method) return route.fallback(); lost = true; await route.fetch(); await route.abort();});
}
async function caret(node: Locator, offset: number) {
  await node.evaluate((node, offset) => {
    const walker = document.createTreeWalker(node, NodeFilter.SHOW_TEXT); let left = offset, text: Node | null;
    while ((text = walker.nextNode())) {const length = text.textContent!.length; if (left <= length) {const range = document.createRange(); range.setStart(text, left); range.collapse(true); getSelection()!.removeAllRanges(); getSelection()!.addRange(range); return;} left -= length;}
  }, offset);
}
async function phoneticText(page: Page) {
  await page.getByRole('button', {name: 'Select passage 1', exact: true}).click();
  await page.locator('.segment-row[data-segment="1"]').hover(); await page.locator('.segment-row[data-segment="1"]').getByRole('button', {name: 'Alignment', exact: true}).click();
  await page.getByRole('button', {name: 'Edit phonetics', exact: true}).click();
  const text = page.getByRole('textbox', {name: 'Phonetic text', exact: true}); await expect(text).toBeVisible(); return text;
}

test('QC a window opened from another keeps its own translation recovery through a browser restart', async ({page, context}) => {
  const p = await project(page), texts = ['Opening window recovery.', 'Opened window recovery.'];
  // Opened with an opener, the second window starts with a copy of the first window's session.
  const [copy] = await Promise.all([context.waitForEvent('page'), page.evaluate(() => {window.open(location.href);})]);
  for (const [index, window] of [page, copy].entries()) {
    const text = window.getByRole('textbox', {name: 'Translation passage 1', exact: true}); await expect(text).toBeVisible();
    await window.route('**/api/editions/*/segments/1/draft', route => route.request().method() === 'PUT' ? route.abort() : route.continue());
    await text.fill(texts[index]); await expect(row(window).locator('.save-status')).toContainText('Not saved');
  }
  const fresh = await restart(context); await openText(fresh, p);
  const offers = row(fresh).getByRole('button', {name: /Review recovered local draft/}); await expect(offers).toHaveCount(2);
  const recovered: string[] = [];
  for (const offer of await offers.all()) {
    await offer.click(); const modal = fresh.getByRole('dialog', {name: 'Recover local draft', exact: true});
    recovered.push(await modal.locator('.translation-preview').last().innerText());
    await modal.getByRole('button', {name: 'Close', exact: true}).click(); await expect(modal).toHaveCount(0);
  }
  expect(recovered.sort()).toEqual([...texts].sort());
});

test('QC two windows keep separate Tibetan source recovery for one source draft', async ({page, context}) => {
  const p = await project(page, 'source');
  const settings = await openProjectSettings(page, 'Sources'); await settings.getByRole('button', {name: 'Edit source', exact: true}).click();
  const first = page.getByRole('textbox', {name: 'Source draft passage 1', exact: true}); await expect(first).toBeVisible();
  await expect.poll(async () => (await (await page.request.get(`/api/projects/${p.project.project_id}/workspace`)).json()).preferences.sourceDraftId).toBeTruthy();
  // The second window opens the project the first one has open, with its source draft.
  const other = await context.newPage(); await other.goto('/');
  const second = other.getByRole('textbox', {name: 'Source draft passage 1', exact: true}); await expect(second).toBeVisible();
  for (const window of [page, other]) await window.route('**/api/source-drafts/*', route => route.request().method() === 'PUT' ? route.abort() : route.continue());
  await first.fill('བོད་དང་པོ།'); await expect(page.locator('.source-edit-status')).toContainText('Not saved');
  await second.fill('བོད་གཉིས་པ།'); await expect(other.locator('.source-edit-status')).toContainText('Not saved');
  page.on('dialog', dialog => dialog.accept()); await page.reload();
  await page.getByRole('button', {name: 'Review local recovery', exact: true}).click();
  const modal = page.getByRole('dialog', {name: 'Recover source draft', exact: true});
  await expect(modal).toContainText('བོད་དང་པོ།'); await expect(modal).not.toContainText('བོད་གཉིས་པ།');
  await other.close();
});

test('QC two windows keep separate word-boundary recovery for one passage', async ({page, context}) => {
  const p = await project(page), other = await context.newPage(); await openText(other, p);
  for (const [window, reason] of [[page, 'First window grouping'], [other, 'Second window grouping']] as const) {
    const passage = window.locator('[data-segment="1"]'), source = passage.locator('[data-side="source"]');
    await passage.hover(); await passage.getByRole('button', {name: 'Word boundaries', exact: true}).click(); await expect(source).toBeFocused();
    await caret(source, 2); await window.keyboard.press('Space'); await window.getByLabel('Word grouping reason', {exact: true}).fill(reason);
  }
  await page.reload(); const passage = page.locator('[data-segment="1"]');
  await passage.hover(); await passage.getByRole('button', {name: 'Word boundaries', exact: true}).click();
  await expect(page.getByLabel('Word grouping reason', {exact: true})).toHaveValue('First window grouping');
  await expect(passage.locator('.source-word')).toHaveCount(5);
  await other.close();
});

test('QC a fresh browser session recovers an interrupted glossary table edit', async ({page, context}) => {
  const p = await fixture(page), id = crypto.randomUUID();
  expect((await page.request.put('/api/policies/' + id, {headers: {...headers, 'X-Operation-Id': crypto.randomUUID()}, data: {name: 'Recovery grid ' + id, scope: 'project', scope_id: p.project.project_id}})).ok()).toBeTruthy();
  const cell = (window: Page, column: string) => window.getByRole('textbox', {name: `${column} row 1`, exact: true});
  const status = (window: Page) => window.locator('.glossary-table-status');
  const table = async (window: Page) => {
    await menuCommand(window, 'Glossary'); await window.getByLabel('Glossary collection', {exact: true}).selectOption(id);
    await window.getByRole('button', {name: 'Edit collection', exact: true}).click(); await expect(window.locator('.glossary-table-workspace')).toBeVisible();
  };
  await openText(page, p); await table(page);
  await page.getByRole('button', {name: 'Add rows', exact: true}).click(); await cell(page, 'Tibetan').fill('ཀ་དག་'); await expect(status(page)).toHaveText('All changes saved');
  await page.route(`**/api/policies/${id}/table`, route => route.request().method() === 'PATCH' ? route.abort() : route.continue());
  await cell(page, 'English').fill('Primordial purity'); await expect(status(page)).toHaveText('Save failed · keep this table open');
  const fresh = await restart(context); await openText(fresh, p); await table(fresh);
  await expect(cell(fresh, 'English')).toHaveValue('Primordial purity'); await expect(status(fresh)).toHaveText('All changes saved');
  expect((await (await fresh.request.get(`/api/policies/${id}/table`)).json()).rows[0].cells.slice(0, 2)).toEqual(['ཀ་དག་', 'Primordial purity']);
});

test('QC a fresh browser session recovers an interrupted phonetic draft', async ({page, context}) => {
  const p = await fixture(page);
  await page.request.post(`/api/source-editions/${p.source_edition.source_edition_id}/phonetics/1/generate`, {headers, data: {}});
  await openText(page, p); const text = await phoneticText(page);
  await page.route('**/phonetics/1/draft', route => route.request().method() === 'PUT' ? route.abort() : route.continue());
  await text.fill('Interrupted phonetic correction.'); await expect(page.locator('.phonetic-save-status')).toHaveText('Phonetic draft needs saving');
  const fresh = await restart(context); await openText(fresh, p);
  await expect(await phoneticText(fresh)).toHaveText('Interrupted phonetic correction.');
  await fresh.getByRole('button', {name: 'Retry phonetic draft save', exact: true}).click();
  await expect(fresh.locator('.phonetic-save-status')).toHaveText('Phonetic draft saved');
});

test('QC lost answers to project, edition and source saves do not strand later edits', async ({page}) => {
  const p = await project(page, 'source'), pid = p.project.project_id, settings = await openProjectSettings(page);
  const eid = await page.getByLabel('Translation edition', {exact: true}).inputValue(), detail = async () => (await page.request.get(`/api/projects/${pid}`)).json();
  const twice = async (control: Locator, url: string, method: string, values: [string, string]) => {
    await loseAnswer(page, url, method);
    await control.fill(values[0]); await control.blur(); await expect(save(page)).toHaveText('Not saved');
    await control.fill(values[1]); await expect(save(page)).toHaveText('Saved');
  };
  await twice(settings.getByLabel('Title', {exact: true}), `**/api/projects/${pid}/management`, 'PATCH', ['Renamed once', 'Renamed twice']);
  expect((await detail()).project.title).toBe('Renamed twice');
  await settingsSection(settings, 'Editions');
  await twice(settings.locator(`.settings-item[data-edition="${eid}"]`).getByLabel('Edition name', {exact: true}), `**/api/editions/${eid}`, 'PATCH', ['Edition once', 'Edition twice']);
  expect((await detail()).editions.find((e: {translation_edition_id: string}) => e.translation_edition_id === eid).name).toBe('Edition twice');
  await settingsSection(settings, 'Sources');
  await twice(settings.getByLabel('Original source', {exact: true}), `**/api/source-editions/${p.source_edition.source_edition_id}`, 'PATCH', ['Source once', 'Source twice']);
  expect((await detail()).source_editions[0].name).toBe('Source twice');
});

test('QC archiving a project waits for its delayed rename', async ({page}) => {
  const p = await project(page), pid = p.project.project_id, settings = await openProjectSettings(page);
  let release!: () => void; const held = new Promise<void>(resolve => {release = resolve;});
  await page.route(`**/api/projects/${pid}/management`, async route => {if (route.request().postDataJSON().title === 'Renamed before archiving') await held; await route.continue();});
  await settings.getByLabel('Title', {exact: true}).fill('Renamed before archiving');
  await settings.getByRole('button', {name: 'Archive project…', exact: true}).click();
  await page.getByRole('dialog', {name: 'Archive this project?', exact: true}).getByRole('button', {name: 'Archive project', exact: true}).click();
  release();
  await expect.poll(async () => (await (await page.request.get(`/api/projects/${pid}`)).json()).project).toMatchObject({title: 'Renamed before archiving', archived: true});
});

test('QC unsaved project settings survive closing the browser', async ({page, context}) => {
  const p = await project(page), pid = p.project.project_id, settings = await openProjectSettings(page);
  await page.route(`**/api/projects/${pid}/management`, route => route.abort());
  const author = settings.getByLabel('Author', {exact: true}); await author.fill('Recovered author'); await author.blur();
  await expect(save(page)).toHaveText('Not saved');
  const fresh = await restart(context); await openText(fresh, p); const reopened = await openProjectSettings(fresh);
  await expect(reopened.getByLabel('Author', {exact: true})).toHaveValue('Recovered author'); await expect(save(fresh)).toHaveText('Saved');
  expect((await (await fresh.request.get(`/api/projects/${pid}`)).json()).project.author).toBe('Recovered author');
});

test('QC a lost answer to a backup-preferences save does not strand later edits', async ({page}) => {
  const before = await (await page.request.get('/api/backups')).json();
  try {
    await project(page); await openSettings(page, 'Backups'); const interval = page.getByLabel('Interval (minutes)', {exact: true});
    await loseAnswer(page, '**/api/backups/preferences', 'PUT');
    await interval.fill('120'); await interval.blur(); await expect(save(page)).toHaveText('Not saved');
    await interval.fill('180'); await expect(save(page)).toHaveText('Saved');
    expect((await (await page.request.get('/api/backups')).json()).preferences.interval_minutes).toBe(180);
  } finally {
    const now = await (await page.request.get('/api/backups')).json();
    expect((await page.request.put('/api/backups/preferences', {headers, data: {data: before.preferences, expected_version: now.version}})).ok()).toBeTruthy();
  }
});

test('QC an inherited appearance change keeps its recovery when its save fails', async ({page}) => {
  await project(page);
  try {
    let settings = await openSettings(page, 'Appearance'); await settings.getByLabel('Edit appearance for', {exact: true}).selectOption('editor');
    await page.keyboard.press('Escape'); await expect(settings).toHaveCount(0);
    await page.route('**/api/appearance/preferences', route => route.request().method() === 'PUT' ? route.abort() : route.continue());
    settings = await openSettings(page, 'Workspace');
    const attempted = page.waitForRequest(request => request.url().endsWith('/api/appearance/preferences') && request.method() === 'PUT');
    await settings.getByLabel('Inspector width', {exact: true}).evaluate(node => {const range = node as HTMLInputElement; range.value = '480'; range.dispatchEvent(new Event('input', {bubbles: true}));});
    await attempted; await expect(save(page)).not.toHaveText('Saved');
    // Still unsaved after a reload, the width is shown from recovery; once the library can be reached, it is saved.
    page.on('dialog', dialog => dialog.accept()); await page.reload(); await expect(page.locator('.text-scroll[data-mounted="true"]')).toBeVisible();
    settings = await openSettings(page, 'Workspace'); await expect(settings.getByLabel('Inspector width', {exact: true})).toHaveValue('480');
    await page.unroute('**/api/appearance/preferences'); await page.reload();
    await expect.poll(async () => (await (await page.request.get('/api/appearance/context')).json()).layers.global.data.values['inspector-width']).toBe(480);
  } finally {
    const context = await (await page.request.get('/api/appearance/context')).json(), global = context.layers.global, values = {...global.data.values};
    delete values['inspector-width'];
    expect((await page.request.put('/api/appearance/preferences', {headers, data: {project_id: null, layer: 'global', expected_version: global.version, data: {...global.data, values}}})).ok()).toBeTruthy();
  }
});

test('QC closing Project settings with a cleared title leaves no lasting Not saved', async ({page}) => {
  const p = await project(page);
  let settings = await openProjectSettings(page); await settings.getByLabel('Title', {exact: true}).fill('');
  await expect(save(page)).toHaveText('Not saved');
  // Closing says the value was not saved, as closing any autosaving form does, and the bar does not stay at Not saved.
  await page.keyboard.press('Escape'); await expect(settings).toHaveCount(0); await expect(save(page)).toHaveText('Saved');
  await expect(page.locator('#notifications')).toContainText('A change was not saved: a project needs a title.');
  settings = await openProjectSettings(page); const title = settings.getByLabel('Title', {exact: true});
  await expect(title).toHaveValue(p.project.title); await title.fill(p.project.title + ' renamed'); await expect(save(page)).toHaveText('Saved');
  await page.keyboard.press('Escape'); await expect(settings).toHaveCount(0); await expect(save(page)).toHaveText('Saved');
});
