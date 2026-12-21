import {menuCommand, openGuidelines, openSettings, openProjectSettings} from './navigation_helpers';
import {collectionSettings} from './navigation_helpers';
import {openPublish} from './view_helpers';
import {chooseProject} from './navigation_helpers';
import {test, expect, type Page} from '@playwright/test';
async function open(page: Page) {
  const response = await page.request.post('/__test/alignment/project', {
    headers: {'X-Kanava-Client': 'browser-test'}
  });
  expect(response.ok()).toBeTruthy();
  const project = await response.json();
  await page.goto('/');
  await chooseProject(page, new RegExp(project.project.title));
  await expect(page.getByRole('textbox', {name: 'Translation passage 1', exact: true})).toHaveText(
    'Tibetan text.'
  );
  return project;
}

test('editorial notes support lifecycle, replies, bounded history and project anchors', async ({page}) => {
  const p = await open(page);
  // Every note is one list in Notes, written in one composer: an editorial comment posts at once, and the other kinds
  // go on to their details.
  await menuCommand(page, 'Notes');
  const notes = page.getByRole('region', {name: 'Notes', exact: true}),
    composer = notes.locator('.thread-pane > .thread-composer');
  await composer.getByRole('textbox', {name: 'New note', exact: true}).fill('Review the exact rendering.');
  await composer.getByRole('button', {name: 'Add note', exact: true}).click();
  const card = notes.locator('.conv-thread').filter({hasText: 'Review the exact rendering.'});
  await expect(card).toBeVisible();
  await card.getByRole('button', {name: 'Resolve', exact: true}).click();
  await expect(card).toHaveAttribute('data-status', 'completed');
  await card.locator('.conv-thread-line').click();
  await card.getByRole('button', {name: 'Reopen', exact: true}).click();
  await expect(card).toHaveAttribute('data-status', 'open');
  await card.getByRole('textbox', {name: 'Reply to this note', exact: true}).fill('A retained reply.');
  await card.getByRole('button', {name: 'Reply', exact: true}).click();
  await expect(card).toContainText('A retained reply.');
  await card.getByRole('button', {name: 'More', exact: true}).click();
  await card.getByRole('button', {name: 'Note history', exact: true}).click();
  const history = page.getByRole('dialog', {name: 'Note history', exact: true});
  await expect(history).toContainText('Revision 3');
  await history.getByRole('button', {name: 'Close', exact: true}).click();
  // A research reference starts in the same composer and continues in its details, which save it with its kind.
  await composer.getByRole('textbox', {name: 'New note', exact: true}).fill('Compare the canonical edition.');
  await composer.getByRole('button', {name: 'Add a research reference', exact: true}).click();
  const details = page.getByRole('dialog', {name: 'New note', exact: true});
  await expect(details.getByLabel('Note type', {exact: true})).toHaveValue('research');
  await expect(details.getByRole('textbox', {name: 'Note body', exact: true})).toHaveText(
    'Compare the canonical edition.'
  );
  await details.getByLabel('Attached to', {exact: true}).selectOption('project');
  await details.getByRole('button', {name: 'Add note', exact: true}).click();
  const research = notes.locator('.conv-thread').filter({hasText: 'Compare the canonical edition.'});
  await expect(research.locator('.conv-message-head').first()).toContainText('Research reference');
  await notes.getByRole('button', {name: 'Filter notes', exact: true}).click();
  await notes.getByLabel('Note kind filter', {exact: true}).selectOption('research');
  await expect(notes.locator('.conv-thread')).toHaveCount(1);
  const all = await (await page.request.get(`/api/projects/${p.project.project_id}/editorial/notes`)).json();
  expect(all.total).toBe(3);
  expect(all.entries.find((n: {body: string}) => n.body === 'Review the exact rendering.').state).toBe(
    'open'
  );
  expect(all.entries.find((n: {body: string}) => n.body === 'Compare the canonical edition.').type).toBe(
    'research'
  );
  await page.screenshot({path: 'test-results/completion-editorial.png'});
});

