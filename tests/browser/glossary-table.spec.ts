import {test, expect, type Page} from '@playwright/test';
import {chooseProject, menuCommand} from './navigation_helpers';
const headers = {'X-Kanava-Client': 'glossary-table-tests'};
const columns = [
  'Tibetan',
  'English',
  'Meaning and scope',
  'Allowed grammatical forms',
  'Contextual exceptions',
  'Related entries',
  'Rationale and sources',
  'Status and open questions'
];
async function open(page: Page) {
  const p = await (await page.request.post('/__test/alignment/project', {headers})).json(),
    id = crypto.randomUUID();
  const created = await page.request.put('/api/policies/' + id, {
    headers: {...headers, 'X-Operation-Id': crypto.randomUUID()},
    data: {name: 'Grid fixture ' + id, scope: 'project', scope_id: p.project.project_id}
  });
  expect(created.ok()).toBeTruthy();
  await page.goto('/');
  await chooseProject(page, new RegExp(p.project.title));
  await menuCommand(page, 'Glossary');
  await page.getByLabel('Glossary collection', {exact: true}).selectOption(id);
  await page.getByRole('button', {name: 'Edit collection', exact: true}).click();
  await expect(page.locator('.glossary-table-workspace')).toBeVisible();
  return {p, id};
}
const cell = (page: Page, c: number, row: number) =>
  page.getByRole('textbox', {name: `${columns[c]} row ${row}`, exact: true});
const saved = (page: Page) => expect(page.locator('.glossary-table-status')).toHaveText('All changes saved');
async function paste(page: Page, text: string, target = '.glossary-table-workspace') {
  await page.locator(target).evaluate((node, text) => {
    const data = new DataTransfer();
    data.setData('text/plain', text);
    node.dispatchEvent(new ClipboardEvent('paste', {bubbles: true, cancelable: true, clipboardData: data}));
  }, text);
}

test('empty collection becomes an eight-column full-area table and saves without a Save button', async ({
  page
}) => {
  const {id} = await open(page);
  await expect(page.locator('.glossary-grid thead th')).toHaveText(['#', ...columns]);
  await expect(page.locator('.glossary-grid tr[data-entry]')).toHaveCount(0);
  await expect(page.locator('.glossary-table-workspace').getByRole('button', {name: /^Save/})).toHaveCount(0);
  await page.getByRole('button', {name: 'Add rows', exact: true}).click();
  await cell(page, 0, 1).fill('ཀ་དག་');
  await saved(page);
  let state = await (await page.request.get(`/api/policies/${id}/table`)).json();
  expect(state.incomplete).toBe(1);
  expect(state.revision).toBe(1);
  await cell(page, 1, 1).fill('Primordial purity');
  await cell(page, 7, 1).fill('Established');
  await saved(page);
  state = await (await page.request.get(`/api/policies/${id}/table`)).json();
  expect(state.rows[0].cells).toEqual(['ཀ་དག་', 'Primordial purity', '', '', '', '', '', 'Established']);
  await page.getByRole('button', {name: 'Close glossary table', exact: true}).click();
  await expect(page.locator('.glossary-table-workspace')).toHaveCount(0);
  await expect(page.locator('.fullscreen-view[data-view=glossary]')).toBeVisible();
  await page.getByRole('button', {name: 'Edit collection', exact: true}).click();
  await expect(cell(page, 7, 1)).toHaveValue('Established');
});

test('multi-row paste creates extra rows, preserves all eight exact cells and undoes as one change', async ({
  page
}) => {
  const {id} = await open(page);
  await page.getByLabel('Number of rows to add', {exact: true}).fill('2');
  await page.getByRole('button', {name: 'Add rows', exact: true}).click();
  await cell(page, 0, 1).focus();
  const values = Array.from({length: 5}, (_, i) => [
    `བོད་${i}`,
    'English ' + i,
    'Meaning é 😀\nsecond line',
    'forms',
    'exceptions',
    'related',
    'G, line ' + i,
    'Question?'
  ]);
  const data = [columns, ...values]
    .map(r => r.map(v => '"' + v.replaceAll('"', '""') + '"').join('\t'))
    .join('\r\n');
  await paste(page, data);
  await saved(page);
  expect(
    (await (await page.request.get(`/api/policies/${id}/table`)).json()).rows.map((r: any) => r.cells)
  ).toEqual(values);
  await page.getByRole('button', {name: 'Undo glossary edit', exact: true}).click();
  await saved(page);
  expect((await (await page.request.get(`/api/policies/${id}/table`)).json()).rows).toHaveLength(2);
  await page.getByRole('button', {name: 'Redo glossary edit', exact: true}).click();
  await saved(page);
  expect((await (await page.request.get(`/api/policies/${id}/table`)).json()).rows).toHaveLength(5);
});

