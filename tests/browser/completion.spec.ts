import {legacyNotes} from './navigation_helpers';
import {legacyGlossary} from './navigation_helpers';
import {chooseProject} from './navigation_helpers';
import {test, expect, type Page} from '@playwright/test';
async function open(page: Page) {
  const response = await page.request.post('/__test/alignment/project', {headers: {'X-Kanava-Client': 'browser-test'}});
  expect(response.ok()).toBeTruthy(); const project = await response.json();
  await page.goto('/'); await chooseProject(page, new RegExp(project.project.title));
  await expect(page.getByRole('textbox', {name: 'Translation passage 1', exact: true})).toHaveText('Tibetan text.');
  return project;
}

test('editorial notes support lifecycle, replies, bounded history and project anchors', async ({page}) => {
  const p = await open(page);
  await page.getByRole('button', {name: 'Notes', exact: true}).click();await legacyNotes(page);
  await page.getByRole('button', {name: 'New note', exact: true}).click();
  const form = page.getByRole('dialog', {name: 'New annotation', exact: true});
  await form.getByLabel('Note type', {exact: true}).selectOption('editorial');
  await form.getByRole('textbox', {name: 'Note body', exact: true}).fill('Review the exact rendering.');
  await form.getByRole('button', {name: 'Save note', exact: true}).click();
  await expect(page.locator('.annotation')).toContainText('Review the exact rendering.');
  await page.getByRole('button', {name: 'Complete note', exact: true}).click();
  await expect(page.locator('.annotation .eyebrow')).toContainText('completed');
  await page.getByRole('button', {name: 'Reopen note', exact: true}).click();
  await page.getByRole('button', {name: 'Reply', exact: true}).click();
  await page.getByRole('dialog', {name: 'Reply to annotation'}).getByRole('textbox', {name: 'Note body', exact: true}).fill('A retained reply.');
  await page.getByRole('dialog', {name: 'Reply to annotation'}).getByRole('button', {name: 'Save note', exact: true}).click();
  await expect(page.locator('.annotation')).toHaveCount(2);
  const parent = page.locator('.annotation').filter({hasText: 'Review the exact rendering.'});
  await parent.getByRole('button', {name: 'Note history', exact: true}).click();
  await expect(page.getByRole('dialog', {name: 'Annotation revision history'})).toContainText('Note revision 3');
  await page.getByRole('dialog', {name: 'Annotation revision history'}).getByRole('button', {name: 'Close', exact: true}).click();
  const notes = await (await page.request.get(`/api/projects/${p.project.project_id}/editorial/notes`)).json();
  expect(notes.total).toBe(2); expect(notes.entries.find((n: {body: string}) => n.body === 'Review the exact rendering.').state).toBe('open');
  await page.screenshot({path: 'test-results/completion-editorial.png'});
});

test('edition copies and archive restoration preserve independent drafts and human readiness', async ({page}) => {
  const p = await open(page);
  await page.getByRole('button', {name: 'Manage', exact: true}).click();
  await page.getByRole('button', {name: 'Duplicate edition', exact: true}).first().click();
  const duplicate = page.getByRole('dialog', {name: 'Duplicate translation edition'});
  await duplicate.getByLabel('New edition name', {exact: true}).fill('Independent editorial copy');
  await duplicate.getByRole('button', {name: 'Create independent edition', exact: true}).click();
  await expect(page.getByRole('dialog')).toHaveCount(0);
  const detail = await (await page.request.get(`/api/projects/${p.project.project_id}`)).json();
  const copy = detail.editions.find((e: {name: string}) => e.name === 'Independent editorial copy');
  const state = await (await page.request.get(`/api/editions/${copy.translation_edition_id}/segments/1`)).json();
  expect(state.head).toBeNull(); expect(state.ready).toBeFalsy(); expect(state.draft.text).toBe('Tibetan text.');
  await page.getByRole('button', {name: 'Manage', exact: true}).click();
  const section = page.getByRole('dialog', {name: 'Projects and editions'}).locator('section').filter({has: page.getByRole('heading', {name: 'Independent editorial copy', exact: true})});
  await section.getByRole('button', {name: 'Archive edition', exact: true}).click();
  await page.getByRole('dialog', {name: 'Archive edition?', exact: true}).getByRole('button', {name: 'Confirm edition change', exact: true}).click();
  await page.getByRole('button', {name: 'Manage', exact: true}).click();
  await page.getByRole('button', {name: 'Restore edition', exact: true}).click();
  await page.getByRole('dialog', {name: 'Restore edition?', exact: true}).getByRole('button', {name: 'Confirm edition change', exact: true}).click();
  await expect(page.getByRole('dialog')).toHaveCount(0);
  const after = await (await page.request.get(`/api/editions/${copy.translation_edition_id}/segments/1`)).json();
  expect(after.draft.text).toBe('Tibetan text.'); expect(after.head).toBeNull();
});

