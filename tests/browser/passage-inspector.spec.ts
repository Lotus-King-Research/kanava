import {chooseProject, menuCommand} from './navigation_helpers';
import {test, expect, type Page} from '@playwright/test';

// Stage 3 of the interface roadmap (#7): the passage inspector. One side surface, which only
// ever shows the selected passage; everything that is not about a passage has its own home.
const headers = {'X-Kanava-Client': 'passage-inspector'};
const row = (page: Page, id: number) => page.locator(`.pair-row[data-segment="${id}"]`);
const inspector = (page: Page) => page.locator('#passage-inspector');
const title = (page: Page) => inspector(page).locator('.inspector-header .pane-title');
const tab = (page: Page, name: string) => page.getByRole('tab', {name: new RegExp('^' + name)});
const settle = (page: Page) => page.waitForFunction(() => document.getAnimations().every(a => a.playState !== 'running'));

async function open(page: Page, width = 1920, height = 900) {
  await page.setViewportSize({width, height});
  const p = await (await page.request.post('/__test/rhythm/project', {headers})).json();
  await page.goto('/'); await chooseProject(page, new RegExp(p.project.title));
  await expect(page.getByRole('textbox', {name: 'Translation passage 1', exact: true})).toBeVisible();
  return p;
}
async function jump(page: Page, id: number) {
  await page.getByRole('button', {name: 'Navigate passages', exact: true}).click(); await page.getByLabel('Go to passage', {exact: true}).fill(String(id));
  await page.getByRole('button', {name: 'Go', exact: true}).click(); await expect(row(page, id)).toBeVisible();
}
async function tool(page: Page, id: number, name: string) { await row(page, id).hover(); await row(page, id).getByRole('button', {name, exact: true}).click(); }
/** Lines per passage, Tibetan and translation, for every mounted row. */
const lines = (page: Page) => page.evaluate(() => Object.fromEntries([...document.querySelectorAll<HTMLElement>('.pair-row')].map(node => {
  const count = (part: Element | null) => { if (!part) return 0; const range = document.createRange(); range.selectNodeContents(part); return new Set([...range.getClientRects()].filter(r => r.width > 0).map(r => Math.round(r.top))).size; };
  return [node.dataset.segment!, `${count(node.querySelector('.source-text'))}/${count(node.querySelector('.target-text'))}`];
})));
function same(before: Record<string, string>, after: Record<string, string>, label: string) {
  const ids = Object.keys(before).filter(id => id in after); expect(ids.length, label).toBeGreaterThan(8);
  expect(ids.filter(id => before[id] !== after[id]).map(id => `${id}: ${before[id]} → ${after[id]}`), label).toEqual([]);
}
/** The one inspector width is a shared appearance value: put the default back. */
async function resetWidth(page: Page) {
  const context = await (await page.request.get('/api/appearance/context')).json(), global = context.layers.global;
  if (!('inspector-width' in global.data.values)) return;
  const values = {...global.data.values}; delete values['inspector-width'];
  expect((await page.request.put('/api/appearance/preferences', {headers, data: {project_id: null, layer: 'global', expected_version: global.version, data: {...global.data, values}}})).ok()).toBeTruthy();
}

