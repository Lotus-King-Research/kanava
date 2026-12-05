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
/** The library applies the first such request, but its answer never reaches the browser. Returns that answer's status. */
async function loseAnswer(page: Page, url: string, method: string) {
  let status = 0;
  await page.route(url, async route => {if (status || route.request().method() !== method) return route.fallback(); status = (await route.fetch()).status(); await route.abort();});
  return () => status;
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
  other.on('dialog', dialog => dialog.accept()); await other.reload();
  await other.getByRole('button', {name: 'Review local recovery', exact: true}).click();
  const theirs = other.getByRole('dialog', {name: 'Recover source draft', exact: true});
  await expect(theirs).toContainText('བོད་གཉིས་པ།'); await expect(theirs).not.toContainText('བོད་དང་པོ།');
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
  await other.reload(); const theirs = other.locator('[data-segment="1"]');
  await theirs.hover(); await theirs.getByRole('button', {name: 'Word boundaries', exact: true}).click();
  await expect(other.getByLabel('Word grouping reason', {exact: true})).toHaveValue('Second window grouping');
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
    const lost = await loseAnswer(page, url, method);
    await control.fill(values[0]); await control.blur(); await expect(save(page)).toHaveText('Not saved'); expect(lost()).toBe(200);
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
    const lost = await loseAnswer(page, '**/api/backups/preferences', 'PUT');
    await interval.fill('120'); await interval.blur(); await expect(save(page)).toHaveText('Not saved'); expect(lost()).toBe(200);
    await interval.fill('180'); await expect(save(page)).toHaveText('Saved');
    expect((await (await page.request.get('/api/backups')).json()).preferences.interval_minutes).toBe(180);
  } finally {
    const now = await (await page.request.get('/api/backups')).json();
    expect((await page.request.put('/api/backups/preferences', {headers, data: {data: before.preferences, expected_version: now.version}})).ok()).toBeTruthy();
  }
});