test('project search opens the exact repeated Unicode occurrence and project-level note', async ({page}) => {
  const p = await open(page);
  const target = page.getByRole('textbox', {name: 'Translation passage 1', exact: true});
  await target.fill('😀 literal [.*] literal [.*]'); await target.press('Tab');
  await expect(page.locator('[data-segment="1"] .save-status')).toHaveAttribute('data-activity','saved');
  // Searching the whole project is ⌘⇧F (Ctrl+Shift+F), with the same scope chips as finding in the text.
  await page.keyboard.press('ControlOrMeta+Shift+f');
  const search = page.getByRole('dialog', {name: 'Search the whole project'});
  await search.getByLabel('Project search query', {exact: true}).fill('[.*]');
  await search.getByRole('radiogroup', {name: 'Project search scope'}).getByRole('radio', {name: 'Translation', exact: true}).click();
  await search.getByRole('button', {name: 'Search entire project', exact: true}).click();
  await search.getByRole('button', {name: 'target match at 23 in passage 1', exact: true}).click();
  await expect.poll(() => page.evaluate(() => getSelection()?.toString())).toBe('[.*]');
  expect(await target.evaluate(node => {const selection = getSelection(); if (!selection?.rangeCount) return -1; const range = document.createRange(); range.selectNodeContents(node); range.setEnd(selection.anchorNode!, selection.anchorOffset); return Array.from(range.toString()).length;})).toBe(23);
  const noteId = crypto.randomUUID();
  await page.request.put(`/api/projects/${p.project.project_id}/annotations/${noteId}`, {headers: {'X-Kanava-Client': 'test'}, data: {operation_id: crypto.randomUUID(), expected_revision: 0, annotation: {type: 'research', body: 'Project-level unique marker'}}});
  await page.keyboard.press('ControlOrMeta+Shift+f');
  await search.getByLabel('Project search query', {exact: true}).fill('unique marker');
  await search.getByRole('button', {name: 'Search entire project', exact: true}).click();
  await search.getByRole('button', {name: 'annotations match at 14', exact: true}).click();
  // A project-level note opens in the Notes dialog.
  await expect(page.getByRole('dialog', {name: 'Notes', exact: true}).locator('mark')).toHaveText('unique marker');
});

test('the inspector width and edition choice recover in a fresh browser', async ({page, browser}) => {
  const p = await open(page);
  await page.getByLabel('Translation edition', {exact: true}).selectOption(p.editions[0].translation_edition_id);
  // The Workspace dialog sets the one inspector width, the inspector-width appearance parameter.
  const width = async (value: string) => {
    await page.getByRole('button', {name: 'Workspace', exact: true}).click(); const modal = page.getByRole('dialog', {name: 'Workspace layout'});
    await modal.getByLabel('Inspector width', {exact: true}).evaluate((node, value) => {const range = node as HTMLInputElement; range.value = value; range.dispatchEvent(new Event('input', {bubbles: true}));}, value);
    const saved = page.waitForResponse(r => r.url().endsWith('/api/appearance/preferences') && r.request().method() === 'PUT');
    await modal.getByRole('button', {name: 'Save workspace layout', exact: true}).click(); expect((await saved).ok()).toBeTruthy();
  };
  await width('560'); const context = await browser.newContext(); const fresh = await context.newPage();
  try {
    await fresh.goto('http://127.0.0.1:8754/'); await chooseProject(fresh, new RegExp(p.project.title));
    await expect(fresh.getByLabel('Translation edition', {exact: true})).toHaveValue(p.editions[0].translation_edition_id);
    await fresh.getByRole('textbox', {name: 'Translation passage 1', exact: true}).click(); await fresh.getByRole('button', {name: 'Research', exact: true}).click();
    await expect(fresh.locator('.inspector')).toHaveCSS('width', '560px');
  } finally {await context.close(); await width('350');}
});

