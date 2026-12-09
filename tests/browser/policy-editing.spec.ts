import {glossaryTerms, menuCommand} from './navigation_helpers';
import {chooseProject} from './navigation_helpers';
import {test, expect, type Page} from '@playwright/test';
const headers = {'X-Kanava-Client': 'kanava-local-v1'};
async function open(page: Page) {
  const p = await (await page.request.post('/__test/alignment/project', {headers})).json();
  await page.goto('/');
  await chooseProject(page, new RegExp(p.project.title));
  await menuCommand(page, 'Guidelines');
  await expect(page.getByRole('textbox', {name: 'Style and voice', exact: true})).toBeVisible();
  return p;
}
const box = (page: Page, name: string) => page.getByRole('textbox', {name, exact: true});
async function saved(page: Page) {
  await expect(page.locator('.policy-save-status')).toHaveText(
    'Changes saved · apply them to use them in translation.'
  );
}
async function apply(page: Page, revision: number) {
  await page.getByRole('button', {name: 'Apply changes', exact: true}).click();
  await expect(page.locator('.policy-save-status')).toHaveText(`Saved revision ${revision}`);
}
async function undo(page: Page) {
  await page.getByRole('button', {name: 'Undo change', exact: true}).click();
  await saved(page);
}
async function redo(page: Page) {
  await page.getByRole('button', {name: 'Redo change', exact: true}).click();
  await saved(page);
}

test('rendered glossary prose preserves exact multiline Unicode clipboard text through draft reload and application', async ({
  page
}) => {
  // The Glossary edits a collection once it exists: Guidelines creates it, empty.
  await open(page);
  await apply(page, 1);
  await menuCommand(page, 'Glossary');
  await glossaryTerms(page);
  await page.getByRole('button', {name: '+ Add term', exact: true}).click();
  await box(page, 'Tibetan term').fill('བོད་');
  await box(page, 'Preferred translation').fill('Tibetan');
  await page.getByRole('button', {name: 'Add reference', exact: true}).click();
  const exact = 'བོད་ café e\u0301 🪷\r\nSecond line.\n\n';
  for (const name of ['Definition', 'Usage context', 'Rationale', 'Referenced passage']) {
    const field = box(page, name);
    await expect(field).toHaveAttribute('aria-multiline', 'true');
    await field.focus();
    await field.evaluate((node, exact) => {
      const data = new DataTransfer();
      data.setData('text/plain', exact);
      data.setData('text/html', '<b>Wrong formatted content</b>');
      node.dispatchEvent(new ClipboardEvent('paste', {bubbles: true, cancelable: true, clipboardData: data}));
    }, exact);
    expect(await field.evaluate(node => node.textContent)).toBe(exact);
    expect(await field.locator('b,strong').count()).toBe(0);
  }
  await saved(page);
  await page.reload();
  await menuCommand(page, 'Glossary');
  await glossaryTerms(page);
  await page.locator('.glossary-entry summary').click();
  for (const name of ['Definition', 'Usage context', 'Rationale', 'Referenced passage'])
    expect(await box(page, name).evaluate(node => node.textContent)).toBe(exact);
  const definition = box(page, 'Definition');
  await definition.focus();
  await definition.evaluate(node => {
    const range = document.createRange();
    range.selectNodeContents(node);
    range.collapse(false);
    getSelection()!.removeAllRanges();
    getSelection()!.addRange(range);
  });
  await definition.press('Enter');
  expect(await definition.evaluate(node => node.textContent)).toBe(exact + '\n');
  await definition.pressSequentially('After the blank lines.');
  const edited = exact + '\nAfter the blank lines.';
  await apply(page, 2);
  const id = await page.getByLabel('Glossary collection', {exact: true}).inputValue();
  const policy = (await (await page.request.get(`/api/policies/${id}/revisions/2`)).json()).policy;
  expect(policy.entries[0].definition).toBe(edited);
  expect(policy.entries[0].context).toBe(exact);
  expect(policy.entries[0].rationale).toBe(exact);
  expect(policy.entries[0].references[0].passage).toBe(exact);
  await expect(page.locator('.glossary-entry')).toHaveAttribute('open', '');
  await box(page, 'Definition').scrollIntoViewIfNeeded();
  await page.screenshot({path: 'test-results/policy-multiline.png'});
});

