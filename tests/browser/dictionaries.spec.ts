import {chooseProject, menuCommand, openSettings} from './navigation_helpers';
import {test, expect} from '@playwright/test';

function tsv(rows: string[][]) {
  const quote = (value: string) => '"' + value.replaceAll('"', '""') + '"';
  return ['Tibetan\tDescription', ...rows.map(row => row.map(quote).join('\t'))].join('\n');
}

test('dictionary import in the catalogue, Wylie lookup in Words, source preferences and safe expanded entries', async ({
  page
}) => {
  const errors: string[] = [];
  const external: string[] = [];
  page.on('pageerror', error => errors.push(error.message));
  page.on('request', request => {
    if (request.url().startsWith('https://example.com/')) external.push(request.url());
  });
  await page.goto('/');
  await openSettings(page, 'Dictionaries');
  await expect(page.getByText('Upstream file is identical to 84000.', {exact: true})).toBeVisible();
  await page.getByRole('button', {name: 'Only Lotus King', exact: true}).click();
  const row = page
    .locator('.dictionary-source')
    .filter({has: page.getByRole('checkbox', {name: 'Lotus King', exact: true})});
  await row.getByText('Versions and import', {exact: true}).click();
  const data = tsv([
    ['ཆོས་', 'First meaning of Dharma.'],
    [
      'ཆོས་',
      '<p>Second <strong>meaning</strong> with literal [.*].</p><script>window.__dictPwned=true</script><img src="https://example.com/x" onerror="window.__dictPwned=true">'
    ],
    ['བོད་', 'Tibetan, the source language.'],
    ['སེམས་', 'Mind.\nA second line.\nA third line.\nA fourth line.\nA fifth line.']
  ]);
  const uploaded = page.waitForResponse(
    r => r.request().method() === 'POST' && r.url().includes('/dictionaries/lotus_king/import')
  );
  await row.getByLabel('Import a local Padma file').setInputFiles({
    name: 'dictionary fixture.csv',
    mimeType: 'text/tab-separated-values',
    buffer: Buffer.from(data)
  });
  expect((await uploaded).ok()).toBeTruthy();
  const ran = await page.request.post('/__test/resources/run', {
    headers: {'X-Kanava-Client': 'browser-fixture'}
  });
  expect(ran.ok()).toBeTruthy();
  await expect(row).toContainText('installed · 4 entries');
  // The catalogue has no lookup: the one lookup surface is the Words tab of the passage inspector.
  await expect(page.getByLabel('Dictionary query', {exact: true})).toHaveCount(0);
  await page.keyboard.press('Escape');
  await chooseProject(page, /Typography and editing fixture/);
  await page.getByRole('textbox', {name: 'Translation passage 1', exact: true}).click();
  await page.keyboard.press('ControlOrMeta+Alt+r');
  const query = page.getByLabel('Dictionary query', {exact: true});
  await query.fill('chos');
  await query.press('Enter');
  await expect(page.locator('.dictionary-status')).toContainText('2 matching entries · query: ཆོས་');
  await expect(page.locator('.dictionary-entry')).toHaveCount(2);
  await page
    .locator('.dictionary-entry')
    .nth(1)
    .getByRole('button', {name: 'Read full entry', exact: true})
    .click();
  await expect(page.locator('.dictionary-entry').nth(1).locator('.dictionary-definition strong')).toHaveText(
    'meaning'
  );
  await expect(page.locator('.dictionary-entry script, .dictionary-entry img')).toHaveCount(0);
  expect(
    await page.evaluate(() => (window as unknown as {__dictPwned?: boolean}).__dictPwned)
  ).toBeUndefined();
  expect(external).toEqual([]);
  await page.getByLabel('Lookup mode', {exact: true}).selectOption('description');
  await query.fill('[.*]');
  await query.press('Enter');
  await expect(page.locator('.dictionary-entry')).toHaveCount(1);
  await page
    .locator('.dictionary-entry')
    .getByText('Source version and original entry', {exact: true})
    .click();
  await expect(page.locator('.dictionary-provenance')).toContainText('Entry 3');
  await page.screenshot({path: 'test-results/padma-dictionary.png', fullPage: true});
  await page.reload();
  await openSettings(page, 'Dictionaries');
  await expect(page.locator('.dictionary-sources-summary')).toContainText('1 selected · 1 installed');
  expect(errors).toEqual([]);
});