test('empty-slot overflow inserts before populated rows rather than overwriting them', async ({page}) => {
  const {id} = await open(page);
  await page.getByLabel('Number of rows to add', {exact: true}).fill('3');
  await page.getByRole('button', {name: 'Add rows', exact: true}).click();
  await cell(page, 0, 3).fill('བོད་');
  await cell(page, 1, 3).fill('Keep this entry');
  await saved(page);
  await page.getByLabel('Select row 1', {exact: true}).check();
  await page.getByLabel('Select row 2', {exact: true}).check();
  await paste(page, 'ཀ་\tA\nཁ་\tB\nག་\tC\nང་\tD');
  await saved(page);
  const state = await (await page.request.get(`/api/policies/${id}/table`)).json();
  expect(state.rows).toHaveLength(5);
  expect(state.rows[4].cells[1]).toBe('Keep this entry');
});

test('lost save acknowledgement replays exactly once after reload and retains later typing', async ({
  page
}) => {
  const {id} = await open(page);
  let first = true;
  const requests: any[] = [];
  await page.route(`**/api/policies/${id}/table`, async route => {
    if (route.request().method() !== 'PATCH') return route.continue();
    requests.push(route.request().postDataJSON());
    if (first) {
      first = false;
      await route.fetch();
      return route.abort();
    }
    return route.continue();
  });
  await paste(page, 'ཀ་\tRetained original');
  await expect(page.locator('.glossary-table-status')).toContainText('Save failed');
  await cell(page, 2, 1).fill('Later exact é reasoning');
  await saved(page);
  expect(requests[0].operation_id).toBe(requests[1].operation_id);
  expect((await (await page.request.get(`/api/policies/${id}/table`)).json()).rows).toHaveLength(1);
  await page.getByRole('button', {name: 'Close glossary table', exact: true}).click();
  await expect(page.locator('.glossary-table-workspace')).toHaveCount(0);
  await page.reload();
  await menuCommand(page, 'Glossary');
  await page.getByLabel('Glossary collection', {exact: true}).selectOption(id);
  await page.getByRole('button', {name: 'Edit collection', exact: true}).click();
  await expect(cell(page, 2, 1)).toHaveValue('Later exact é reasoning');
});

test('cell conflicts retain local work and require explicit comparison before replacement', async ({
  page
}) => {
  const {id} = await open(page);
  await paste(page, 'ཀ་\tOriginal');
  await saved(page);
  const state = await (await page.request.get(`/api/policies/${id}/table`)).json();
  const row = state.rows[0],
    other = [...row.cells];
  other[1] = 'Other window';
  const response = await page.request.patch(`/api/policies/${id}/table`, {
    headers,
    data: {
      operation_id: crypto.randomUUID(),
      client_id: 'other-window',
      patches: [{entry_id: row.entry_id, before: row.cells, after: other}]
    }
  });
  expect(response.ok()).toBeTruthy();
  await cell(page, 1, 1).fill('My reviewed choice');
  await expect(page.locator('.glossary-table-status')).toContainText('Changed elsewhere');
  await expect(cell(page, 1, 1)).toHaveValue('My reviewed choice');
  await page.getByRole('button', {name: 'Review conflicting changes', exact: true}).click();
  await expect(page.getByRole('dialog', {name: 'Compare glossary changes'})).toContainText('Other window');
  await page.getByRole('button', {name: 'Apply reviewed changes', exact: true}).click();
  await saved(page);
  expect((await (await page.request.get(`/api/policies/${id}/table`)).json()).rows[0].cells[1]).toBe(
    'My reviewed choice'
  );
});