test('undo spans glossary fields, term lifecycle and references, then returns to the guideline field', async ({
  page
}) => {
  await open(page);
  await apply(page, 1);
  await box(page, 'Style and voice').fill('An unpublished style.');
  await menuCommand(page, 'Glossary');
  await glossaryTerms(page);
  await page.getByRole('button', {name: '+ Add term', exact: true}).click();
  await box(page, 'Tibetan term').fill('བོད་');
  await box(page, 'Preferred translation').fill('Tibetan');
  await page.getByRole('button', {name: 'Add reference', exact: true}).click();
  await box(page, 'Reference title').fill('A source note');
  await page.getByRole('button', {name: 'Remove reference', exact: true}).click();
  await undo(page);
  await expect(box(page, 'Reference title')).toHaveValue('A source note');
  await expect(box(page, 'Reference title')).toBeFocused();
  await redo(page);
  await expect(box(page, 'Reference title')).toHaveCount(0);
  await undo(page);
  await page.getByRole('button', {name: 'Retire term', exact: true}).click();
  await undo(page);
  await expect(page.getByRole('button', {name: 'Retire term', exact: true})).toBeVisible();
  await expect(page.getByRole('button', {name: 'Redo change', exact: true})).toBeEnabled();
  await undo(page);
  await expect(box(page, 'Reference title')).toHaveValue('');
  await undo(page);
  await expect(box(page, 'Reference title')).toHaveCount(0);
  await undo(page);
  await expect(box(page, 'Preferred translation')).toHaveValue('');
  await undo(page);
  await expect(box(page, 'Tibetan term')).toHaveValue('');
  await undo(page);
  await expect(page.locator('.glossary-entry')).toHaveCount(0);
  await undo(page);
  await expect(box(page, 'Style and voice')).toHaveText('');
  await expect(box(page, 'Style and voice')).toBeFocused();
  await expect(page.getByRole('button', {name: 'Undo change', exact: true})).toBeDisabled();
  await redo(page);
  await expect(box(page, 'Style and voice')).toHaveText('An unpublished style.');
});

test('saved-policy undo survives reload and creates an explicit compensating revision without deleting history', async ({
  page
}) => {
  await open(page);
  await box(page, 'Style and voice').fill('First style.');
  await apply(page, 1);
  await box(page, 'Style and voice').fill('Second style.');
  await apply(page, 2);
  const id = await page.getByLabel('Collection', {exact: true}).inputValue();
  await page.reload();
  await menuCommand(page, 'Guidelines');
  await undo(page);
  await expect(box(page, 'Style and voice')).toHaveText('First style.');
  expect((await (await page.request.get(`/api/policies/${id}/history`)).json()).items).toHaveLength(2);
  await apply(page, 3);
  await redo(page);
  await expect(box(page, 'Style and voice')).toHaveText('Second style.');
  await apply(page, 4);
  expect(
    (await (await page.request.get(`/api/policies/${id}/history`)).json()).items.map((r: any) => r.revision)
  ).toEqual([4, 3, 2, 1]);
  expect(
    (await (await page.request.get(`/api/policies/${id}/revisions/2`)).json()).policy.guidelines.style
  ).toBe('Second style.');
  await undo(page);
  await box(page, 'Style and voice').fill('A new direction.');
  await expect(page.getByRole('button', {name: 'Redo change', exact: true})).toBeDisabled();
});

test('composition checkpoints only its final prose and is one undoable action', async ({page}) => {
  await open(page);
  await box(page, 'Style and voice').fill('Original');
  await saved(page);
  const field = box(page, 'Style and voice');
  const writes: string[] = [];
  page.on('request', request => {
    if (request.method() === 'PUT' && request.url().includes('/api/policy-drafts/'))
      writes.push(request.postDataJSON().policy.guidelines.style);
  });
  await field.evaluate(node => {
    node.dispatchEvent(new CompositionEvent('compositionstart', {bubbles: true}));
    node.textContent = 'བོ';
    node.dispatchEvent(new InputEvent('input', {bubbles: true, isComposing: true}));
    node.dispatchEvent(
      new KeyboardEvent('keydown', {key: 'z', ctrlKey: true, bubbles: true, cancelable: true})
    );
  });
  await expect(field).toHaveText('བོ');
  expect(writes).toEqual([]);
  await field.evaluate(node => {
    node.textContent = 'བོད་';
    node.dispatchEvent(new CompositionEvent('compositionend', {bubbles: true}));
    node.dispatchEvent(new InputEvent('input', {bubbles: true, inputType: 'insertText'}));
  });
  await saved(page);
  expect(writes).toEqual(['བོད་']);
  await field.press('ControlOrMeta+z');
  await saved(page);
  await expect(field).toHaveText('Original');
  await field.press('ControlOrMeta+Shift+z');
  await saved(page);
  await expect(field).toHaveText('བོད་');
});