test('the inspector shows only the selected passage: header, tabs with counts, and Ready in its footer', async ({page}) => {
  await open(page); await jump(page, 9);
  await row(page, 9).locator('.passage-mark[data-mark=finding]').click();
  await expect(title(page)).toHaveText('Passage 09'); await expect(inspector(page).locator('.inspector-context')).toHaveText('Primordial wisdom is present.');
  await expect(tab(page, 'Review')).toHaveAttribute('aria-selected', 'true'); await expect(tab(page, 'Review')).toHaveText('Review1');
  await expect(tab(page, 'Words')).toHaveText('Words'); await expect(tab(page, 'History')).toHaveText('History1');
  await expect(inspector(page).locator('.inspector-footer')).toContainText('Mark Ready · acknowledge 1 finding');
  // The footer shows Ready's chord as the platform writes it, from the command registry.
  await expect(inspector(page).locator('.inspector-footer .shortcut')).toHaveText(/^(⌘⌥↵|Ctrl\+Alt\+↵)$/);
  // The arrows move the inspector, and the active passage, to the next passage.
  await inspector(page).getByRole('button', {name: 'Next passage', exact: true}).click();
  await expect(title(page)).toHaveText('Passage 10'); await expect(row(page, 10)).toHaveClass(/active/); await expect(tab(page, 'Review')).toHaveText('Review');
  await expect(inspector(page).locator('.inspector-footer')).toContainText(/^Mark Ready/);
  await inspector(page).getByRole('button', {name: 'Previous passage', exact: true}).click(); await expect(title(page)).toHaveText('Passage 09');
  // Tabs are one tab stop; the arrow keys move between them.
  await tab(page, 'Review').focus(); await page.keyboard.press('ArrowRight');
  await expect(tab(page, 'Words')).toBeFocused(); await expect(tab(page, 'Words')).toHaveAttribute('aria-selected', 'true');
  await expect(inspector(page).locator('[role=tabpanel]')).toHaveAttribute('aria-labelledby', 'inspector-tab-words');
  // Never a second side surface: every passage tool opens a tab of the same inspector.
  await tool(page, 9, 'Versions'); await expect(tab(page, 'History')).toHaveAttribute('aria-selected', 'true');
  await tool(page, 9, 'Annotations'); await expect(tab(page, 'Notes')).toHaveAttribute('aria-selected', 'true');
  await expect(page.locator('.inspector-shell')).toHaveCount(1); await expect(page.locator('.versions-shell, .versions-panel')).toHaveCount(0);
  await expect(row(page, 9).getByRole('button', {name: 'Versions', exact: true})).toHaveAttribute('aria-pressed', 'false');
});

test('Ready in the footer acknowledges the findings its label names', async ({page}) => {
  await open(page); await jump(page, 9); await row(page, 9).locator('.passage-mark[data-mark=finding]').click();
  await inspector(page).getByRole('button', {name: 'Mark Ready · acknowledge 1 finding', exact: true}).click();
  await expect(page.getByRole('dialog', {name: 'Review remaining findings'})).toHaveCount(0);
  await expect(row(page, 9)).toHaveAttribute('data-ready', 'true'); await expect(inspector(page).locator('.inspector-footer')).toContainText('Reopen review');
  await inspector(page).getByRole('button', {name: 'Reopen review', exact: true}).click(); await expect(row(page, 9)).toHaveAttribute('data-ready', 'false');
  // An untranslated passage has nothing to mark.
  await jump(page, 22); await row(page, 22).locator('.segment-number').click(); await tab(page, 'Review').click();
  await expect(inspector(page).locator('.inspector-ready')).toBeDisabled();
});

test('the header follows the translation as it is typed, and the counts and Ready stay', async ({page}) => {
  await open(page); await tool(page, 4, 'Versions'); await expect(tab(page, 'History')).toHaveText('History1');
  const target = row(page, 4).getByRole('textbox'); await target.click();
  await target.evaluate(node => { const range = document.createRange(); range.selectNodeContents(node); range.collapse(false); getSelection()!.removeAllRanges(); getSelection()!.addRange(range); });
  await page.keyboard.type(' Indeed.');
  await expect(inspector(page).locator('.inspector-context')).toHaveText('The nature of mind, the natural Great Perfection, Indeed.');
  await expect(tab(page, 'History')).toHaveText('History1'); await expect(inspector(page).locator('.inspector-ready')).toBeEnabled();
});