test('QC an inherited appearance change keeps its recovery when its save fails', async ({page}) => {
  await project(page); const original = (await (await page.request.get('/api/appearance/context')).json()).layers.global;
  try {
    let settings = await openSettings(page, 'Appearance'); await settings.getByLabel('Edit appearance for', {exact: true}).selectOption('editor');
    await page.keyboard.press('Escape'); await expect(settings).toHaveCount(0);
    await page.route('**/api/appearance/preferences', route => route.request().method() === 'PUT' ? route.abort() : route.continue());
    settings = await openSettings(page, 'Workspace');
    const failed = page.waitForEvent('requestfailed', request => request.url().endsWith('/api/appearance/preferences') && request.method() === 'PUT');
    await settings.getByLabel('Inspector width', {exact: true}).evaluate(node => {const range = node as HTMLInputElement; range.value = '480'; range.dispatchEvent(new Event('input', {bubbles: true}));});
    await failed; await expect(save(page)).not.toHaveText('Saved');
    // Still unsaved after a reload, the width is shown from recovery; once the library can be reached, it is saved.
    page.on('dialog', dialog => dialog.accept()); await page.reload(); await expect(page.locator('.text-scroll[data-mounted="true"]')).toBeVisible();
    settings = await openSettings(page, 'Workspace'); await expect(settings.getByLabel('Inspector width', {exact: true})).toHaveValue('480');
    await page.unroute('**/api/appearance/preferences'); await page.reload();
    await expect.poll(async () => (await (await page.request.get('/api/appearance/context')).json()).layers.global.data.values['inspector-width']).toBe(480);
  } finally {await page.unroute('**/api/appearance/preferences'); await restoreGlobal(page, original);}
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

// Review follow-up for #216 (#221).
async function inspectorWidth(page: Page, width: number) {
  const settings = await openSettings(page, 'Workspace');
  await settings.getByLabel('Inspector width', {exact: true}).evaluate((node, width) => {const range = node as HTMLInputElement; range.value = String(width); range.dispatchEvent(new Event('input', {bubbles: true}));}, width);
}
async function editLayer(page: Page, layer: string) {
  const settings = await openSettings(page, 'Appearance'); await settings.getByLabel('Edit appearance for', {exact: true}).selectOption(layer);
  await page.keyboard.press('Escape'); await expect(settings).toHaveCount(0);
}
/** Puts the Global appearance layer back as it was. */
async function restoreGlobal(page: Page, original: {data: unknown}) {
  const global = (await (await page.request.get('/api/appearance/context')).json()).layers.global;
  expect((await page.request.put('/api/appearance/preferences', {headers, data: {project_id: null, layer: 'global', expected_version: global.version, data: original.data}})).ok()).toBeTruthy();
}

test('QC #221 another window saving the same settings keeps this window\'s unsaved ones', async ({page, context}) => {
  const p = await project(page), pid = p.project.project_id, other = await context.newPage(); await openText(other, p);
  const second = await openProjectSettings(other), first = await openProjectSettings(page);
  await page.route(`**/api/projects/${pid}/management`, route => route.abort());
  const author = first.getByLabel('Author', {exact: true}); await author.fill('Unsaved in the first window'); await author.blur();
  await expect(save(page)).toHaveText('Not saved');
  const description = second.getByLabel('Description', {exact: true}); await description.fill('Saved in the second window'); await description.blur();
  await expect(save(other)).toHaveText('Saved');
  // The first window closes last, so a new window takes up its identity and finds its unsaved settings.
  await other.close(); const fresh = await restart(context); await openText(fresh, p); const reopened = await openProjectSettings(fresh);
  await expect(reopened.getByLabel('Author', {exact: true})).toHaveValue('Unsaved in the first window'); await expect(save(fresh)).toHaveText('Saved');
  expect((await (await fresh.request.get(`/api/projects/${pid}`)).json()).project).toMatchObject({author: 'Unsaved in the first window', description: 'Saved in the second window'});
});

test('QC #221 an edit reverted after a lost answer is what reopening saves', async ({page, context}) => {
  const p = await project(page), pid = p.project.project_id, settings = await openProjectSettings(page), title = settings.getByLabel('Title', {exact: true});
  let calls = 0, applied = 0;
  // The first answer is lost; after that the library cannot be reached.
  await page.route(`**/api/projects/${pid}/management`, async route => {if (++calls === 1) applied = (await route.fetch()).status(); await route.abort();});
  await title.fill('Renamed with a lost answer'); await title.blur(); await expect(save(page)).toHaveText('Not saved');
  // The library applied the rename whose answer was lost.
  expect(applied).toBe(200); expect((await (await page.request.get(`/api/projects/${pid}`)).json()).project.title).toBe('Renamed with a lost answer');
  await title.fill(p.project.title); await title.blur(); await expect.poll(() => calls).toBe(2);
  const fresh = await restart(context); await openText(fresh, p); const reopened = await openProjectSettings(fresh);
  await expect.poll(async () => (await (await fresh.request.get(`/api/projects/${pid}`)).json()).project.title).toBe(p.project.title);
  await expect(reopened.getByLabel('Title', {exact: true})).toHaveValue(p.project.title); await expect(save(fresh)).toHaveText('Saved');
});

test('QC #221 a required field cleared while a save is retried is not sent', async ({page}) => {
  const p = await project(page), pid = p.project.project_id, settings = await openProjectSettings(page), title = settings.getByLabel('Title', {exact: true});
  const titles: string[] = [], operations: string[] = [], statuses: number[] = []; let release!: () => void; const held = new Promise<void>(resolve => {release = resolve;});
  await page.route(`**/api/projects/${pid}/management`, async route => {
    const body = route.request().postDataJSON(); titles.push(body.title); operations.push(body.operation_id);
    if (titles.length === 1) {statuses.push((await route.fetch()).status()); await route.abort(); return;}
    if (titles.length === 2) await held;
    const response = await route.fetch(); statuses.push(response.status()); await route.fulfill({response});
  });
  await title.fill('Renamed with a lost answer'); await title.blur(); await expect(save(page)).toHaveText('Not saved');
  const author = settings.getByLabel('Author', {exact: true}); await author.fill('Sent again'); await author.blur();
  await expect.poll(() => titles.length).toBe(2);
  // The save is the lost request sent again, not a new one: the retry's check of the form comes after its answer.
  expect(operations[1]).toBe(operations[0]); expect(titles[1]).toBe('Renamed with a lost answer');
  await title.fill(''); release();
  await expect.poll(() => statuses.length).toBe(2); expect(statuses).toEqual([200, 200]);
  await expect(save(page)).toHaveText('Not saved'); await page.waitForTimeout(500);
  expect(titles).not.toContain(''); expect(titles).toHaveLength(2);
});

test('QC #221 a name the library trimmed does not hide a newer unsaved name', async ({page, context}) => {
  const p = await project(page, 'source'), sid = p.source_edition.source_edition_id, settings = await openProjectSettings(page, 'Sources');
  const name = settings.getByLabel('Original source', {exact: true});
  await name.fill('  Spaced source name  '); await name.blur(); await expect(save(page)).toHaveText('Saved');
  // The library keeps the name trimmed, so the saved name differs from the one this window sent.
  expect((await (await page.request.get(`/api/projects/${p.project.project_id}`)).json()).source_editions[0].name).toBe('Spaced source name');
  await page.route(`**/api/source-editions/${sid}`, route => route.request().method() === 'PATCH' ? route.abort() : route.continue());
  await name.fill('Newer source name'); await name.blur(); await expect(save(page)).toHaveText('Not saved');
  const fresh = await restart(context); await openText(fresh, p); const reopened = await openProjectSettings(fresh, 'Sources');
  await expect(reopened.getByLabel('Original source', {exact: true})).toHaveValue('Newer source name'); await expect(save(fresh)).toHaveText('Saved');
  expect((await (await fresh.request.get(`/api/projects/${p.project.project_id}`)).json()).source_editions[0].name).toBe('Newer source name');
});

test('QC #221 an inherited appearance change in one window keeps another window\'s unsaved layer edit', async ({page, context}) => {
  const p = await project(page), original = (await (await page.request.get('/api/appearance/context')).json()).layers.global;
  const parameter = (await (await page.request.get('/api/appearance/registry')).json()).parameters.find((item: {type: string; group: string}) => item.type === 'number' && item.group === 'Translation');
  const value = parameter.minimum === Number(parameter.default) ? parameter.maximum : parameter.minimum;
  try {
    // The second window is open first and edits the Editor layer, so Global is inherited there.
    const other = await context.newPage(); await openText(other, p); await editLayer(other, 'editor');
    // The first window edits Global itself; its save fails, so the edit waits in recovery.
    await page.route('**/api/appearance/preferences', route => route.request().method() === 'PUT' ? route.abort() : route.continue());
    let settings = await openSettings(page, 'Appearance'); await settings.getByLabel('Edit appearance for', {exact: true}).selectOption('global');
    const failed = page.waitForEvent('requestfailed', request => request.url().endsWith('/api/appearance/preferences'));
    const numeric = settings.locator(`[data-parameter="${parameter.key}"] input[type="number"]`); await numeric.fill(String(value)); await numeric.blur(); await failed;
    // The second window changes the inherited inspector width, which saves to Global.
    const saved = other.waitForResponse(response => response.url().endsWith('/api/appearance/preferences') && response.request().method() === 'PUT' && response.ok());
    await inspectorWidth(other, 480); await saved; await other.close();
    await page.reload(); settings = await openSettings(page, 'Appearance');
    await expect(settings.locator(`[data-parameter="${parameter.key}"] input[type="number"]`)).toHaveValue(String(value));
  } finally {await page.unroute('**/api/appearance/preferences'); await restoreGlobal(page, original);}
});

test('QC #221 an inherited appearance change made while another saves is the one kept', async ({page}) => {
  await project(page); const original = (await (await page.request.get('/api/appearance/context')).json()).layers.global;
  try {
    await editLayer(page, 'editor');
    let release!: () => void; const held = new Promise<void>(resolve => {release = resolve;}); let first = true;
    const sent = page.waitForRequest(request => request.url().endsWith('/api/appearance/preferences') && request.method() === 'PUT');
    await page.route('**/api/appearance/preferences', async route => {if (route.request().method() === 'PUT' && first) {first = false; await held;} await route.continue();});
    await inspectorWidth(page, 400); await sent;
    await page.getByRole('region', {name: 'Settings', exact: true}).getByLabel('Inspector width', {exact: true}).evaluate(node => {const range = node as HTMLInputElement; range.value = '450'; range.dispatchEvent(new Event('input', {bubbles: true}));});
    release();
    await expect.poll(async () => (await (await page.request.get('/api/appearance/context')).json()).layers.global.data.values['inspector-width'], {timeout: 8000}).toBe(450);
  } finally {await page.unroute('**/api/appearance/preferences'); await restoreGlobal(page, original);}
});

// Review follow-up for #229 (#230).
const projectTitle = async (page: Page, pid: string) => (await (await page.request.get(`/api/projects/${pid}`)).json()).project as {title: string; author: string; description: string; entity_version: number};
const globalWidth = async (page: Page) => (await (await page.request.get('/api/appearance/context')).json()).layers.global.data.values['inspector-width'];

test('QC #230 a rename the library never received, then reverted, is reverted again after reopening sends it', async ({page, context}) => {
  const p = await project(page), pid = p.project.project_id, before = await projectTitle(page, pid), settings = await openProjectSettings(page), title = settings.getByLabel('Title', {exact: true});
  // The library cannot be reached: the rename waits unanswered, and so does the edit back.
  await page.route(`**/api/projects/${pid}/management`, route => route.abort());
  await title.fill('Renamed while unreachable'); await title.blur(); await expect(save(page)).toHaveText('Not saved');
  await title.fill(p.project.title); await title.blur(); await expect(save(page)).toHaveText('Not saved');
  expect((await projectTitle(page, pid)).title).toBe(p.project.title);
  const fresh = await restart(context); await openText(fresh, p); const reopened = await openProjectSettings(fresh);
  // Reopening sends the rename again, which applies now, and then the title the window was left with.
  await expect.poll(async () => (await projectTitle(fresh, pid)).entity_version).toBe(before.entity_version + 2);
  expect((await projectTitle(fresh, pid)).title).toBe(p.project.title);
  await expect(reopened.getByLabel('Title', {exact: true})).toHaveValue(p.project.title); await expect(save(fresh)).toHaveText('Saved');
});

test('QC #230 a request sent again on reopening without an answer, then refused, keeps what another window saved', async ({page, context}) => {
  const p = await project(page), pid = p.project.project_id, other = await context.newPage(); await openText(other, p);
  const second = await openProjectSettings(other), first = await openProjectSettings(page);
  await page.route(`**/api/projects/${pid}/management`, route => route.abort());
  const author = first.getByLabel('Author', {exact: true}); await author.fill('Unsaved in the first window'); await author.blur(); await expect(save(page)).toHaveText('Not saved');
  const description = second.getByLabel('Description', {exact: true}); await description.fill('Saved in the second window'); await description.blur(); await expect(save(other)).toHaveText('Saved');
  // Reopened, the first window's request goes unanswered once; sent again, the library refuses it for the newer version.
  await other.close(); const fresh = await restart(context); let calls = 0;
  await fresh.route(`**/api/projects/${pid}/management`, route => ++calls === 1 ? route.abort() : route.continue());
  await openText(fresh, p); const reopened = await openProjectSettings(fresh);
  await expect(reopened.getByLabel('Author', {exact: true})).toHaveValue('Unsaved in the first window');
  await expect(reopened.getByLabel('Description', {exact: true})).toHaveValue('Saved in the second window');
  await expect.poll(async () => {const saved = await projectTitle(fresh, pid); return [saved.author, saved.description];}).toEqual(['Unsaved in the first window', 'Saved in the second window']);
  await expect(save(fresh)).toHaveText('Saved'); expect(calls).toBeGreaterThanOrEqual(3);
});

test('QC #230 after an older answer comes again, editing back to its values is saved', async ({page, context}) => {
  const p = await project(page), pid = p.project.project_id, first = await openProjectSettings(page), title = first.getByLabel('Title', {exact: true});
  const lost = await loseAnswer(page, `**/api/projects/${pid}/management`, 'PATCH');
  await title.fill('First window title'); await title.blur(); await expect(save(page)).toHaveText('Not saved'); expect(lost()).toBe(200);
  // Another window, opened after that rename applied, renames the project again.
  const other = await context.newPage(); await openText(other, p); const second = await openProjectSettings(other);
  await second.getByLabel('Title', {exact: true}).fill('Second window title'); await second.getByLabel('Title', {exact: true}).blur(); await expect(save(other)).toHaveText('Saved');
  await other.close(); const fresh = await restart(context); await openText(fresh, p); const reopened = await openProjectSettings(fresh);
  const shown = reopened.getByLabel('Title', {exact: true}); await expect(shown).toHaveValue('Second window title'); await expect(save(fresh)).toHaveText('Saved');
  // The lost answer, sent again, is older than what the form shows: editing back to its title is a change to save.
  await shown.fill('First window title'); await shown.blur(); await expect(save(fresh)).toHaveText('Saved');
  await expect.poll(async () => (await projectTitle(fresh, pid)).title).toBe('First window title');
});

test('QC #230 a copy kept before versions were recorded recovers a newer name over a trimmed one', async ({page}) => {
  const p = await project(page, 'source'), sid = p.source_edition.source_edition_id;
  const source = (await (await page.request.get(`/api/projects/${p.project.project_id}`)).json()).source_editions[0], operation = crypto.randomUUID();
  // The version before #221 kept one copy for every window, without versions. Its request was applied, trimmed, and its
  // answer lost; a newer name was typed after it.
  const request = {expected_revision: source.entity_version, name: '  Spaced source name  '};
  expect((await page.request.patch(`/api/source-editions/${sid}`, {headers, data: {operation_id: operation, ...request}})).ok()).toBeTruthy();
  await page.evaluate(([key, value]) => localStorage.setItem(key, value), [`kanava-settings:source:${sid}`, JSON.stringify({base: {name: source.name}, values: {name: 'Newer source name'}, attempt: {values: {name: '  Spaced source name  '}, request, operation}})]);
  const settings = await openProjectSettings(page, 'Sources');
  await expect(settings.getByLabel('Original source', {exact: true})).toHaveValue('Newer source name'); await expect(save(page)).toHaveText('Saved');
  await expect.poll(async () => (await (await page.request.get(`/api/projects/${p.project.project_id}`)).json()).source_editions[0].name).toBe('Newer source name');
});

test('QC #230 a stalled request sent again on reopening leaves the other backup controls usable', async ({page}) => {
  await page.goto('/'); await chooseProject(page, /Typography and editing fixture/);
  const status = await (await page.request.get('/api/backups')).json(), values = {...status.preferences, interval_minutes: status.preferences.interval_minutes === 120 ? 180 : 120};
  // A window left a change to the backup preferences whose answer was lost; the library now does not answer at all.
  await page.evaluate(([key, value]) => localStorage.setItem(key, value), [`kanava-settings:backups:${status.library}`, JSON.stringify({base: status.preferences, version: status.version, values,
    attempt: {values, version: status.version, request: {data: {schema_version: 1, ...values}, expected_version: status.version}, operation: crypto.randomUUID()}})]);
  await page.route('**/api/backups/preferences', () => {});
  const settings = await openSettings(page, 'Backups'), backUp = settings.getByRole('button', {name: 'Back up now', exact: true});
  await expect(backUp).toBeEnabled({timeout: 3000});
  await expect(settings.getByText('Restore a portable archive', {exact: true})).toBeVisible();
  await expect(settings.getByLabel('Interval (minutes)', {exact: true})).toBeDisabled();
  // While the preferences wait, Back up now queues a backup (#247).
  const queued = page.waitForResponse(response => response.url().endsWith('/api/backups') && response.request().method() === 'POST');
  await backUp.click(); const task = await (await queued).json();
  await expect(page.locator('#notifications')).toContainText('Backup queued.');
  expect((await (await page.request.get('/api/backups')).json()).tasks.map((item: {task_id: string}) => item.task_id)).toContain(task.task_id);
  await expect(settings.getByLabel('Interval (minutes)', {exact: true})).toBeDisabled();
  // Unanswered in time, the request stays unknown and the preferences show what this window left.
  await expect(settings.getByLabel('Interval (minutes)', {exact: true})).toBeEnabled({timeout: 15000});
  await expect(settings.getByLabel('Interval (minutes)', {exact: true})).toHaveValue(String(values.interval_minutes));
});

test('QC #230 an inherited change passed over while its layer was edited is recovered when Publish inherits it', async ({page}) => {
  const p = await project(page), context = await (await page.request.get('/api/appearance/context')).json(), original = context.layers.global;
  try {
    await editLayer(page, 'editor');
    // The inherited inspector width saves to Global, which cannot be reached: the change waits in this window's copy.
    await page.route('**/api/appearance/preferences', route => route.request().method() === 'PUT' ? route.abort() : route.continue());
    const failed = page.waitForEvent('requestfailed', request => request.url().endsWith('/api/appearance/preferences'));
    await inspectorWidth(page, 470); await failed; await page.keyboard.press('Escape');
    // Reopened editing Global itself, the change is passed over there.
    await page.evaluate(key => localStorage.setItem(key, 'global'), `kanava-appearance-scope:${context.library_id}:${p.project.project_id}`);
    await page.reload(); await expect(page.locator('.text-scroll[data-mounted="true"]')).toBeVisible(); await page.unroute('**/api/appearance/preferences');
    expect(await globalWidth(page)).toBe(original.data.values['inspector-width']);
    // Publish edits the publication layer, which inherits Global: the change applies there and saves.
    const settings = await openSettings(page, 'Appearance'); await settings.getByRole('button', {name: 'Open publication typography', exact: true}).click();
    await expect(page.getByRole('region', {name: 'Publish', exact: true})).toBeVisible();
    await expect.poll(() => globalWidth(page), {timeout: 8000}).toBe(470);
  } finally {await page.unroute('**/api/appearance/preferences'); await restoreGlobal(page, original);}
});

test('QC #230 an inherited change kept by the previous version is recovered when its view reopens', async ({page}) => {
  const p = await project(page), pid = p.project.project_id, layers = async () => (await (await page.request.get(`/api/appearance/context?project_id=${pid}&view=editor`)).json());
  const parameter = (await (await page.request.get('/api/appearance/registry')).json()).parameters.find((item: {type: string; group: string}) => item.type === 'number' && item.group === 'Translation');
  const value = parameter.minimum === Number(parameter.default) ? parameter.maximum : parameter.minimum;
  await editLayer(page, 'editor'); const context = await layers(), layer = context.layers.project;
  // The version before #221 kept an unsaved change to the inherited project layer in that layer's own copy, which only
  // editing that layer itself would read.
  await page.evaluate(([key, kept]) => localStorage.setItem(key, kept), [`kanava-appearance:${context.library_id}:${layer.scope}`,
    JSON.stringify({version: layer.version, data: {...layer.data, values: {...layer.data.values, [parameter.key]: value}}, touched: [parameter.key]})]);
  await page.reload(); await expect.poll(async () => (await layers()).layers.project.data.values[parameter.key], {timeout: 8000}).toBe(value);
});

test('QC #230 an inherited change whose save starts while another is answered late is the one kept', async ({page}) => {
  await project(page); const original = (await (await page.request.get('/api/appearance/context')).json()).layers.global;
  try {
    await editLayer(page, 'editor');
    let release!: () => void; const held = new Promise<void>(resolve => {release = resolve;}); let first = true;
    const sent = page.waitForRequest(request => request.url().endsWith('/api/appearance/preferences') && request.method() === 'PUT');
    await page.route('**/api/appearance/preferences', async route => {if (route.request().method() === 'PUT' && first) {first = false; await held;} await route.continue();});
    await inspectorWidth(page, 400); await sent;
    await page.getByRole('region', {name: 'Settings', exact: true}).getByLabel('Inspector width', {exact: true}).evaluate(node => {const range = node as HTMLInputElement; range.value = '450'; range.dispatchEvent(new Event('input', {bubbles: true}));});
    // The second change's own save starts, and waits, before the first is answered.
    await page.waitForTimeout(900); release();
    await expect.poll(() => globalWidth(page), {timeout: 8000}).toBe(450);
  } finally {await page.unroute('**/api/appearance/preferences'); await restoreGlobal(page, original);}
});

test('QC #230 a newer inherited change outlives a failed save after an earlier one saved', async ({page}) => {
  await project(page); const original = (await (await page.request.get('/api/appearance/context')).json()).layers.global;
  try {
    await editLayer(page, 'editor');
    let release!: () => void; const held = new Promise<void>(resolve => {release = resolve;}); let calls = 0;
    const sent = page.waitForRequest(request => request.url().endsWith('/api/appearance/preferences') && request.method() === 'PUT');
    // The first save waits, then goes through; the next cannot reach the library.
    await page.route('**/api/appearance/preferences', async route => {if (route.request().method() !== 'PUT') return route.continue(); if (++calls === 1) {await held; return route.continue();} return route.abort();});
    await inspectorWidth(page, 400); await sent;
    await page.getByRole('region', {name: 'Settings', exact: true}).getByLabel('Inspector width', {exact: true}).evaluate(node => {const range = node as HTMLInputElement; range.value = '450'; range.dispatchEvent(new Event('input', {bubbles: true}));});
    const failed = page.waitForEvent('requestfailed', request => request.url().endsWith('/api/appearance/preferences'));
    release(); await failed; expect(await globalWidth(page)).toBe(400);
    await page.unroute('**/api/appearance/preferences'); await page.reload();
    await expect.poll(() => globalWidth(page), {timeout: 8000}).toBe(450);
  } finally {await page.unroute('**/api/appearance/preferences'); await restoreGlobal(page, original);}
});

// Review follow-up for #245 (#247).
const translationParameter = async (page: Page) => {
  const parameter = (await (await page.request.get('/api/appearance/registry')).json()).parameters.find((item: {type: string; group: string}) => item.type === 'number' && item.group === 'Translation');
  return {parameter, value: parameter.minimum === Number(parameter.default) ? parameter.maximum : parameter.minimum};
};
const appearanceContext = async (page: Page, pid: string) => (await page.request.get(`/api/appearance/context?project_id=${pid}&view=editor`)).json();

test('QC #247 a copy kept by the previous version that clears an override stays for its layer, which then clears it', async ({page}) => {
  const p = await project(page), pid = p.project.project_id, {parameter, value} = await translationParameter(page);
  let context = await appearanceContext(page, pid), layer = context.layers.project;
  expect((await page.request.put('/api/appearance/preferences', {headers, data: {project_id: pid, layer: 'project', expected_version: layer.version, data: {...layer.data, values: {...layer.data.values, [parameter.key]: value}}}})).ok()).toBeTruthy();
  context = await appearanceContext(page, pid); layer = context.layers.project;
  const key = `kanava-appearance:${context.library_id}:${layer.scope}`, values = {...layer.data.values};delete values[parameter.key];
  // The version before #221 kept a draft of the project layer that resets the override to the inherited value.
  await editLayer(page, 'editor');
  await page.evaluate(([key, kept]) => localStorage.setItem(key, kept), [key, JSON.stringify({version: layer.version, data: {...layer.data, values}, touched: [parameter.key]})]);
  await page.reload(); await expect(page.locator('.text-scroll[data-mounted="true"]')).toBeVisible();
  // This window's changes to an inherited layer cannot clear an override, so the copy, its only recovery, stays.
  expect(await page.evaluate(key => localStorage.getItem(key), key)).not.toBeNull();
  expect((await appearanceContext(page, pid)).layers.project.data.values[parameter.key]).toBe(value);
  // Editing the layer itself recovers the draft, which clears the override.
  await editLayer(page, 'project');
  await expect.poll(async () => (await appearanceContext(page, pid)).layers.project.data.values[parameter.key], {timeout: 8000}).toBeUndefined();
});

test('QC #247 another window switching layers leaves this window\'s unsaved layer edit to this window', async ({page, context}) => {
  const p = await project(page), pid = p.project.project_id, {parameter, value} = await translationParameter(page);
  const start = await appearanceContext(page, pid), key = `kanava-appearance:${start.library_id}:${start.layers.project.scope}`;
  // The second window edits the Editor layer, so the project layer is inherited there.
  const other = await context.newPage(); await openText(other, p); await editLayer(other, 'editor');
  // This window edits the project layer itself, which cannot be saved: the edit waits in the layer's copy.
  await page.route('**/api/appearance/preferences', route => route.request().method() === 'PUT' ? route.abort() : route.continue());
  const settings = await openSettings(page, 'Appearance'); await settings.getByLabel('Edit appearance for', {exact: true}).selectOption('project');
  const failed = page.waitForEvent('requestfailed', request => request.url().endsWith('/api/appearance/preferences'));
  const numeric = settings.locator(`[data-parameter="${parameter.key}"] input[type="number"]`); await numeric.fill(String(value)); await numeric.blur(); await failed;
  // The draft is this window's own copy (#285).
  const own = `${key}:${await page.evaluate(() => sessionStorage.getItem('kanava-client'))}`;
  expect(await page.evaluate(own => localStorage.getItem(own), own)).not.toBeNull();
  // The second window, which cannot save either, edits another layer: the copy is not its to take up.
  await other.route('**/api/appearance/preferences', route => route.request().method() === 'PUT' ? route.abort() : route.continue());
  await editLayer(other, 'global');
  expect(await page.evaluate(own => localStorage.getItem(own), own)).not.toBeNull();
  // Reopened once the library can be reached, this window recovers its edit and saves it.
  await page.unroute('**/api/appearance/preferences'); page.on('dialog', dialog => dialog.accept()); await page.reload();
  await expect.poll(async () => (await appearanceContext(page, pid)).layers.project.data.values[parameter.key], {timeout: 8000}).toBe(value);
});

test('QC #247 an inherited change that a direct save completed does not come back over a later edit back', async ({page}) => {
  const p = await project(page), pid = p.project.project_id, original = (await (await page.request.get('/api/appearance/context')).json()).layers.global;
  try {
    // Global holds an inspector width of its own.
    expect((await page.request.put('/api/appearance/preferences', {headers, data: {project_id: null, layer: 'global', expected_version: original.version, data: {...original.data, values: {...original.data.values, 'inspector-width': 420}}}})).ok()).toBeTruthy();
    await page.reload(); await expect(page.locator('.text-scroll[data-mounted="true"]')).toBeVisible();
    await editLayer(page, 'editor');
    // The inherited width saves to Global, which cannot be reached: the change waits in this window's copy.
    await page.route('**/api/appearance/preferences', route => route.request().method() === 'PUT' ? route.abort() : route.continue());
    const failed = page.waitForEvent('requestfailed', request => request.url().endsWith('/api/appearance/preferences'));
    await inspectorWidth(page, 470); await failed; await page.keyboard.press('Escape');
    // Reopened editing Global itself, the change is passed over there.
    const {library_id} = await (await page.request.get('/api/appearance/context')).json();
    await page.evaluate(key => localStorage.setItem(key, 'global'), `kanava-appearance-scope:${library_id}:${pid}`);
    page.on('dialog', dialog => dialog.accept()); await page.reload(); await expect(page.locator('.text-scroll[data-mounted="true"]')).toBeVisible();
    await page.unroute('**/api/appearance/preferences');
    // Global itself is set to that width, saved, and set back.
    const saved = () => page.waitForResponse(response => response.url().endsWith('/api/appearance/preferences') && response.request().method() === 'PUT' && response.ok());
    let done = saved(); await inspectorWidth(page, 470); await done; expect(await globalWidth(page)).toBe(470);
    done = saved();
    await page.getByRole('region', {name: 'Settings', exact: true}).getByLabel('Inspector width', {exact: true}).evaluate(node => {const range = node as HTMLInputElement; range.value = '420'; range.dispatchEvent(new Event('input', {bubbles: true}));});
    await done; expect(await globalWidth(page)).toBe(420); await page.keyboard.press('Escape');
    // Editing another layer inherits Global again; the change the direct save completed stays done.
    await editLayer(page, 'editor'); await page.waitForTimeout(1500);
    expect(await globalWidth(page)).toBe(420);
  } finally {await page.unroute('**/api/appearance/preferences'); await restoreGlobal(page, original);}
});

test('QC #247 a name the library trimmed keeps the newer unsaved name when reopening sends its request without an answer', async ({page, context}) => {
  const p = await project(page, 'source'), sid = p.source_edition.source_edition_id, settings = await openProjectSettings(page, 'Sources');
  const name = settings.getByLabel('Original source', {exact: true});
  // The rename applies, trimmed, but its answer is lost; then the library cannot be reached for the newer name.
  const lost = await loseAnswer(page, `**/api/source-editions/${sid}`, 'PATCH');
  await name.fill('  Spaced source name  '); await name.blur(); await expect(save(page)).toHaveText('Not saved'); expect(lost()).toBe(200);
  await page.route(`**/api/source-editions/${sid}`, route => route.request().method() === 'PATCH' ? route.abort() : route.fallback());
  await name.fill('Newer source name'); await name.blur(); await expect(save(page)).toHaveText('Not saved');
  // Reopened, the rename sent again goes unanswered once, and is answered when sent again.
  const fresh = await restart(context); let calls = 0;
  await fresh.route(`**/api/source-editions/${sid}`, route => route.request().method() === 'PATCH' && ++calls === 1 ? route.abort() : route.continue());
  await openText(fresh, p); const reopened = await openProjectSettings(fresh, 'Sources');
  await expect(reopened.getByLabel('Original source', {exact: true})).toHaveValue('Newer source name');
  await expect.poll(async () => (await (await fresh.request.get(`/api/projects/${p.project.project_id}`)).json()).source_editions[0].name).toBe('Newer source name');
  await expect(save(fresh)).toHaveText('Saved');
});

test('QC #247 an older answer sent again never puts its edition name back for Archive edition to send', async ({page, context}) => {
  const p = await project(page), pid = p.project.project_id;
  const current = await page.getByLabel('Translation edition', {exact: true}).inputValue();
  const editions = (await (await page.request.get(`/api/projects/${pid}`)).json()).editions as {translation_edition_id: string}[];
  const eid = editions.find(edition => edition.translation_edition_id !== current)!.translation_edition_id;
  const item = (settings: Locator) => settings.locator(`[data-edition="${eid}"]`);
  let settings = await openProjectSettings(page, 'Editions');
  const lost = await loseAnswer(page, `**/api/editions/${eid}`, 'PATCH');
  const first = item(settings).getByLabel('Edition name', {exact: true}); await first.fill('First window name'); await first.blur();
  await expect(save(page)).toHaveText('Not saved'); expect(lost()).toBe(200);
  // Another window, opened after that rename applied, renames the edition again.
  const other = await context.newPage(); await openText(other, p); const second = item(await openProjectSettings(other, 'Editions')).getByLabel('Edition name', {exact: true});
  await second.fill('Second window name'); await second.blur(); await expect(save(other)).toHaveText('Saved');
  await other.close(); const fresh = await restart(context); await openText(fresh, p); settings = await openProjectSettings(fresh, 'Editions');
  await expect(item(settings).getByLabel('Edition name', {exact: true})).toHaveValue('Second window name'); await expect(save(fresh)).toHaveText('Saved');
  await expect(item(settings).locator('h4')).toHaveText('Second window name');
  // Archiving sends the name the edition has now.
  await item(settings).getByRole('button', {name: 'Archive edition', exact: true}).click();
  await fresh.getByRole('dialog', {name: 'Archive this edition?', exact: true}).getByRole('button', {name: 'Archive edition', exact: true}).click();
  await expect.poll(async () => (await (await fresh.request.get(`/api/projects/${pid}`)).json()).editions.find((edition: {translation_edition_id: string}) => edition.translation_edition_id === eid)?.archived).toBe(true);
  expect((await (await fresh.request.get(`/api/projects/${pid}`)).json()).editions.find((edition: {translation_edition_id: string}) => edition.translation_edition_id === eid).name).toBe('Second window name');
});

test('QC #247 a request sent again after reopening timed out never holds up later backup-preference saves', async ({page}) => {
  test.setTimeout(60000);
  await page.goto('/'); await chooseProject(page, /Typography and editing fixture/);
  const status = await (await page.request.get('/api/backups')).json(), values = {...status.preferences, interval_minutes: status.preferences.interval_minutes === 120 ? 180 : 120};
  await page.evaluate(([key, value]) => localStorage.setItem(key, value), [`kanava-settings:backups:${status.library}`, JSON.stringify({base: status.preferences, version: status.version, values,
    attempt: {values, version: status.version, request: {data: {schema_version: 1, ...values}, expected_version: status.version}, operation: crypto.randomUUID()}})]);
  // The library answers neither the request sent again on reopening nor the one right after.
  let stalled = 0; await page.route('**/api/backups/preferences', route => {if (++stalled > 2) return route.continue();});
  try {
    const settings = await openSettings(page, 'Backups'), interval = settings.getByLabel('Interval (minutes)', {exact: true});
    await expect(interval).toBeEnabled({timeout: 15000});
    // That one gives up in time too, so the save after it is not held up behind it.
    await expect(save(page)).toHaveText('Not saved', {timeout: 15000});
    await interval.fill('240'); await interval.blur(); await expect(save(page)).toHaveText('Saved');
    await expect.poll(async () => (await (await page.request.get('/api/backups')).json()).preferences.interval_minutes).toBe(240);
  } finally {
    // Requests held unanswered may still arrive once released, so the preferences are put back until that holds.
    await page.unroute('**/api/backups/preferences');
    for (let attempt = 0; attempt < 5; attempt++) {
      const now = await (await page.request.get('/api/backups')).json();
      if ((await page.request.put('/api/backups/preferences', {headers, data: {data: status.preferences, expected_version: now.version}})).ok()) break;
      await page.waitForTimeout(300);
    }
  }
});

test('QC #247 moving the identities the previous version listed never lowers a newer time recorded meanwhile', async ({page, context}) => {
  await page.goto('/'); await page.waitForFunction(() => sessionStorage.getItem('kanava-client'));
  // Two identities no window holds; the previous version's list has the first at an older time than the second.
  const newest = crypto.randomUUID(), older = crypto.randomUUID(), now = Date.now();
  await page.evaluate(([newest, older, now]) => {
    localStorage.setItem('kanava-clients', JSON.stringify({[newest]: Number(now) - 60000}));
    localStorage.setItem('kanava-client-seen::' + older, String(Number(now) - 30000));
  }, [newest, older, String(now)]);
  // While the next window moves that list and looks the first identity up, the window holding it records a newer time.
  await context.addInitScript(([newest, at]) => {
    const getItem = Storage.prototype.getItem;let raced = false;
    Storage.prototype.getItem = function (name: string) {
      const value = getItem.call(this, name);
      if (!raced && name.startsWith('kanava-client-') && name.endsWith(':' + newest)) {raced = true;localStorage.setItem('kanava-client-seen::' + newest, at);}
      return value;
    };
  }, [newest, String(now - 10000)]);
  const fresh = await context.newPage(); await fresh.goto('/'); await fresh.waitForFunction(() => sessionStorage.getItem('kanava-client'));
  // The newer time stands, so the new window takes up that identity, the most recently used.
  expect(await fresh.evaluate(() => sessionStorage.getItem('kanava-client'))).toBe(newest);
});

// Review follow-up for #265 (#285).
const numberParameters = async (page: Page) => {
  const parameters = (await (await page.request.get('/api/appearance/registry')).json()).parameters.filter((item: {type: string}) => item.type === 'number').slice(0, 2);
  return parameters.map((parameter: {key: string; minimum: number; maximum: number; default: unknown}) => ({key: parameter.key, value: parameter.minimum === Number(parameter.default) ? parameter.maximum : parameter.minimum}));
};

test('QC #285 this window\'s draft of a layer it edited outranks its older unsaved change to that layer', async ({page}) => {
  const p = await project(page), pid = p.project.project_id, start = await (await page.request.get('/api/appearance/context')).json(), original = start.layers.global;
  const scope = `kanava-appearance-scope:${start.library_id}:${pid}`, text = page.locator('.text-scroll[data-mounted="true"]');
  const unreachable = () => page.route('**/api/appearance/preferences', route => route.request().method() === 'PUT' ? route.abort() : route.continue());
  const failure = () => page.waitForEvent('requestfailed', request => request.url().endsWith('/api/appearance/preferences'));
  try {
    // Global holds an inspector width of its own.
    expect((await page.request.put('/api/appearance/preferences', {headers, data: {project_id: null, layer: 'global', expected_version: original.version, data: {...original.data, values: {...original.data.values, 'inspector-width': 420}}}})).ok()).toBeTruthy();
    await page.reload(); await expect(text).toBeVisible(); await editLayer(page, 'editor');
    // The library cannot be reached: an inherited change of the width waits in this window's copy.
    await unreachable(); let failed = failure(); await inspectorWidth(page, 470); await failed; await page.keyboard.press('Escape');
    // Reopened editing Global itself, the width is changed again there, and that draft cannot be saved either.
    page.on('dialog', dialog => dialog.accept());
    await page.evaluate(scope => localStorage.setItem(scope, 'global'), scope); await page.reload(); await expect(text).toBeVisible();
    failed = failure(); await inspectorWidth(page, 480); await failed; await page.keyboard.press('Escape');
    // Reopened editing Editor, Global is inherited again: the newer draft is what this window keeps and, once the library
    // can be reached, saves.
    await page.evaluate(scope => localStorage.setItem(scope, 'editor'), scope); await page.reload(); await expect(text).toBeVisible();
    await page.unroute('**/api/appearance/preferences'); await page.reload(); await expect(text).toBeVisible();
    await expect.poll(() => globalWidth(page), {timeout: 8000}).toBe(480);
  } finally {await page.unroute('**/api/appearance/preferences'); await restoreGlobal(page, original);}
});

test('QC #285 a second window editing the same layer neither takes up nor removes this window\'s unsaved draft', async ({page, context}) => {
  const p = await project(page), [mine, theirs] = await numberParameters(page);
  const control = (settings: Locator, key: string) => settings.locator(`[data-parameter="${key}"] input[type="number"]`);
  // This window edits the project layer itself; the library cannot be reached, so the edit waits in its draft.
  await page.route('**/api/appearance/preferences', route => route.request().method() === 'PUT' ? route.abort() : route.continue());
  const settings = await openSettings(page, 'Appearance'); await settings.getByLabel('Edit appearance for', {exact: true}).selectOption('project');
  const shown = await control(settings, mine.key).inputValue(), failed = page.waitForEvent('requestfailed', request => request.url().endsWith('/api/appearance/preferences'));
  await control(settings, mine.key).fill(String(mine.value)); await control(settings, mine.key).blur(); await failed;
  // A second window edits the same layer: it shows the saved value, not this window's draft, and saves a change of its own.
  const other = await context.newPage(); await openText(other, p); const second = await openSettings(other, 'Appearance');
  await second.getByLabel('Edit appearance for', {exact: true}).selectOption('project');
  await expect(control(second, mine.key)).toHaveValue(shown);
  const saved = other.waitForResponse(response => response.url().endsWith('/api/appearance/preferences') && response.request().method() === 'PUT' && response.ok());
  await control(second, theirs.key).fill(String(theirs.value)); await control(second, theirs.key).blur(); await saved; await other.close();
  // Reopened, this window still has its draft, now to compare with what the second window saved.
  await page.unroute('**/api/appearance/preferences'); page.on('dialog', dialog => dialog.accept()); await page.reload();
  const reopened = await openSettings(page, 'Appearance');
  await expect(control(reopened, mine.key)).toHaveValue(String(mine.value));
  await expect(reopened.getByText('Recovered local changes conflict with saved settings. Compare before applying.', {exact: true})).toBeVisible();
});

test('QC #285 an edit made while a request sent again goes unanswered is sent once the library answers', async ({page}) => {
  test.setTimeout(60000);
  await page.goto('/'); await chooseProject(page, /Typography and editing fixture/);
  const status = await (await page.request.get('/api/backups')).json(), values = {...status.preferences, interval_minutes: status.preferences.interval_minutes === 120 ? 180 : 120};
  await page.evaluate(([key, value]) => localStorage.setItem(key, value), [`kanava-settings:backups:${status.library}`, JSON.stringify({base: status.preferences, version: status.version, values,
    attempt: {values, version: status.version, request: {data: {schema_version: 1, ...values}, expected_version: status.version}, operation: crypto.randomUUID()}})]);
  // The library answers neither the request sent again on reopening nor the one right after, then answers again.
  let stalled = 0; await page.route('**/api/backups/preferences', route => {if (++stalled > 2) return route.continue();});
  try {
    const settings = await openSettings(page, 'Backups'), interval = settings.getByLabel('Interval (minutes)', {exact: true});
    await expect(interval).toBeEnabled({timeout: 15000});
    // An edit made while the second goes unanswered waits for it, and is sent once that one gives up.
    await interval.fill('300'); await interval.blur();
    await expect.poll(async () => (await (await page.request.get('/api/backups')).json()).preferences.interval_minutes, {timeout: 25000}).toBe(300);
    await expect(save(page)).toHaveText('Saved');
  } finally {
    await page.unroute('**/api/backups/preferences');
    for (let attempt = 0; attempt < 5; attempt++) {
      const now = await (await page.request.get('/api/backups')).json();
      if ((await page.request.put('/api/backups/preferences', {headers, data: {data: status.preferences, expected_version: now.version}})).ok()) break;
      await page.waitForTimeout(300);
    }
  }
});

test('QC #285 a rename the library kept with a byte order mark is not mistaken for another window\'s rename without it', async ({page, context}) => {
  const p = await project(page, 'source'), pid = p.project.project_id, sid = p.source_edition.source_edition_id, settings = await openProjectSettings(page, 'Sources');
  const name = settings.getByLabel('Original source', {exact: true}), source = async () => (await (await page.request.get(`/api/projects/${pid}`)).json()).source_editions[0];
  // The rename applies, the library keeping its leading U+FEFF, but the answer is lost.
  const lost = await loseAnswer(page, `**/api/source-editions/${sid}`, 'PATCH');
  await name.fill('\uFEFFFirst source name'); await name.blur(); await expect(save(page)).toHaveText('Not saved'); expect(lost()).toBe(200);
  expect((await source()).name).toBe('\uFEFFFirst source name');
  // Another window renames it without the mark; then this window, which cannot reach the library, renames it again.
  expect((await page.request.patch(`/api/source-editions/${sid}`, {headers, data: {operation_id: crypto.randomUUID(), expected_revision: (await source()).entity_version, name: 'First source name'}})).ok()).toBeTruthy();
  await page.route(`**/api/source-editions/${sid}`, route => route.request().method() === 'PATCH' ? route.abort() : route.fallback());
  await name.fill('Newer source name'); await name.blur(); await expect(save(page)).toHaveText('Not saved');
  // Reopened, the rename sent again goes unanswered once: the name shown is the other window's, which stands.
  const fresh = await restart(context); let calls = 0;
  await fresh.route(`**/api/source-editions/${sid}`, route => route.request().method() === 'PATCH' && ++calls === 1 ? route.abort() : route.continue());
  await openText(fresh, p); const reopened = await openProjectSettings(fresh, 'Sources');
  await expect(reopened.getByLabel('Original source', {exact: true})).toHaveValue('First source name');
  await expect(fresh.locator('#notifications')).toContainText('Changed in another window, so unsaved changes here were not recovered: Original source.');
  await expect(save(fresh)).toHaveText('Saved'); expect((await source()).name).toBe('First source name');
});