test('an open table and uncertain checkpoint recover after a browser reload without duplicate rows', async ({
  page
}) => {
  const {id} = await open(page);
  let fail = true;
  const payloads: any[] = [];
  await page.route(`**/api/policies/${id}/table`, async route => {
    if (route.request().method() !== 'PATCH') return route.continue();
    payloads.push(route.request().postDataJSON());
    const response = await route.fetch();
    if (fail) return route.abort();
    return route.fulfill({response});
  });
  await paste(page, 'ཀ་\tBefore reload');
  await expect(page.locator('.glossary-table-status')).toContainText('Save failed');
  page.on('dialog', d => d.accept());
  await page.reload();
  await expect(page.locator('.glossary-table-workspace')).toBeVisible();
  await expect(cell(page, 1, 1)).toHaveValue('Before reload');
  await expect(page.locator('.glossary-table-status')).toContainText('Save failed');
  fail = false;
  await page.getByRole('button', {name: 'Retry autosave', exact: true}).click();
  await saved(page);
  expect(new Set(payloads.map(p => p.operation_id)).size).toBe(1);
  expect((await (await page.request.get(`/api/policies/${id}/table`)).json()).rows).toHaveLength(1);
});

test('large pasted collections keep a bounded table and preserve late-row edits', async ({page}) => {
  const {id} = await open(page);
  const values = Array.from({length: 600}, (_, i) => [
    `བོད་${i}`,
    'English ' + i,
    '',
    '',
    '',
    '',
    'Source ' + i,
    'Open'
  ]);
  await paste(page, values.map(r => r.join('\t')).join('\n'));
  await saved(page);
  expect(await page.locator('.glossary-grid tr[data-entry]').count()).toBeLessThan(45);
  await page.locator('.glossary-grid-scroll').evaluate(n => {
    n.scrollTop = n.scrollHeight;
  });
  await expect(cell(page, 1, 600)).toBeVisible();
  await cell(page, 1, 600).fill('A late exact edit.');
  await saved(page);
  const state = await (await page.request.get(`/api/policies/${id}/table`)).json();
  expect(state.rows).toHaveLength(600);
  expect(state.rows[599].cells[1]).toBe('A late exact edit.');
  await page.screenshot({path: 'test-results/glossary-table-late-row.png'});
});

test('Tibetan composition saves only its completed cell and keyboard navigation grows the table', async ({
  page
}) => {
  const {id} = await open(page);
  await page.getByRole('button', {name: 'Add rows', exact: true}).click();
  await saved(page);
  const target = cell(page, 0, 1);
  await target.focus();
  await target.evaluate(n => {
    n.dispatchEvent(new CompositionEvent('compositionstart', {bubbles: true}));
    (n as HTMLTextAreaElement).value = 'བོ';
    n.dispatchEvent(new InputEvent('input', {bubbles: true, isComposing: true}));
  });
  await page.waitForTimeout(750);
  expect((await (await page.request.get(`/api/policies/${id}/table`)).json()).rows[0].cells[0]).toBe('');
  await target.evaluate(n => {
    (n as HTMLTextAreaElement).value = 'བོད་';
    n.dispatchEvent(new CompositionEvent('compositionend', {bubbles: true}));
  });
  await saved(page);
  await target.press('Tab');
  await expect(cell(page, 1, 1)).toBeFocused();
  await cell(page, 1, 1).fill('Tibetan');
  await cell(page, 1, 1).press('Enter');
  await expect(cell(page, 1, 2)).toBeFocused();
  await saved(page);
});

test('removing selected rows and undo restores their original order', async ({page}) => {
  const {id} = await open(page);
  await paste(page, 'ཀ་\tFirst\nཁ་\tSecond\nག་\tThird');
  await saved(page);
  await page.getByLabel('Select row 1', {exact: true}).check();
  await page.getByLabel('Select row 2', {exact: true}).check();
  await page.getByRole('button', {name: 'Remove selected rows', exact: true}).click();
  await saved(page);
  await expect(cell(page, 1, 1)).toHaveValue('Third');
  await page.getByRole('button', {name: 'Undo glossary edit', exact: true}).click();
  await saved(page);
  expect(
    (await (await page.request.get(`/api/policies/${id}/table`)).json()).rows.map((r: any) => r.cells[1])
  ).toEqual(['First', 'Second', 'Third']);
});

test('a definitive save rejection can be corrected without replaying the rejected checkpoint', async ({
  page
}) => {
  const {id} = await open(page);
  await paste(page, 'ཀ་\tOriginal');
  await saved(page);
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
        body: JSON.stringify({code: 'SCHEMA_INVALID', message: 'Rejected fixture value'})
      });
    }
    return route.continue();
  });
  await cell(page, 2, 1).fill('Rejected fixture value');
  await expect(page.locator('.glossary-table-status')).toContainText('Save failed');
  await cell(page, 2, 1).fill('Corrected meaning');
  await saved(page);
  expect(operations[1]).not.toBe(operations[0]);
  expect((await (await page.request.get(`/api/policies/${id}/table`)).json()).rows[0].cells[2]).toBe(
    'Corrected meaning'
  );
});