test('Words answers a Tibetan selection from the dictionaries, beside the AI commands', async ({page}) => {
  await page.goto('/');
  await chooseProject(page, /Typography and editing fixture/);
  await page
    .locator('.source-text')
    .first()
    .evaluate(node => {
      const range = document.createRange();
      range.setStart(node.firstChild!, 0);
      range.setEnd(node.firstChild!, 4);
      const selection = getSelection()!;
      selection.removeAllRanges();
      selection.addRange(range);
      document.dispatchEvent(new Event('selectionchange'));
    });
  await page.keyboard.press('ControlOrMeta+Alt+r');
  await expect(page.getByLabel('Research mode')).toHaveValue('research');
  await expect(page.getByRole('button', {name: 'Lookup word', exact: true})).toBeVisible();
  await expect(page.getByLabel('Research mode').locator('option')).toHaveText([
    'AI research',
    'Translation memory',
    'Source corpus',
    'Tibetan concordance'
  ]);
  await expect(page.getByLabel('Dictionary query', {exact: true})).toHaveValue('བོད་');
  await expect(page.locator('.words-dictionary .dictionary-entry')).toContainText(
    'Tibetan, the source language.'
  );
});

test('an English selection looks up the Tibetan it is aligned with (#1)', async ({page}) => {
  const headers = {'X-Kanava-Client': 'dictionary-words'},
    p = await (await page.request.post('/__test/alignment/project', {headers})).json();
  await page.goto('/');
  await chooseProject(page, new RegExp(p.project.title));
  // Word-by-word alignment: བོད་ ↔ Tibetan, ཡིག ↔ text.
  const eid = await page.getByLabel('Translation edition', {exact: true}).inputValue(),
    state = await (await page.request.get(`/api/editions/${eid}/segments/1`)).json();
  const group = (source: number, target: number, kind = 'lexical') => ({
    source_token_ids: [source],
    target_token_ids: [target],
    kind,
    reason: null,
    transliteration_tag: null,
    transliteration_profile_ref: null
  });
  const draft = await (
    await page.request.put(`/api/editions/${eid}/segments/1/draft`, {
      headers,
      data: {
        client_id: 'fixture',
        operation_id: 'words-' + eid,
        expected_sequence: state.draft?.sequence ?? 0,
        expected_parent_revision: state.head.revision,
        text: 'Tibetan text.',
        source_token_snapshot_id: state.source_tokens.token_snapshot_id,
        alignment: [group(1, 1), group(3, 3), group(4, 4, 'punctuation')],
        marks: []
      }
    })
  ).json();
  expect(draft.alignment_valid).toBe(true);
  expect(
    (
      await page.request.post(`/api/editions/${eid}/segments/1/commit`, {
        headers,
        data: {
          operation_id: 'words-commit-' + eid,
          expected_sequence: draft.sequence,
          expected_parent_revision: state.head.revision,
          reason: 'Word-level fixture'
        }
      })
    ).ok()
  ).toBeTruthy();
  await page.reload();
  const target = page.getByRole('textbox', {name: 'Translation passage 1', exact: true});
  await target.click();
  await target.evaluate(node => {
    const range = document.createRange();
    range.setStart(node.firstChild!, 0);
    range.setEnd(node.firstChild!, 7);
    getSelection()!.removeAllRanges();
    getSelection()!.addRange(range);
    document.dispatchEvent(new Event('selectionchange'));
  });
  await page.keyboard.press('ControlOrMeta+Alt+r');
  await expect(page.locator('.words-counterpart-text')).toHaveText('བོད་');
  await expect(page.getByLabel('Dictionary query', {exact: true})).toHaveValue('བོད་');
  await expect(page.locator('.words-dictionary .dictionary-entry')).toContainText(
    'Tibetan, the source language.'
  );
});