test('edition copies and archive restoration preserve independent drafts and human readiness', async ({
  page
}) => {
  const p = await open(page);
  await openProjectSettings(page, 'Editions');
  await page.getByRole('button', {name: 'Duplicate edition…', exact: true}).first().click();
  const duplicate = page.getByRole('dialog', {name: 'Duplicate translation edition'});
  await duplicate.getByLabel('New edition name', {exact: true}).fill('Independent editorial copy');
  // Saving the copy reads the project again and rebuilds the bar. The read is held here so that the Application menu is
  // opened before the rebuild lands: the rebuild must leave it open.
  let reading!: () => void, release!: () => void;
  const read = new Promise<void>(resolve => (reading = resolve)),
    held = new Promise<void>(resolve => (release = resolve));
  await page.route(
    `**/api/projects/${p.project.project_id}`,
    async route => {
      reading();
      await held;
      await route.continue();
    },
    {times: 1}
  );
  await duplicate.getByRole('button', {name: 'Create independent edition', exact: true}).click();
  await expect(page.getByRole('dialog')).toHaveCount(0);
  await read;
  const toggle = page.getByRole('button', {name: 'Application menu', exact: true}),
    menu = page.getByRole('menu', {name: 'Application menu', exact: true});
  await toggle.click();
  await expect(menu).toBeVisible();
  release();
  await expect(
    page
      .getByLabel('Translation edition', {exact: true})
      .locator('option', {hasText: 'Independent editorial copy'})
  ).toHaveCount(1);
  await expect(menu).toBeVisible();
  await expect(toggle).toHaveAttribute('aria-expanded', 'true');
  await expect(menu.getByRole('menuitem', {name: 'Project settings', exact: true})).not.toHaveAttribute(
    'aria-disabled',
    'true'
  );
  const detail = await (await page.request.get(`/api/projects/${p.project.project_id}`)).json();
  const copy = detail.editions.find((e: {name: string}) => e.name === 'Independent editorial copy');
  const state = await (
    await page.request.get(`/api/editions/${copy.translation_edition_id}/segments/1`)
  ).json();
  expect(state.head).toBeNull();
  expect(state.ready).toBeFalsy();
  expect(state.draft.text).toBe('Tibetan text.');
  const section = (await openProjectSettings(page, 'Editions'))
    .locator('article')
    .filter({has: page.getByRole('heading', {name: 'Independent editorial copy', exact: true})});
  await section.getByRole('button', {name: 'Archive edition', exact: true}).click();
  await page
    .getByRole('dialog', {name: 'Archive this edition?', exact: true})
    .getByRole('button', {name: 'Archive edition', exact: true})
    .click();
  // The bar is rebuilt once the archive is saved; its edition menu no longer offers the copy.
  await expect(
    page
      .getByLabel('Translation edition', {exact: true})
      .locator('option', {hasText: 'Independent editorial copy'})
  ).toHaveCount(0);
  await openProjectSettings(page, 'Editions');
  await page.getByRole('button', {name: 'Restore edition', exact: true}).click();
  await page
    .getByRole('dialog', {name: 'Restore this edition?', exact: true})
    .getByRole('button', {name: 'Restore edition', exact: true})
    .click();
  await expect(page.getByRole('dialog')).toHaveCount(0);
  const after = await (
    await page.request.get(`/api/editions/${copy.translation_edition_id}/segments/1`)
  ).json();
  expect(after.draft.text).toBe('Tibetan text.');
  expect(after.head).toBeNull();
});

test('project search opens the exact repeated Unicode occurrence and project-level note', async ({page}) => {
  const p = await open(page);
  const target = page.getByRole('textbox', {name: 'Translation passage 1', exact: true});
  await target.fill('😀 literal [.*] literal [.*]');
  await target.press('Tab');
  await expect(page.locator('[data-segment="1"] .save-status')).toHaveAttribute('data-activity', 'saved');
  // Searching the whole project is ⌘⇧F (Ctrl+Shift+F), with the same scope chips as finding in the text.
  await page.keyboard.press('ControlOrMeta+Shift+f');
  // It is a place over the text; results answer as you type.
  const search = page.getByRole('region', {name: 'Project search', exact: true}),
    query = search.getByRole('searchbox', {name: 'Search the whole project', exact: true});
  await query.fill('[.*]');
  await search
    .getByRole('radiogroup', {name: 'Search in'})
    .getByRole('radio', {name: 'Translation', exact: true})
    .click();
  await search.getByRole('button', {name: /^Translation · .+ · Passage 1 · match 2: /}).click();
  await expect(search).toHaveCount(0);
  await expect.poll(() => page.evaluate(() => getSelection()?.toString())).toBe('[.*]');
  expect(
    await target.evaluate(node => {
      const selection = getSelection();
      if (!selection?.rangeCount) return -1;
      const range = document.createRange();
      range.selectNodeContents(node);
      range.setEnd(selection.anchorNode!, selection.anchorOffset);
      return Array.from(range.toString()).length;
    })
  ).toBe(23);
  const noteId = crypto.randomUUID();
  await page.request.put(`/api/projects/${p.project.project_id}/annotations/${noteId}`, {
    headers: {'X-Kanava-Client': 'test'},
    data: {
      operation_id: crypto.randomUUID(),
      expected_revision: 0,
      annotation: {type: 'research', body: 'Project-level unique marker'}
    }
  });
  // Coming back, the place keeps the last words and scope.
  await page.keyboard.press('ControlOrMeta+Shift+f');
  await expect(query).toHaveValue('[.*]');
  await expect(search.getByRole('radio', {name: 'Translation', exact: true})).toHaveAttribute(
    'aria-checked',
    'true'
  );
  await search.getByRole('radio', {name: 'All', exact: true}).click();
  await query.fill('unique marker');
  await search.getByRole('button', {name: 'Project note: Project-level unique marker', exact: true}).click();
  // A project-level note opens in the Notes dialog.
  await expect(page.getByRole('region', {name: 'Notes', exact: true}).locator('mark')).toHaveText(
    'unique marker'
  );
});