// Every entry point that used to open a panel opens its new home, one test each.
const homes: [string, (page: Page) => Promise<void>, (page: Page) => Promise<void>][] = [
  ['the Glossary link opens the full-screen glossary', page => page.locator('.app-bar').getByRole('button', {name: 'Glossary', exact: true}).click(),
    async page => {await expect(page.locator('.fullscreen-view[data-view=glossary]')).toBeVisible(); await expect(page.locator('.glossary-pane')).toBeVisible(); await expect(inspector(page)).toBeHidden();}],
  ['the Guidelines link opens the full-screen guidelines', page => page.locator('.app-bar').getByRole('button', {name: 'Guidelines', exact: true}).click(),
    async page => {await expect(page.locator('.fullscreen-view[data-view=guidelines]')).toBeVisible(); await expect(page.getByRole('textbox', {name: 'Style and voice', exact: true})).toBeVisible();}],
  ['the Appearance link opens the appearance dialog', page => page.locator('.app-bar').getByRole('button', {name: 'Appearance', exact: true}).click(),
    async page => {await expect(page.getByRole('dialog', {name: 'Appearance'})).toBeVisible(); await expect(inspector(page)).toBeHidden();}],
  ['the Appearance menu item opens the appearance dialog', page => menuCommand(page, 'Appearance'),
    async page => {await expect(page.getByRole('dialog', {name: 'Appearance'})).toBeVisible();}],
  ['Ctrl/⌘ + Alt + , opens the appearance dialog', page => page.keyboard.press('ControlOrMeta+Alt+,'),
    async page => {await expect(page.getByRole('dialog', {name: 'Appearance'})).toBeVisible();}],
  ['the Processing link opens the processing dialog', page => page.locator('.app-bar').getByRole('button', {name: 'Processing', exact: true}).click(),
    async page => {await expect(page.getByRole('dialog', {name: 'Processing'}).locator('.processing-workbench')).toBeVisible();}],
  ['the Backups menu item opens the backups dialog', page => menuCommand(page, 'Backups'),
    async page => {await expect(page.getByRole('dialog', {name: 'Library backups'}).getByRole('button', {name: 'Back up now', exact: true})).toBeVisible();}],
  ['the Dictionaries menu item opens the catalogue dialog', page => menuCommand(page, 'Dictionaries'),
    async page => {const catalogue = page.getByRole('dialog', {name: 'Padma dictionaries'}); await expect(catalogue.locator('.dictionary-source').first()).toBeVisible(); await expect(catalogue.getByLabel('Dictionary query')).toHaveCount(0);}],
  ['the Notes button opens the project’s notes in a dialog', page => page.getByRole('button', {name: 'Notes', exact: true}).click(),
    async page => {await expect(page.getByRole('dialog', {name: 'Notes'}).locator('.thread-context')).toHaveText('Project notes'); await expect(inspector(page)).toBeHidden();}],
  ['the Workspace link sets the inspector width in a dialog', page => page.getByRole('button', {name: 'Workspace', exact: true}).click(),
    async page => {await expect(page.getByRole('dialog', {name: 'Workspace layout'}).getByLabel('Inspector width', {exact: true})).toHaveValue('350');}],
  ['the Research button opens Words with its AI commands', async page => {await row(page, 4).locator('.segment-number').click(); await page.getByRole('button', {name: 'Research', exact: true}).click();},
    async page => {await expect(tab(page, 'Words')).toHaveAttribute('aria-selected', 'true'); await expect(page.locator('.words-research')).toHaveAttribute('open', ''); await expect(title(page)).toHaveText('Passage 04');}],
  ['Ctrl/⌘ + Alt + R opens Words for the selection', async page => {await row(page, 4).locator('.segment-number').click(); await page.keyboard.press('ControlOrMeta+Alt+r');},
    async page => {await expect(tab(page, 'Words')).toHaveAttribute('aria-selected', 'true'); await expect(page.getByRole('button', {name: 'Lookup word', exact: true})).toBeVisible();}],
  ['the Alignment tool opens Words at the alignment', page => tool(page, 4, 'Alignment'),
    async page => {await expect(tab(page, 'Words')).toHaveAttribute('aria-selected', 'true'); await expect(page.locator('.words-alignment')).toHaveAttribute('open', ''); await expect(page.locator('.relationship')).toHaveCount(1);}],
  ['Ctrl/⌘ + Alt + M opens Words at the alignment', async page => {await row(page, 4).getByRole('textbox').click(); await page.keyboard.press('ControlOrMeta+Alt+m');},
    async page => {await expect(page.locator('.words-alignment')).toHaveAttribute('open', ''); await expect(page.locator('.token-bank')).toHaveCount(2);}],
  ['the Annotations tool opens Notes', page => tool(page, 4, 'Annotations'),
    async page => {await expect(tab(page, 'Notes')).toHaveAttribute('aria-selected', 'true'); await expect(inspector(page).locator('.thread-context')).toHaveText('Passage 04');}],
  ['the Versions tool opens History', page => tool(page, 4, 'Versions'),
    async page => {await expect(tab(page, 'History')).toHaveAttribute('aria-selected', 'true'); await expect(page.getByRole('region', {name: 'Translation versions'}).locator('.version-entry')).toHaveCount(1); await expect(page.locator('.translation-history')).toContainText('Revision 1');}],
  ['the findings mark opens Review', async page => {await jump(page, 9); await row(page, 9).locator('.passage-mark[data-mark=finding]').click();},
    async page => {await expect(tab(page, 'Review')).toHaveAttribute('aria-selected', 'true'); await expect(page.locator('.translation-uncertainty')).toContainText('gnosis');}],
  ['Edit KVP phonetics opens its editor in Words', async page => {await tool(page, 4, 'Alignment'); await page.getByRole('button', {name: 'Edit KVP phonetics', exact: true}).click();},
    async page => {await expect(page.locator('.words-phonetics .phonetic-workbench')).toContainText(/KVP/); await expect(tab(page, 'Words')).toHaveAttribute('aria-selected', 'true');}],
];
for (const [name, act, check] of homes) test(name, async ({page}) => {
  const errors: string[] = []; page.on('pageerror', error => errors.push(error.message));
  await open(page); await act(page); await check(page); expect(errors).toEqual([]);
});