test('merge is a single undoable draft action and retains earlier local edits', async ({page}) => {
  await open(page);
  await box(page, 'Style and voice').fill('Original style.');
  await apply(page, 1);
  const id = await page.getByLabel('Collection', {exact: true}).inputValue();
  const policy = (await (await page.request.get(`/api/policies/${id}/revisions/1`)).json()).policy;
  await box(page, 'Style and voice').fill('Local style.');
  await saved(page);
  await page.request.put(`/api/policies/${id}`, {
    headers: {...headers, 'X-Operation-Id': crypto.randomUUID()},
    data: {
      name: policy.name,
      scope: policy.scope,
      scope_id: policy.scope_id,
      expected_revision: 1,
      entries: policy.entries,
      guidelines: {...policy.guidelines, translation: 'Independent saved instructions.'},
      active: true
    }
  });
  await page.getByRole('button', {name: 'Compare with saved version', exact: true}).click();
  await page.getByRole('button', {name: 'Use merged draft', exact: true}).click();
  await expect(box(page, 'Translation instructions')).toHaveText('Independent saved instructions.');
  await undo(page);
  await expect(box(page, 'Translation instructions')).toHaveText('');
  await expect(box(page, 'Style and voice')).toHaveText('Local style.');
  await redo(page);
  await expect(box(page, 'Translation instructions')).toHaveText('Independent saved instructions.');
  await apply(page, 3);
});

test('undo returns to the exact term beyond the first page and restores the Unicode selection', async ({
  page
}) => {
  const p = await open(page);
  const id = 'paged-policy-' + crypto.randomUUID();
  const entries = Array.from({length: 106}, (_, index) => ({
    entry_id: `term-${index}`,
    headword: `བོད་ ${index}`,
    preferred: `term ${index}`,
    definition: index === 105 ? 'བོད་ 🪷 original' : ''
  }));
  await page.request.put(`/api/policies/${id}`, {
    headers: {...headers, 'X-Operation-Id': crypto.randomUUID()},
    data: {name: 'Paged policy', scope: 'project', scope_id: p.project.project_id, entries}
  });
  await menuCommand(page, 'Glossary');
  await page.getByLabel('Glossary collection', {exact: true}).selectOption(id);
  await glossaryTerms(page);
  await page.getByRole('button', {name: 'Next terms', exact: true}).click();
  await page.getByRole('button', {name: 'Next terms', exact: true}).click();
  const entry = page.locator('.glossary-entry').filter({hasText: 'term 105'});
  await entry.locator('summary').click();
  const definition = entry.getByRole('textbox', {name: 'Definition', exact: true});
  await definition.evaluate(node => {
    const range = document.createRange();
    range.setStart(node.firstChild!, 'བོད་ 🪷 '.length);
    range.setEnd(node.firstChild!, node.textContent!.length);
    getSelection()!.setBaseAndExtent(
      node.firstChild!,
      node.textContent!.length,
      node.firstChild!,
      'བོད་ 🪷 '.length
    );
  });
  await definition.pressSequentially('changed');
  await saved(page);
  await page.getByLabel('Filter terms', {exact: true}).fill('term 0');
  await undo(page);
  await expect(page.getByLabel('Filter terms', {exact: true})).toHaveValue('');
  await expect(definition).toHaveText('བོད་ 🪷 original');
  await expect(definition).toBeFocused();
  expect(await page.evaluate(() => getSelection()?.toString())).toBe('original');
  expect(await page.evaluate(() => getSelection()!.anchorOffset > getSelection()!.focusOffset)).toBe(true);
  await redo(page);
  await expect(definition).toHaveText('བོད་ 🪷 changed');
});