test('the inspector width and edition choice recover in a fresh browser', async ({page, browser}) => {
  const p = await open(page);
  await page
    .getByLabel('Translation edition', {exact: true})
    .selectOption(p.editions[0].translation_edition_id);
  // The Workspace dialog sets the one inspector width, the inspector-width appearance parameter.
  const width = async (value: string) => {
    await openSettings(page, 'Workspace');
    const modal = page.getByRole('region', {name: 'Settings', exact: true});
    await modal.getByLabel('Inspector width', {exact: true}).evaluate((node, value) => {
      const range = node as HTMLInputElement;
      range.value = value;
      range.dispatchEvent(new Event('input', {bubbles: true}));
    }, value);
    const saved = page.waitForResponse(
      r => r.url().endsWith('/api/appearance/preferences') && r.request().method() === 'PUT'
    );
    // The width saves as it changes, like every Appearance setting.
    expect((await saved).ok()).toBeTruthy();
    await page.keyboard.press('Escape');
    await expect(modal).toHaveCount(0);
  };
  await width('560');
  const context = await browser.newContext();
  const fresh = await context.newPage();
  try {
    await fresh.goto('http://127.0.0.1:8754/');
    await chooseProject(fresh, new RegExp(p.project.title));
    await expect(fresh.getByLabel('Translation edition', {exact: true})).toHaveValue(
      p.editions[0].translation_edition_id
    );
    await fresh.getByRole('textbox', {name: 'Translation passage 1', exact: true}).click();
    await fresh.keyboard.press('ControlOrMeta+Alt+r');
    await expect(fresh.locator('.inspector')).toHaveCSS('width', '560px');
  } finally {
    await context.close();
    await width('350');
  }
});