test('guideline presets apply as undoable drafts, keep blank style explicit, and preserve recovery history', async ({page}) => {
  const p = await open(page);
  await page.getByRole('button', {name: 'Guidelines', exact: true}).click();
  const style = page.getByRole('textbox', {name: 'Style and voice', exact: true});
  await style.fill('Saved preset wording.');
  await expect(page.locator('.policy-save-status')).toContainText('Draft saved in library');
  await page.getByRole('button', {name: 'Guideline presets', exact: true}).click();
  await page.getByRole('button', {name: 'Create preset from current draft', exact: true}).click();
  const name = 'Preset ' + crypto.randomUUID();
  const form = page.getByRole('dialog', {name: 'Create guideline preset', exact: true});
  await form.getByRole('textbox', {name: 'Preset name', exact: true}).fill(name);
  await form.getByRole('button', {name: 'Save guideline preset', exact: true}).click();
  await page.getByRole('dialog', {name: 'Guideline presets', exact: true}).getByRole('button', {name: 'Close', exact: true}).click();
  await style.fill('Later draft wording.');
  await expect(page.locator('.policy-save-status')).toContainText('Draft saved in library');
  await page.getByRole('button', {name: 'Guideline presets', exact: true}).click();
  const card = page.getByRole('dialog', {name: 'Guideline presets', exact: true}).locator('section').filter({has: page.getByRole('heading', {name, exact: true})});
  await card.getByRole('button', {name: 'Compare and apply preset', exact: true}).click();
  await page.getByRole('button', {name: 'Apply preset to draft', exact: true}).click();
  await expect(style).toHaveText('Saved preset wording.');
  const before = await (await page.request.get(`/api/projects/${p.project.project_id}`)).json();
  expect(before.policies ?? []).toHaveLength(0);
  await page.getByRole('button', {name: 'Undo policy change', exact: true}).click();
  await expect(style).toHaveText('Later draft wording.');
  await page.getByRole('button', {name: 'Save policy revision', exact: true}).click();
  await expect(page.locator('.policy-save-status')).toHaveText('Saved revision 1');
  await page.getByRole('button', {name: 'Recovery history', exact: true}).click();
  const history = page.getByRole('dialog', {name: 'Policy recovery history', exact: true});
  await history.getByRole('button', {name: /Translation policy · applied/}).click();
  await history.getByRole('button', {name: /^Checkpoint/}).last().click();
  await history.getByRole('button', {name: 'Recover checkpoint as new draft', exact: true}).click();
  await expect(page.locator('.policy-save-status')).toContainText('Draft saved in library');
  expect((await (await page.request.get(`/api/editions/${p.editions[0].translation_edition_id}/segments/1`)).json()).ready).toBeFalsy();
  await page.screenshot({path: 'test-results/completion-guideline-presets.png'});
});

test('policy impact opens the attributed edition and exact source passage without changing readiness', async ({page}) => {
  const p = await open(page);
  await page.getByRole('button', {name: 'Guidelines', exact: true}).click();
  await page.getByRole('textbox', {name: 'Style and voice', exact: true}).fill('Explicit new review requirement.');
  await page.getByRole('button', {name: 'Save policy revision', exact: true}).click();
  await expect(page.locator('.policy-save-status')).toHaveText('Saved revision 1');
  await page.getByRole('button', {name: 'Policy impact', exact: true}).click();
  const impact = page.getByRole('dialog', {name: 'Policy impact and affected passages', exact: true});
  await expect(impact.getByRole('button', {name: 'Open affected passage', exact: true})).toHaveCount(8);
  await impact.getByRole('button', {name: 'Open affected passage', exact: true}).first().click();
  await expect(page.getByRole('textbox', {name: 'Translation passage 1', exact: true})).toBeVisible();
  // The Guidelines view gives way to the passage, whose Review tab carries policy findings.
  await expect(page.locator('.fullscreen-view')).toHaveCount(0); await expect(page.getByRole('tab', {name: /^Review/})).toHaveAttribute('aria-selected', 'true');
  await expect(page.locator('#passage-inspector .inspector-header .pane-title')).toHaveText('Passage 01');
  for (const edition of p.editions) expect((await (await page.request.get(`/api/editions/${edition.translation_edition_id}/segments/1`)).json()).ready).toBeFalsy();
});