test('scope changes undo as one draft operation and become fixed when the collection is saved', async ({
  page
}) => {
  await open(page);
  await page.getByLabel('Applies to', {exact: true}).selectOption('global');
  await saved(page);
  await undo(page);
  await expect(page.getByLabel('Applies to', {exact: true})).toHaveValue('project');
  await redo(page);
  await expect(page.getByLabel('Applies to', {exact: true})).toHaveValue('global');
  await box(page, 'Collection name').fill('Saved scope ' + crypto.randomUUID());
  await apply(page, 1);
  await undo(page);
  await expect(box(page, 'Collection name')).toHaveValue('Glossary and guidelines');
  await expect(page.getByLabel('Applies to', {exact: true})).toHaveValue('global');
  await expect(page.getByLabel('Applies to', {exact: true})).toBeDisabled();
  await expect(page.getByRole('button', {name: 'Undo change', exact: true})).toBeDisabled();
});

test('a newer externally saved revision cannot inherit an older local undo history', async ({page}) => {
  await open(page);
  await box(page, 'Style and voice').fill('Local revision');
  await apply(page, 1);
  const id = await page.getByLabel('Collection', {exact: true}).inputValue();
  const policy = (await (await page.request.get(`/api/policies/${id}/revisions/1`)).json()).policy;
  await page.request.put(`/api/policies/${id}`, {
    headers: {...headers, 'X-Operation-Id': crypto.randomUUID()},
    data: {
      name: policy.name,
      scope: policy.scope,
      scope_id: policy.scope_id,
      expected_revision: 1,
      entries: policy.entries,
      guidelines: {...policy.guidelines, style: 'Another saved revision'},
      active: true
    }
  });
  await page.reload();
  await menuCommand(page, 'Guidelines');
  await expect(box(page, 'Style and voice')).toHaveText('Another saved revision');
  await expect(page.getByRole('button', {name: 'Undo change', exact: true})).toBeDisabled();
});

test('a late older save acknowledgement cannot replace the undo history of a newer applied recovery', async ({
  page
}) => {
  await open(page);
  await box(page, 'Collection name').fill('Applied history race');
  await box(page, 'Style and voice').fill('First applied style.');
  let release!: () => void, received!: () => void;
  const held = new Promise<void>(resolve => {
      release = resolve;
    }),
    sent = new Promise<void>(resolve => {
      received = resolve;
    });
  let first = true;
  await page.route('**/api/policy-drafts/*/apply', async route => {
    if (!first) return route.continue();
    first = false;
    const response = await route.fetch();
    received();
    await held;
    await route.fulfill({response});
  });
  await page.getByRole('button', {name: 'Apply changes', exact: true}).click();
  await sent;
  await page.getByRole('button', {name: 'Recover unsaved changes', exact: true}).click();
  const modal = page.getByRole('dialog', {name: 'Recover unsaved changes', exact: true});
  await modal.getByRole('button', {name: /^Applied history race ·/}).click();
  await modal.getByRole('button', {name: 'Copy draft into this window', exact: true}).click();
  await expect(modal).toHaveCount(0);
  await box(page, 'Style and voice').fill('Second applied style.');
  await apply(page, 2);
  const delivered = page.waitForResponse(r => r.url().endsWith('/apply') && r.request().method() === 'POST');
  release();
  await delivered;
  await expect(page.getByText('Changes applied.', {exact: true})).toHaveCount(2);
  await page.reload();
  await menuCommand(page, 'Guidelines');
  await expect(box(page, 'Style and voice')).toHaveText('Second applied style.');
  await undo(page);
  await expect(box(page, 'Style and voice')).toHaveText('First applied style.');
});

test('an older open draft database connection cannot block the new policy editor', async ({
  page,
  context
}) => {
  await page.route('**/legacy-policy-client', route =>
    route.fulfill({contentType: 'text/html', body: '<title>Earlier draft client fixture</title>'})
  );
  await page.goto('/legacy-policy-client');
  await page.evaluate(async () => {
    await new Promise<void>((resolve, reject) => {
      const request = indexedDB.open('kanava-policy-drafts', 1);
      request.onupgradeneeded = () => request.result.createObjectStore('journals', {keyPath: 'key'});
      request.onsuccess = () => {
        (window as any).retainedDraftConnection = request.result;
        resolve();
      };
      request.onerror = () => reject(request.error);
    });
  });
  const next = await context.newPage();
  try {
    await open(next);
    await box(next, 'Style and voice').fill('No upgrade blockage.');
    await saved(next);
    await undo(next);
    await expect(box(next, 'Style and voice')).toHaveText('');
  } finally {
    await next.close();
  }
});