test('guideline presets apply as undoable drafts, keep blank style explicit, and preserve recovery history', async ({
  page
}) => {
  const p = await open(page);
  await menuCommand(page, 'Guidelines');
  const style = page.getByRole('textbox', {name: 'Style and voice', exact: true});
  await style.fill('Saved preset wording.');
  await expect(page.locator('.policy-save-status')).toContainText('Changes saved');
  await page.getByRole('button', {name: 'Guideline presets', exact: true}).click();
  await page.getByRole('button', {name: 'Create preset from current draft', exact: true}).click();
  const name = 'Preset ' + crypto.randomUUID();
  const form = page.getByRole('dialog', {name: 'Create guideline preset', exact: true});
  await form.getByRole('textbox', {name: 'Preset name', exact: true}).fill(name);
  await form.getByRole('button', {name: 'Create guideline preset', exact: true}).click();
  await page
    .getByRole('dialog', {name: 'Guideline presets', exact: true})
    .getByRole('button', {name: 'Close', exact: true})
    .click();
  await style.fill('Later draft wording.');
  await expect(page.locator('.policy-save-status')).toContainText('Changes saved');
  await page.getByRole('button', {name: 'Guideline presets', exact: true}).click();
  const card = page
    .getByRole('dialog', {name: 'Guideline presets', exact: true})
    .locator('section')
    .filter({has: page.getByRole('heading', {name, exact: true})});
  await card.getByRole('button', {name: 'Compare and apply preset', exact: true}).click();
  await page.getByRole('button', {name: 'Apply preset to draft', exact: true}).click();
  await expect(style).toHaveText('Saved preset wording.');
  const before = await (await page.request.get(`/api/projects/${p.project.project_id}`)).json();
  expect(before.policies ?? []).toHaveLength(0);
  await page.getByRole('button', {name: 'Undo change', exact: true}).click();
  await expect(style).toHaveText('Later draft wording.');
  await page.getByRole('button', {name: 'Apply changes', exact: true}).click();
  await expect(page.locator('.policy-save-status')).toHaveText('Saved revision 1');
  // Recovery history is the second kind of recovery, inside Recover unsaved changes.
  await page.getByRole('button', {name: 'Recover unsaved changes', exact: true}).click();
  const recovery = page.getByRole('dialog', {name: 'Recover unsaved changes', exact: true});
  await recovery.getByRole('button', {name: 'Recovery history', exact: true}).click();
  const history = page.getByRole('dialog', {name: 'Recovery history', exact: true});
  await history.getByRole('button', {name: /Glossary and guidelines · applied/}).click();
  await history
    .getByRole('button', {name: /^Saved changes/})
    .last()
    .click();
  await history.getByRole('button', {name: 'Recover these changes', exact: true}).click();
  await expect(recovery).toHaveCount(0);
  await expect(history).toHaveCount(0);
  await expect(page.locator('.policy-save-status')).toContainText('Changes saved');
  expect(
    (
      await (
        await page.request.get(`/api/editions/${p.editions[0].translation_edition_id}/segments/1`)
      ).json()
    ).ready
  ).toBeFalsy();
  await page.screenshot({path: 'test-results/completion-guideline-presets.png'});
});

test('policy impact opens the attributed edition and exact source passage without changing readiness', async ({
  page
}) => {
  const p = await open(page);
  // A glossary entry for a term of each passage's own Tibetan changes what its accepted translation was made
  // under. Guideline wording alone affects no passage, so the report after such a save would be empty.
  const terms = new Set<string>();
  for (const id of [1, 2, 3, 4]) {
    const state = await (
      await page.request.get(`/api/editions/${p.editions[0].translation_edition_id}/segments/${id}`)
    ).json();
    terms.add(state.segment.source_text.slice(0, 3));
  }
  const saved = await page.request.put(`/api/policies/policy_${crypto.randomUUID().replaceAll('-', '')}`, {
    headers: {'X-Kanava-Client': 'browser-test', 'X-Operation-Id': crypto.randomUUID()},
    data: {
      name: 'Project terms',
      scope: 'project',
      scope_id: p.project.project_id,
      entries: [...terms].map((headword, i) => ({entry_id: `term-${i}`, headword, preferred: `term ${i}`}))
    }
  });
  expect(saved.ok(), await saved.text()).toBeTruthy();
  await openGuidelines(page);
  await page
    .getByRole('textbox', {name: 'Style and voice', exact: true})
    .fill('Explicit new review requirement.');
  await page.getByRole('button', {name: 'Apply changes', exact: true}).click();
  await expect(page.locator('.policy-save-status')).toHaveText('Saved revision 2');
  await page.getByRole('button', {name: 'Affected passages', exact: true}).click();
  const impact = page.getByRole('dialog', {name: 'Affected passages', exact: true});
  await expect(impact.getByRole('button', {name: 'Open affected passage', exact: true})).toHaveCount(8);
  await impact.getByRole('button', {name: 'Open affected passage', exact: true}).first().click();
  await expect(page.getByRole('textbox', {name: 'Translation passage 1', exact: true})).toBeVisible();
  // The Guidelines view gives way to the passage, whose Review tab carries policy findings.
  await expect(page.locator('.fullscreen-view')).toHaveCount(0);
  await expect(page.getByRole('tab', {name: /^Review/})).toHaveAttribute('aria-selected', 'true');
  await expect(page.locator('#passage-inspector .inspector-header .pane-title')).toHaveText('Passage 1');
  for (const edition of p.editions)
    expect(
      (await (await page.request.get(`/api/editions/${edition.translation_edition_id}/segments/1`)).json())
        .ready
    ).toBeFalsy();
});