for (const width of [1280, 1440, 1920]) test(`opening, closing and switching the inspector change no line break at ${width} px`, async ({page}) => {
  await open(page, width); await jump(page, 6); await settle(page);
  const closed = await lines(page), block = await page.locator('.reading-canvas').evaluate(node => node.getBoundingClientRect().width);
  await tool(page, 6, 'Alignment'); await settle(page); same(closed, await lines(page), 'Words');
  for (const name of ['Review', 'Notes', 'History']) { await tab(page, name).click(); await settle(page); same(closed, await lines(page), name); }
  expect(await page.locator('.reading-canvas').evaluate(node => node.getBoundingClientRect().width)).toBe(block);
  await page.keyboard.press('Escape'); await settle(page); same(closed, await lines(page), 'closed again');
  const mode = await page.locator('.workbench-body').getAttribute('data-pane'); expect(mode).toBe(width === 1920 ? 'beside' : 'over');
  if (width === 1920) return;
  // Pinned, the text block takes its narrower width once; after that the inspector's coming and going changes nothing.
  await tool(page, 6, 'Alignment'); await inspector(page).getByRole('button', {name: 'Keep the pane beside the text', exact: true}).click();
  await expect(page.locator('.workbench-body')).toHaveAttribute('data-pane', 'pinned'); await settle(page);
  const pinned = await lines(page); await page.keyboard.press('Escape'); await settle(page); same(pinned, await lines(page), 'pinned, closed');
  await tool(page, 6, 'Versions'); await settle(page); same(pinned, await lines(page), 'pinned, reopened');
  const text = (await page.locator('.reading-canvas').boundingBox())!, pane = (await inspector(page).boundingBox())!;
  expect(text.x + text.width).toBeLessThanOrEqual(pane.x + 1);
});

