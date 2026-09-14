import {test, expect} from '@playwright/test';

function tsv(rows: string[][]) { const quote = (value: string) => '"'+value.replaceAll('"','""')+'"'; return ['Tibetan\tDescription', ...rows.map(row => row.map(quote).join('\t'))].join('\n'); }

test('dictionary import, Wylie lookup, source preferences and safe expanded entries', async ({page}) => {
  const errors: string[] = []; const external: string[] = [];
  page.on('pageerror', error => errors.push(error.message));
  page.on('request', request => { if (request.url().startsWith('https://example.com/')) external.push(request.url()); });
  await page.goto('/'); await page.getByRole('button', {name: 'Dictionaries', exact: true}).click();
  await expect(page.getByText('Upstream file is identical to 84000.', {exact: true})).toBeVisible();
  await page.getByRole('button', {name: 'Only Lotus King', exact: true}).click();
  const row = page.locator('.dictionary-source').filter({has: page.getByRole('checkbox', {name: 'Lotus King', exact: true})});
  await row.getByText('Versions and import', {exact: true}).click();
  const data = tsv([
    ['ཆོས་', 'First meaning of Dharma.'],
    ['ཆོས་', '<p>Second <strong>meaning</strong> with literal [.*].</p><script>window.__dictPwned=true</script><img src="https://example.com/x" onerror="window.__dictPwned=true">'],
    ['བོད་', 'Tibetan, the source language.'],
    ['སེམས་', 'Mind.\nA second line.\nA third line.\nA fourth line.\nA fifth line.'],
  ]);
  const uploaded = page.waitForResponse(r => r.request().method() === 'POST' && r.url().includes('/dictionaries/lotus_king/import'));
  await row.getByLabel('Import a local Padma file').setInputFiles({name: 'dictionary fixture.csv', mimeType: 'text/tab-separated-values', buffer: Buffer.from(data)});
  expect((await uploaded).ok()).toBeTruthy();
  const ran = await page.request.post('/__test/resources/run', {headers: {'X-Kanava-Client': 'browser-fixture'}}); expect(ran.ok()).toBeTruthy();
  await expect(row).toContainText('installed · 4 entries');
  await page.locator('.dictionary-resources > summary').click();
  await page.getByLabel('Query', {exact: true}).fill('chos');
  await page.getByRole('button', {name: 'Look up in dictionaries', exact: true}).click();
  await expect(page.locator('.dictionary-status')).toContainText('2 matching entries · query: ཆོས་');
  await expect(page.locator('.dictionary-entry')).toHaveCount(2);
  await page.locator('.dictionary-entry').nth(1).getByRole('button', {name: 'Read full entry', exact: true}).click();
  await expect(page.locator('.dictionary-entry').nth(1).locator('.dictionary-definition strong')).toHaveText('meaning');
  await expect(page.locator('.dictionary-entry script, .dictionary-entry img')).toHaveCount(0);
  expect(await page.evaluate(() => (window as unknown as {__dictPwned?: boolean}).__dictPwned)).toBeUndefined();
  expect(external).toEqual([]);
  await page.getByLabel('Lookup mode', {exact: true}).selectOption('description');
  await page.getByLabel('Query', {exact: true}).fill('[.*]');
  await page.getByRole('button', {name: 'Look up in dictionaries', exact: true}).click();
  await expect(page.locator('.dictionary-entry')).toHaveCount(1);
  await page.locator('.dictionary-entry').getByText('Source version and original entry', {exact: true}).click();
  await expect(page.locator('.dictionary-provenance')).toContainText('Entry 3');
  await page.screenshot({path: 'test-results/padma-dictionary.png', fullPage: true});
  const persisted = page.waitForResponse(r => r.request().method() === 'PUT' && r.url().includes('/dictionary_preferences'));
  await page.getByLabel('Lookup mode', {exact: true}).selectOption('exact'); await persisted;
  await page.reload(); await page.getByRole('button', {name: 'Dictionaries', exact: true}).click();
  await expect(page.getByLabel('Lookup mode', {exact: true})).toHaveValue('exact');
  await expect(page.locator('.dictionary-resources > summary')).toContainText('1 selected · 1 installed');
  expect(errors).toEqual([]);
});

test('AI word lookup remains the default and Padma mode uses the captured Tibetan selection', async ({page}) => {
  await page.goto('/'); await page.getByRole('button', {name: /Typography and editing fixture/}).click();
  await page.locator('.source-text').first().evaluate(node => {
    const range=document.createRange();range.setStart(node.firstChild!,0);range.setEnd(node.firstChild!,4);
    const selection=getSelection()!;selection.removeAllRanges();selection.addRange(range);document.dispatchEvent(new Event('selectionchange'));
  });
  await page.getByRole('button', {name: 'Research', exact: true}).click();
  await expect(page.getByLabel('Research mode')).toHaveValue('research');
  await expect(page.getByRole('button', {name: 'Lookup word', exact: true})).toBeVisible();
  await page.getByLabel('Research mode').selectOption('dictionary');
  await expect(page.getByLabel('Query', {exact: true})).toHaveValue('བོད་');
  await expect(page.locator('.dictionary-entry')).toContainText('Tibetan, the source language.');
});