test('CSV import keeps column order, quoted commas and multiline notes exactly', async ({page}) => {
  const {id} = await open(page);
  const values = [
    'ཀ་',
    'A',
    'A meaning, with comma\r\nand é',
    'Plural forms',
    'Exception',
    'Related entry',
    'G, line 3',
    'Established'
  ];
  const csv = [columns, values]
    .map(row => row.map(v => '"' + v.replaceAll('"', '""') + '"').join(','))
    .join('\r\n');
  await page
    .locator('.glossary-table-header input[type=file]')
    .setInputFiles({name: 'glossary.csv', mimeType: 'text/csv', buffer: Buffer.from(csv)});
  await saved(page);
  expect((await (await page.request.get(`/api/policies/${id}/table`)).json()).rows[0].cells).toEqual(values);
});

test('single-column rows pasted into a blank row grow the table, while merged cells are rejected', async ({
  page
}) => {
  const {id} = await open(page);
  await page.getByRole('button', {name: 'Add rows', exact: true}).click();
  await cell(page, 0, 1).focus();
  await paste(page, 'ཀ་\nཁ་\nག་', '.glossary-cell[data-column="0"]');
  await saved(page);
  expect(
    (await (await page.request.get(`/api/policies/${id}/table`)).json()).rows.map((r: any) => r.cells[0])
  ).toEqual(['ཀ་', 'ཁ་', 'ག་']);
  await page.locator('.glossary-table-workspace').evaluate(node => {
    const data = new DataTransfer();
    data.setData('text/html', '<table><tr><td colspan="2">Unaligned content</td></tr></table>');
    node.dispatchEvent(new ClipboardEvent('paste', {bubbles: true, cancelable: true, clipboardData: data}));
  });
  await expect(
    page.getByText('Unmerge spreadsheet cells before pasting. Nothing was changed.', {exact: true})
  ).toBeVisible();
  expect((await (await page.request.get(`/api/policies/${id}/table`)).json()).rows).toHaveLength(3);
});

test('keyboard cell navigation reveals the last column without scrolling the page or hiding Close', async ({
  page
}) => {
  await open(page);
  await page.setViewportSize({width: 1024, height: 900});
  await page.getByRole('button', {name: 'Add rows', exact: true}).click();
  await cell(page, 0, 1).focus();
  for (let i = 0; i < 7; i++) await page.keyboard.press('Tab');
  await expect(cell(page, 7, 1)).toBeFocused();
  const result = await cell(page, 7, 1).evaluate(node => {
    const box = node.getBoundingClientRect(),
      view = document.querySelector('.glossary-grid-scroll')!.getBoundingClientRect();
    return {
      left: box.left,
      right: box.right,
      viewportRight: view.right,
      page: document.documentElement.scrollWidth,
      width: innerWidth
    };
  });
  expect(result.right).toBeLessThanOrEqual(result.viewportRight);
  expect(result.left).toBeGreaterThanOrEqual(0);
  expect(result.page).toBe(result.width);
  await expect(page.getByRole('button', {name: 'Close glossary table', exact: true})).toBeVisible();
});

test('collection loading keeps its initial placeholder read-only', async ({page}) => {
  let enter!: () => void, release!: () => void;
  const entered = new Promise<void>(r => (enter = r)),
    held = new Promise<void>(r => (release = r));
  await page.route('**/api/policies/*/table', async route => {
    if (route.request().method() !== 'GET') return route.continue();
    const response = await route.fetch();
    enter();
    await held;
    await route.fulfill({response});
  });
  await open(page);
  await entered;
  await expect(page.locator('.glossary-table-workspace')).toHaveAttribute('aria-busy', 'true');
  await expect(page.locator('.glossary-table-actions')).toHaveAttribute('inert', '');
  await expect(page.getByRole('button', {name: 'Close glossary table', exact: true})).toBeDisabled();
  release();
  await expect(page.locator('.glossary-table-workspace')).not.toHaveAttribute('aria-busy', 'true');
  await page.getByRole('button', {name: 'Add rows', exact: true}).click();
  await saved(page);
  await expect(cell(page, 0, 1)).toBeEditable();
});