test('phonetic editing autosaves exact drafts, retains undo after reload, and accepts only explicitly', async ({page}) => {
  const p = await open(page);
  const target = page.getByRole('textbox', {name: 'Translation passage 1', exact: true});
  await page.getByRole('button', {name: 'Inspect passage 1', exact: true}).click();
  await page.locator('.segment-row[data-segment="1"]').hover();await page.locator('.segment-row[data-segment="1"]').getByRole('button', {name: 'Alignment', exact: true}).click();
  await page.getByRole('button', {name: 'Edit KVP phonetics', exact: true}).click();
  await page.getByRole('button', {name: 'Generate KVP phonetics', exact: true}).click();
  const text = page.getByRole('textbox', {name: 'Phonetic text', exact: true});
  await expect(text).toBeVisible(); const original = await text.innerText();
  await text.fill('Exact é KVP correction.');
  await expect(page.locator('.phonetic-save-status')).toHaveText('Phonetic draft saved');
  await page.reload(); await page.getByRole('button', {name: 'Inspect passage 1', exact: true}).click(); await page.locator('.segment-row[data-segment="1"]').hover();await page.locator('.segment-row[data-segment="1"]').getByRole('button', {name: 'Alignment', exact: true}).click(); await page.getByRole('button', {name: 'Edit KVP phonetics', exact: true}).click();
  await expect(text).toHaveText('Exact é KVP correction.');
  await page.getByRole('button', {name: 'Undo phonetic edit', exact: true}).click();
  await expect(text).toHaveText(original);
  await page.getByRole('button', {name: 'Redo phonetic edit', exact: true}).click();
  await expect(text).toHaveText('Exact é KVP correction.');
  await page.getByRole('textbox', {name: 'Reason for phonetic correction', exact: true}).fill('Reviewed pronunciation in this isolated fixture.');
  await page.getByRole('button', {name: 'Accept phonetic correction', exact: true}).click();
  await expect(page.locator('.inspector-body')).toContainText('KVP revision 2');
  const row = await (await page.request.get(`/api/editions/${p.editions[0].translation_edition_id}/segments/1`)).json();
  expect(row.ready).toBeFalsy(); expect(row.head.revision).toBe(1);
  await page.screenshot({path: 'test-results/completion-phonetic-editor.png'});
});

test('publication preview uses current settings without saving a publication snapshot', async ({page}) => {
  const p = await open(page);
  await page.getByRole('button', {name: 'Publish', exact: true}).click();
  const modal = page.getByRole('dialog', {name: 'Publish', exact: true});
  await modal.getByRole('button', {name: 'Preview without saving', exact: true}).click();
  await expect(modal.locator('.publication-live-status')).toContainText('no publication snapshot saved', {timeout: 25000});
  await expect(modal.frameLocator('iframe').locator('[data-segment]')).toHaveCount(4);
  expect(await (await page.request.get(`/api/projects/${p.project.project_id}/publications`)).json()).toHaveLength(0);
  await page.screenshot({path: 'test-results/completion-unsaved-preview.png'});
});


test('policy revision comparison pages both complete collections without dropping final terms', async ({page}) => {
  const p = await open(page), id = 'history-' + crypto.randomUUID();
  const entries = Array.from({length: 80}, (_, index) => ({entry_id: 'term-' + index,
    headword: 'བོད་ ' + index, preferred: 'Retained term ' + index, definition: 'Exact definition ' + index}));
  const headers = {'X-Kanava-Client': 'history-test', 'X-Operation-Id': crypto.randomUUID()};
  const first = {name: id, scope: 'project', scope_id: p.project.project_id, expected_revision: 0, entries};
  expect((await page.request.put(`/api/policies/${id}`, {headers, data: first})).ok()).toBeTruthy();
  const nextEntries = entries.map(entry => ({...entry})); nextEntries[79].preferred = 'Revised final term';
  expect((await page.request.put(`/api/policies/${id}`, {headers: {...headers, 'X-Operation-Id': crypto.randomUUID()},
    data: {...first, expected_revision: 1, entries: nextEntries}})).ok()).toBeTruthy();
  await page.getByRole('button', {name: 'Glossary', exact: true}).click();await legacyGlossary(page);
  await page.getByLabel('Collection', {exact: true}).selectOption(id);
  await expect(page.locator('.policy-save-status')).toHaveText('Saved revision 2');
  await page.getByRole('button', {name: 'Revision history', exact: true}).click();
  const modal = page.getByRole('dialog', {name: 'Collection revision history', exact: true});
  await modal.getByRole('button', {name: /^Revision 1 ·/}).click();
  await expect(modal.locator('.policy-comparison .history-entry')).toHaveCount(60);
  const sides = modal.locator('.policy-comparison > section');
  for (const side of [sides.nth(0), sides.nth(1)]) {
    await side.getByRole('button', {name: 'Next draft terms', exact: true}).click();
    await side.getByRole('button', {name: 'Next draft terms', exact: true}).click();
    await expect(side.locator('.history-entry')).toHaveCount(20);
  }
  await expect(sides.nth(0)).toContainText('Revised final term');
  await expect(sides.nth(1)).toContainText('Retained term 79');
});