test('phonetic editing autosaves exact drafts, retains undo after reload, and accepts only explicitly', async ({
  page
}) => {
  const p = await open(page);
  await page.getByRole('button', {name: 'Select passage 1', exact: true}).click();
  await page.locator('.segment-row[data-segment="1"]').hover();
  await page
    .locator('.segment-row[data-segment="1"]')
    .getByRole('button', {name: 'Alignment', exact: true})
    .click();
  await page.locator('.words-phonetics > summary').click();
  await page.getByRole('button', {name: 'Generate LKT phonetics', exact: true}).click();
  const text = page.getByRole('textbox', {name: 'Phonetic text', exact: true});
  await expect(text).toBeVisible();
  const original = await text.innerText();
  await text.fill('Exact é KVP correction.');
  await expect(page.locator('.phonetic-save-status')).toHaveText('Phonetic draft saved');
  await page.reload();
  await page.getByRole('button', {name: 'Select passage 1', exact: true}).click();
  await page.locator('.segment-row[data-segment="1"]').hover();
  await page
    .locator('.segment-row[data-segment="1"]')
    .getByRole('button', {name: 'Alignment', exact: true})
    .click();
  await page.locator('.words-phonetics > summary').click();
  await expect(text).toHaveText('Exact é KVP correction.');
  await page.getByRole('button', {name: 'Undo phonetic edit', exact: true}).click();
  await expect(text).toHaveText(original);
  await page.getByRole('button', {name: 'Redo phonetic edit', exact: true}).click();
  await expect(text).toHaveText('Exact é KVP correction.');
  await page
    .getByRole('textbox', {name: 'Reason for phonetic correction', exact: true})
    .fill('Reviewed pronunciation in this isolated fixture.');
  await page.getByRole('button', {name: 'Accept phonetic correction', exact: true}).click();
  await expect(page.locator('.inspector-body')).toContainText('Phonetic revision 2');
  const row = await (
    await page.request.get(`/api/editions/${p.editions[0].translation_edition_id}/segments/1`)
  ).json();
  expect(row.ready).toBeFalsy();
  expect(row.head.revision).toBe(1);
  await page.screenshot({path: 'test-results/completion-phonetic-editor.png'});
});

test('publication preview uses current settings without saving a publication snapshot', async ({page}) => {
  const p = await open(page);
  // Publish previews the current text on its own; Refresh asks again.
  const modal = await openPublish(page);
  await expect(modal.getByText(/^Unsaved · passages/)).toBeVisible({timeout: 25000});
  await modal.getByRole('button', {name: 'Refresh preview', exact: true}).click();
  await expect(modal.getByText(/^Unsaved · passages/)).toBeVisible({timeout: 25000});
  await expect(modal.frameLocator('iframe').locator('[data-segment]')).toHaveCount(4);
  expect(
    await (await page.request.get(`/api/projects/${p.project.project_id}/publications`)).json()
  ).toHaveLength(0);
  await page.screenshot({path: 'test-results/completion-unsaved-preview.png'});
});

test('policy revision comparison pages both complete collections without dropping final terms', async ({
  page
}) => {
  const p = await open(page),
    id = 'history-' + crypto.randomUUID();
  const entries = Array.from({length: 80}, (_, index) => ({
    entry_id: 'term-' + index,
    headword: 'བོད་ ' + index,
    preferred: 'Retained term ' + index,
    definition: 'Exact definition ' + index
  }));
  const headers = {'X-Kanava-Client': 'history-test', 'X-Operation-Id': crypto.randomUUID()};
  const first = {name: id, scope: 'project', scope_id: p.project.project_id, expected_revision: 0, entries};
  expect((await page.request.put(`/api/policies/${id}`, {headers, data: first})).ok()).toBeTruthy();
  const nextEntries = entries.map(entry => ({...entry}));
  nextEntries[79].preferred = 'Revised final term';
  expect(
    (
      await page.request.put(`/api/policies/${id}`, {
        headers: {...headers, 'X-Operation-Id': crypto.randomUUID()},
        data: {...first, expected_revision: 1, entries: nextEntries}
      })
    ).ok()
  ).toBeTruthy();
  await menuCommand(page, 'Glossary');
  await page.getByLabel('Glossary collection', {exact: true}).selectOption(id);
  await collectionSettings(page);
  await expect(page.locator('.policy-save-status')).toHaveText('Saved revision 2');
  // The Glossary's one Revision history, for the collection its menu shows.
  await page.locator('.glossary-pane').getByRole('button', {name: 'Revision history', exact: true}).click();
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