test('where there is no room the inspector floats below the toolbar, which stays in reach', async ({page}) => {
  await open(page, 1440); await tool(page, 4, 'Alignment'); await settle(page);
  await expect(page.locator('.workbench-body')).toHaveAttribute('data-pane', 'over');
  const shell = (await page.locator('.inspector-shell').boundingBox())!, toolbar = (await page.locator('.workspace-header').boundingBox())!;
  expect(shell.y).toBeGreaterThanOrEqual(toolbar.y + toolbar.height - 1);
  await expect(page.locator('.inspector-shell')).toHaveCSS('box-shadow', /rgba?\(/);
  await page.getByRole('button', {name: 'Next unresolved', exact: true}).click();
  await page.getByRole('button', {name: 'Research', exact: true}).click(); await expect(inspector(page)).toBeHidden();
});

test('the inspector’s motion animates only transform and opacity', async ({page}) => {
  for (const width of [1920, 1440]) {
    await open(page, width);
    const watch = () => page.evaluate(() => new Promise<string[]>(resolve => { const seen = new Set<string>(), start = performance.now();
      const tick = () => { for (const animation of document.getAnimations()) { const target = (animation.effect as KeyframeEffect | null)?.target;
        if (target instanceof Element && target.matches('.inspector-shell, .inspector, .inspector-body, .reading-canvas')) for (const frame of (animation.effect as KeyframeEffect).getKeyframes()) for (const key of Object.keys(frame)) if (!['offset', 'easing', 'composite', 'computedOffset'].includes(key)) seen.add(key); }
        if (performance.now() - start < 600) requestAnimationFrame(tick); else resolve([...seen].sort()); }; requestAnimationFrame(tick); }));
    let seen = watch(); await tool(page, 4, 'Alignment'); expect(await seen).toEqual(['opacity', 'transform']);
    seen = watch(); await tab(page, 'History').click(); expect((await seen).filter(key => !['opacity', 'transform'].includes(key))).toEqual([]);
    seen = watch(); await page.keyboard.press('Escape'); expect(await seen).toEqual(['opacity', 'transform']);
  }
});

test('the Review tab shows findings on open, without scrolling', async ({page}) => {
  await open(page, 1440, 900); await jump(page, 9); await row(page, 9).locator('.passage-mark[data-mark=finding]').click();
  const finding = inspector(page).locator('.translation-uncertainty .finding'); await expect(finding).toContainText('gnosis');
  const body = (await inspector(page).locator('.inspector-body').boundingBox())!, box = (await finding.boundingBox())!;
  expect(box.y).toBeGreaterThanOrEqual(body.y); expect(box.y + box.height).toBeLessThanOrEqual(body.y + body.height);
  expect(await inspector(page).locator('.inspector-body').evaluate(node => node.scrollTop)).toBe(0);
});

test('one inspector width, resized by dragging or from the keyboard, and remembered', async ({page}) => {
  try {
    await open(page); await tool(page, 4, 'Versions'); await settle(page);
    const edge = page.getByRole('separator', {name: 'Inspector width', exact: true}), width = () => inspector(page).evaluate(node => Math.round(node.getBoundingClientRect().width));
    expect(await width()).toBe(350); await expect(edge).toHaveAttribute('aria-valuenow', '350');
    const box = (await edge.boundingBox())!, x = box.x + box.width / 2, y = box.y + box.height / 2;
    const saved = page.waitForResponse(r => r.url().endsWith('/api/appearance/preferences') && r.request().method() === 'PUT');
    await page.mouse.move(x, y); await page.mouse.down(); await page.mouse.move(x - 50, y, {steps: 4}); await page.mouse.move(x - 100, y, {steps: 4}); await page.mouse.up();
    expect(await width()).toBe(450); expect((await saved).ok()).toBeTruthy();
    await edge.focus(); await page.keyboard.press('ArrowRight'); await expect.poll(width).toBe(434);
    await page.keyboard.press('Shift+ArrowLeft'); await expect.poll(width).toBe(498); await expect(edge).toHaveAttribute('aria-valuenow', '498');
    await page.keyboard.press('Home'); await expect.poll(width).toBe(280); await page.keyboard.press('End'); await expect.poll(width).toBe(640);
    await page.keyboard.press('ArrowRight'); await expect.poll(width).toBe(624);
    // Saved as the inspector-width appearance value, it is the same width in every tab, passage and window.
    await expect.poll(async () => (await (await page.request.get('/api/appearance/context')).json()).layers.global.data.values['inspector-width']).toBe(624);
    await tab(page, 'Words').click(); expect(await width()).toBe(624);
    await page.reload(); await tool(page, 2, 'Annotations'); await settle(page); expect(await width()).toBe(624);
  } finally { await resetWidth(page); }
});

test('selecting text answers in Words at once: counterpart, glossary term and dictionary entry', async ({page}) => {
  const p = await open(page);
  // A project glossary term and a dictionary entry for ཡེ་ཤེས་ (passage 9).
  expect((await page.request.put(`/api/policies/inspector-words-${crypto.randomUUID()}`, {headers: {...headers, 'X-Operation-Id': crypto.randomUUID()}, data: {name: 'Inspector words', scope: 'project', scope_id: p.project.project_id, expected_revision: 0,
    entries: [{entry_id: crypto.randomUUID(), headword: 'ཡེ་ཤེས་', preferred: 'primordial wisdom', allowed: ['gnosis'], definition: 'Nondual awareness.'}], guidelines: {}, active: true}})).ok()).toBeTruthy();
  const overview = await (await page.request.get('/api/dictionaries')).json();
  const tsv = ['Tibetan\tDescription', 'ཡེ་ཤེས་\tPrimordial wisdom; gnosis.', 'ཆོས་\tFirst meaning of Dharma.', 'བོད་\tTibetan, the source language.'].join('\n');
  expect((await page.request.post(`/api/dictionaries/lotus_king/import?catalog_id=${overview.catalog.catalog_id}`, {headers: {...headers, 'Content-Type': 'application/octet-stream', 'X-Operation-Id': crypto.randomUUID(), 'X-Kanava-Filename': 'inspector.csv'}, data: Buffer.from(tsv)})).ok()).toBeTruthy();
  expect((await page.request.post('/__test/resources/run', {headers})).ok()).toBeTruthy();
  const preferences = (await (await page.request.get('/api/dictionaries')).json()).preferences;
  expect((await page.request.put('/api/settings/global/dictionary_preferences', {headers, data: {expected_version: preferences.version, data: {schema_version: 1, selected_sources: ['lotus_king'], mode: 'exact'}}})).ok()).toBeTruthy();
  await page.reload(); await jump(page, 9); await tool(page, 9, 'Alignment'); await tab(page, 'Words').click();
  await expect(page.locator('.words-selection')).toContainText('Select words in this passage');
  await expect(page.locator('.words-terms .words-term')).toContainText('primordial wisdom');
  // No click after the selection: the answers follow it.
  await row(page, 9).locator('.source-text').evaluate(node => { const range = document.createRange(); range.setStart(node.firstChild!, 0); range.setEnd(node.firstChild!, 7); getSelection()!.removeAllRanges(); getSelection()!.addRange(range); document.dispatchEvent(new Event('selectionchange')); });
  await expect(page.locator('.words-selection .selection-preview')).toHaveText('ཡེ་ཤེས་');
  await expect(page.locator('.words-counterpart-text')).toHaveText('Primordial wisdom is present.');
  await expect(page.locator('.words-glossary .words-term')).toContainText('primordial wisdom');
  await expect(page.getByLabel('Dictionary query', {exact: true})).toHaveValue('ཡེ་ཤེས་');
  await expect(page.locator('.words-dictionary .dictionary-entry')).toContainText('Primordial wisdom; gnosis.');
  await expect(page.locator('.words-terms .words-term[data-match=true]')).toHaveCount(1);
  // The translation side looks up the Tibetan it is aligned with.
  await row(page, 9).getByRole('textbox').evaluate(node => { const range = document.createRange(); range.setStart(node.firstChild!, 0); range.setEnd(node.firstChild!, 10); getSelection()!.removeAllRanges(); getSelection()!.addRange(range); document.dispatchEvent(new Event('selectionchange')); });
  await expect(page.locator('.words-selection .selection-preview')).toHaveText('Primordial');
  await expect(page.locator('.words-counterpart-text')).toContainText('ཡེ་ཤེས་');
  // Add to glossary opens the Glossary with both words in its quick entry; Esc comes back.
  await row(page, 9).locator('.source-text').evaluate(node => { const range = document.createRange(); range.setStart(node.firstChild!, 0); range.setEnd(node.firstChild!, 7); getSelection()!.removeAllRanges(); getSelection()!.addRange(range); document.dispatchEvent(new Event('selectionchange')); });
  await expect(page.locator('.words-selection .selection-preview')).toHaveText('ཡེ་ཤེས་');
  await page.getByRole('button', {name: 'Add to glossary', exact: true}).click();
  await expect(page.locator('.fullscreen-view[data-view=glossary]')).toBeVisible();
  await expect(page.locator('.glossary-quick-fields').getByLabel('Tibetan', {exact: true})).toHaveValue('ཡེ་ཤེས་');
  await expect(page.locator('.glossary-quick-fields').getByLabel('English', {exact: true})).toHaveValue('Primordial wisdom is present.');
});

test('one dictionary lookup, in Words, and one catalogue, in a dialog', async ({page}) => {
  await open(page); await tool(page, 4, 'Alignment');
  await expect(page.getByRole('searchbox', {name: 'Dictionary query', exact: true})).toHaveCount(1); await expect(page.getByLabel('Lookup mode', {exact: true})).toHaveCount(1);
  await page.locator('.words-research > summary').click();
  await expect(page.getByLabel('Research mode').locator('option')).toHaveText(['AI research', 'Translation memory', 'Source corpus']);
  await page.locator('.words-dictionary').getByRole('button', {name: 'Manage', exact: true}).click();
  const catalogue = page.getByRole('dialog', {name: 'Padma dictionaries'}); await expect(catalogue.locator('.dictionary-source').first()).toBeVisible();
  await expect(catalogue.getByRole('searchbox', {name: 'Dictionary query'})).toHaveCount(0); await expect(catalogue.getByRole('button', {name: /Look up/})).toHaveCount(0);
  await page.keyboard.press('Escape');
  await page.locator('.app-bar').getByRole('button', {name: 'Glossary', exact: true}).click(); await expect(page.locator('.glossary-pane')).toBeVisible();
  await expect(page.getByRole('searchbox', {name: 'Dictionary query'})).toHaveCount(0);
});

test('Glossary and Guidelines take the text area, and Esc returns to the same passage, selection and place', async ({page}) => {
  await open(page, 1440); await jump(page, 20); await settle(page);
  const target = row(page, 20).getByRole('textbox'); await target.click();
  await target.evaluate(node => { const range = document.createRange(); range.setStart(node.firstChild!, 5); range.setEnd(node.firstChild!, 14); getSelection()!.removeAllRanges(); getSelection()!.addRange(range); document.dispatchEvent(new Event('selectionchange')); });
  await page.getByRole('button', {name: 'Research', exact: true}).click(); await expect(title(page)).toHaveText('Passage 20'); await settle(page);
  const place = () => page.evaluate(() => ({scroll: Math.round(document.querySelector('.text-scroll')!.scrollTop), top: Math.round(document.querySelector('.pair-row[data-segment="20"]')!.getBoundingClientRect().top), selection: getSelection()!.toString()}));
  const before = await place(); expect(before.selection).toBe('the sky, ');
  for (const [name, view] of [['Glossary', 'glossary'], ['Guidelines', 'guidelines']]) {
    await page.locator('.app-bar').getByRole('button', {name, exact: true}).click(); await expect(page.locator(`.fullscreen-view[data-view=${view}]`)).toBeVisible();
    await expect(page.locator('.app-bar').getByRole('button', {name, exact: true})).toHaveAttribute('aria-current', 'true');
    // The text area and its toolbar are covered, and nothing in them can be reached.
    await expect(page.locator('.text-scroll')).toHaveAttribute('aria-hidden', 'true'); await expect(page.locator('.workspace-header')).toHaveJSProperty('inert', true); await expect(inspector(page)).toBeHidden();
    const view_ = (await page.locator('.fullscreen-view').boundingBox())!, workspace = (await page.locator('.workspace').boundingBox())!; expect(view_).toEqual(workspace);
    await page.keyboard.press('Escape'); await expect(page.locator('.fullscreen-view')).toHaveCount(0); await settle(page);
    expect(await place()).toEqual(before); await expect(target).toBeFocused(); await expect(title(page)).toHaveText('Passage 20'); await expect(tab(page, 'Words')).toHaveAttribute('aria-selected', 'true');
  }
});

test('Esc in a glossary table cell leaves the cell, then closes the table, then the Glossary', async ({page}) => {
  const p = await open(page), id = 'inspector-table-' + crypto.randomUUID();
  await page.request.put(`/api/policies/${id}`, {headers: {...headers, 'X-Operation-Id': crypto.randomUUID()}, data: {name: 'Table words', scope: 'project', scope_id: p.project.project_id, expected_revision: 0, entries: [], guidelines: {}, active: true}});
  await page.locator('.app-bar').getByRole('button', {name: 'Glossary', exact: true}).click(); await page.getByRole('button', {name: 'Edit collection', exact: true}).click();
  const table = page.getByRole('region', {name: 'Glossary collection table'}); await expect(table).toBeVisible();
  await page.getByRole('button', {name: 'Add rows', exact: true}).click(); const cell = table.locator('textarea').first(); await cell.focus();
  await page.keyboard.press('Escape'); await expect(cell).not.toBeFocused(); await expect(table).toBeVisible();
  await page.keyboard.press('Escape'); await expect(table).toHaveCount(0); await expect(page.locator('.fullscreen-view[data-view=glossary]')).toBeVisible();
  await page.keyboard.press('Escape'); await expect(page.locator('.fullscreen-view')).toHaveCount(0);
});

test('the inspector and the full-screen views are built from the pane kit', async ({page}) => {
  await open(page); await tool(page, 4, 'Versions'); await settle(page);
  for (const part of ['.pane-header .pane-title', '.pane-header .pane-context', '.pane-header .pane-actions', '.pane-body', '.pane-footer']) await expect(inspector(page).locator(part)).toBeVisible();
  await expect(inspector(page).locator('.pane-header')).toHaveCSS('height', '48px');
  for (const name of ['Review', 'Words', 'Notes', 'History']) {
    await tab(page, name).click(); await expect(inspector(page).locator('.inspector-body > *').first()).toBeVisible();
    await expect(inspector(page).locator('.inspector-body .pane-section-label, .inspector-body .thread-context').first()).toBeVisible();
    if (name !== 'Notes') await expect(inspector(page).locator('.inspector-body .pane-section-label').first()).toHaveCSS('text-transform', 'uppercase');
  }
  for (const [name, view] of [['Glossary', 'glossary'], ['Guidelines', 'guidelines']]) {
    await page.locator('.app-bar').getByRole('button', {name, exact: true}).click(); const full = page.locator(`.fullscreen-view[data-view=${view}]`);
    await expect(full.locator('.pane-header .pane-title')).toBeVisible(); await expect(full.locator('.pane-header')).toHaveCSS('height', '48px'); await expect(full.locator('.pane-body')).toBeVisible();
    await page.keyboard.press('Escape'); await expect(full).toHaveCount(0);
  }
});

test('an appearance recovery copy that holds the retired pane widths is recovered without them', async ({page}) => {
  const p = await open(page), id = p.project.project_id;
  const context = await (await page.request.get(`/api/appearance/context?project_id=${id}&view=editor`)).json();
  await page.evaluate(([library, project, version]) => {
    localStorage.setItem(`kanava-appearance-scope:${library}:${project}`, 'project');
    localStorage.setItem(`kanava-appearance:${library}:${project}`, JSON.stringify({version, data: {schema_version: 1, values: {'bo-size': 26, 'research-width': 520, 'sidebar-width': 240}}, touched: ['bo-size', 'research-width', 'sidebar-width']}));
  }, [context.library_id, id, context.layers.project.version]);
  // Passage 2 is body text (passage 1 is a heading, scaled from the same size).
  await page.reload(); await expect(row(page, 2).locator('.source-text')).toHaveCSS('font-size', '26px');
  await expect.poll(async () => (await (await page.request.get(`/api/appearance/context?project_id=${id}&view=editor`)).json()).layers.project.data).toEqual({schema_version: 1, values: {'bo-size': 26}, retired_values: {'research-width': 520, 'sidebar-width': 240}});
  await expect.poll(() => page.evaluate(key => localStorage.getItem(key), `kanava-appearance:${context.library_id}:${id}`)).toBeNull();
});
