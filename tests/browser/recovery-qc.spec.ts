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
  let calls = 0;
  // The first answer is lost; after that the library cannot be reached.
  await page.route(`**/api/projects/${pid}/management`, async route => {if (++calls === 1) await route.fetch(); await route.abort();});
  await title.fill('Renamed with a lost answer'); await title.blur(); await expect(save(page)).toHaveText('Not saved');
  await title.fill(p.project.title); await title.blur(); await expect.poll(() => calls).toBe(2);
  const fresh = await restart(context); await openText(fresh, p); const reopened = await openProjectSettings(fresh);
  await expect.poll(async () => (await (await fresh.request.get(`/api/projects/${pid}`)).json()).project.title).toBe(p.project.title);
  await expect(reopened.getByLabel('Title', {exact: true})).toHaveValue(p.project.title); await expect(save(fresh)).toHaveText('Saved');
});

test('QC #221 a required field cleared while a save is retried is not sent', async ({page}) => {
  const p = await project(page), pid = p.project.project_id, settings = await openProjectSettings(page), title = settings.getByLabel('Title', {exact: true});
  const titles: string[] = []; let release!: () => void; const held = new Promise<void>(resolve => {release = resolve;});
  await page.route(`**/api/projects/${pid}/management`, async route => {
    titles.push(route.request().postDataJSON().title);
    if (titles.length === 1) {await route.fetch(); await route.abort(); return;}
    if (titles.length === 2) await held;
    await route.continue();
  });
  await title.fill('Renamed with a lost answer'); await title.blur(); await expect(save(page)).toHaveText('Not saved');
  const author = settings.getByLabel('Author', {exact: true}); await author.fill('Sent again'); await author.blur();
  await expect.poll(() => titles.length).toBe(2);
  await title.fill(''); release();
  await expect(save(page)).toHaveText('Not saved'); await page.waitForTimeout(500);
  expect(titles).not.toContain('');
});

test('QC #221 a name the library trimmed does not hide a newer unsaved name', async ({page, context}) => {
  const p = await project(page, 'source'), sid = p.source_edition.source_edition_id, settings = await openProjectSettings(page, 'Sources');
  const name = settings.getByLabel('Original source', {exact: true});
  await name.fill('  Spaced source name  '); await name.blur(); await expect(save(page)).toHaveText('Saved');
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
