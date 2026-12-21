import {
  collectionSettings,
  glossaryAdvanced,
  glossaryTerms,
  menuCommand,
  openGuidelines
} from './navigation_helpers';
import {chooseProject} from './navigation_helpers';
import {test, expect, type Page} from '@playwright/test';
const headers = {'X-Kanava-Client': 'policy-import-fixture'};
async function open(page: Page) {
  const p = await (await page.request.post('/__test/alignment/project', {headers})).json();
  await page.goto('/');
  await chooseProject(page, new RegExp(p.project.title));
  await menuCommand(page, 'Glossary');
  await glossaryAdvanced(page);
  // The Glossary's one Import collection, in Advanced › Collection management.
  await page.locator('.glossary-pane').getByRole('button', {name: 'Import collection', exact: true}).click();
  return {p, modal: page.getByRole('dialog', {name: 'Import glossary or guidelines', exact: true})};
}
async function map(page: Page, raw: string) {
  await page.getByLabel('Paste glossary data', {exact: true}).fill(raw);
  await page.getByRole('button', {name: 'Inspect input', exact: true}).click();
  await page.getByLabel('Map Tibetan term', {exact: true}).selectOption('Tibetan');
  await page.getByLabel('Map Preferred translation', {exact: true}).selectOption('English');
}

test('UTF-8 file import previews explicit mapping and retains multiline references and the original bytes', async ({
  page
}) => {
  const {p, modal} = await open(page);
  const original = '\uFEFFTibetan,English,Quote\r\nབོད་,Tibetan,"First line\r\nSecond é 😀"\r\n';
  await page
    .getByLabel('Glossary file', {exact: true})
    .setInputFiles({name: 'terms.csv', mimeType: 'text/csv', buffer: Buffer.from(original)});
  await expect(page.getByLabel('Paste glossary data', {exact: true})).toHaveValue(/Second é 😀/);
  const inspected = page.waitForResponse(
    r => r.url().endsWith('/policy-imports/sources') && r.request().method() === 'POST'
  );
  await page.getByRole('button', {name: 'Inspect input', exact: true}).click();
  const document = await (await inspected).json();
  await page.getByLabel('Map Tibetan term', {exact: true}).selectOption('Tibetan');
  await page.getByLabel('Map Preferred translation', {exact: true}).selectOption('English');
  await page.getByText('Additional fields', {exact: true}).click();
  await page.getByLabel('Map Referenced passage', {exact: true}).selectOption('Quote');
  await page.getByLabel('Imported collection name', {exact: true}).fill('Imported reference terms');
  await page.getByRole('button', {name: 'Preview import', exact: true}).click();
  await expect(modal).toContainText('1 entries to import, 0 identical entries skipped. 0 invalid rows');
  await page.screenshot({path: 'test-results/glossary-import.png'});
  await page.getByRole('button', {name: 'Accept import', exact: true}).click();
  await expect(modal).toHaveCount(0);
  const collection = (await (await page.request.get('/api/policies')).json()).find(
    (c: any) => c.scope_id === p.project.project_id && c.name === 'Imported reference terms'
  );
  expect(collection.entries[0].references[0].passage).toBe('First line\r\nSecond é 😀');
  const raw = await page.request.get(`/api/artifacts/${document.original_text_ref}`);
  expect(await raw.body()).toEqual(Buffer.from(original));
  const jobs = await (await page.request.get(`/api/projects/${p.project.project_id}/jobs`)).json();
  expect(jobs.filter((job: any) => job.kind === 'review' && job.state === 'queued')).toHaveLength(8);
});

test('duplicates and contradictions require an acknowledged preview and do not silently rewrite terms', async ({
  page
}) => {
  const {p, modal} = await open(page);
  await map(page, 'Tibetan,English\nབོད་,Tibetan\nབོད་,Tibet');
  await page.getByRole('button', {name: 'Preview import', exact: true}).click();
  await expect(modal).toContainText('1 duplicate terms');
  await expect(page.getByRole('button', {name: 'Accept import', exact: true})).toBeDisabled();
  await page.getByLabel('I reviewed the duplicate and conflict report', {exact: true}).check();
  await page.getByRole('button', {name: 'Accept import', exact: true}).click();
  await expect(modal).toHaveCount(0);
  const collections = await (await page.request.get('/api/policies')).json();
  const collection = collections.find((c: any) => c.scope_id === p.project.project_id);
  // The Glossary shows the imported collection; its settings list the conflicts.
  expect(collection.entries.map((e: any) => e.preferred)).toEqual(['Tibetan', 'Tibet']);
  await collectionSettings(page);
  await expect(page.locator('.policy-conflicts')).toContainText('mandatory renderings disagree');
});

test('changed mapping invalidates its preview and a changed library rejects stale acceptance', async ({
  page
}) => {
  const {p, modal} = await open(page);
  await map(page, 'Tibetan,English,Alternate\nབོད་,Tibetan,Tibet');
  await page.getByRole('button', {name: 'Preview import', exact: true}).click();
  await expect(page.getByRole('button', {name: 'Accept import', exact: true})).toBeEnabled();
  await page.getByLabel('Map Preferred translation', {exact: true}).selectOption('Alternate');
  await expect(page.getByRole('button', {name: 'Accept import', exact: true})).toHaveCount(0);
  await page.getByRole('button', {name: 'Preview import', exact: true}).click();
  await expect(modal).toContainText('→ Tibet');
  await page.request.put(`/api/projects/${p.project.project_id}/shared-policies`, {
    headers: {...headers, 'X-Operation-Id': crypto.randomUUID()},
    data: {expected_version: 0, collection_ids: []}
  });
  await page.getByRole('button', {name: 'Accept import', exact: true}).click();
  await expect(
    page.getByText('Collections or their use changed after this preview. Preview the import again.', {
      exact: true
    })
  ).toBeVisible();
  await page.getByRole('button', {name: 'Preview import', exact: true}).click();
  await page.getByRole('button', {name: 'Accept import', exact: true}).click();
  await expect(modal).toHaveCount(0);
});

test('reworded guidelines leave reviews as they are and start a review only when one is asked for', async ({
  page
}) => {
  const {p, modal} = await open(page);
  await modal.getByRole('button', {name: 'Close', exact: true}).click();
  const eid = await page.getByLabel('Translation edition', {exact: true}).inputValue();
  await page.request.post(`/__test/review/${eid}/1`, {headers});
  await openGuidelines(page);
  await page.getByLabel('Applies to', {exact: true}).selectOption('edition');
  await page
    .getByRole('textbox', {name: 'Style and voice', exact: true})
    .fill('Use short, direct sentences.');
  await page.getByRole('button', {name: 'Apply changes', exact: true}).click();
  await expect(page.locator('.policy-save-status')).toHaveText('Saved revision 1');
  const reviews = async () =>
    (await (await page.request.get(`/api/projects/${p.project.project_id}/jobs`)).json()).filter(
      (job: any) => job.kind === 'review'
    );
  // Guideline text starts no review of its own: it would review every passage of every project that uses it.
  expect(await reviews()).toHaveLength(0);
  // Back in the text nothing is out of date: Contents has no line about earlier instructions, and the passage's review
  // and its History say nothing about them either.
  await page.getByRole('button', {name: 'Close Guidelines', exact: true}).click();
  await expect(page.locator('.outline-rail .rail-earlier-text')).toHaveCount(0);
  await page.locator('[data-segment="1"]').hover();
  await page.locator('[data-segment="1"]').getByRole('button', {name: 'Alignment', exact: true}).click();
  await page.getByRole('tab', {name: /^Review/}).click();
  const conversation = page.locator('#passage-inspector .conversation');
  await expect(conversation).toContainText('Review the proposed wording in this retained fixture.');
  await expect(conversation).not.toContainText('before the');
  await expect(conversation).not.toContainText('earlier glossary');
  await page.getByRole('tab', {name: /^History/}).click();
  await expect(page.locator('#translation-versions')).toBeVisible();
  await expect(page.locator('#translation-versions')).not.toContainText('Reviewed before');
  await expect(page.getByRole('textbox', {name: 'Translation passage 1', exact: true})).toHaveText(
    'Tibetan text.'
  );
  const state = await (await page.request.get(`/api/editions/${eid}/segments/1`)).json();
  expect(state.reviews.at(-1).policy_outdated).toBe(false);
  expect(state.reviews.at(-1).policy_reworded).toBe(true);
  expect(state.policy.outdated).toBe(false);
  expect(state.draft).toBeNull();
  // The passage asks for its own review under the new text, and the palette's Review again for the rest.
  await page.getByRole('tab', {name: /^Review/}).click();
  const ask = page
    .locator('#passage-inspector .inspector-footer')
    .getByRole('button', {name: 'Ask for a review', exact: true});
  await ask.click();
  await expect(ask).toHaveCount(0);
  expect((await reviews()).map((job: any) => job.state)).toEqual(['queued']);
  await page.keyboard.press('ControlOrMeta+k');
  const search = page.getByRole('dialog', {name: 'Search', exact: true});
  await expect(search).toBeVisible();
  await page.keyboard.type('Review again');
  await expect(search.getByRole('option').first()).toContainText('Review again');
  await page.keyboard.press('Enter');
  await expect(search).toBeHidden();
  await expect.poll(async () => (await reviews()).length).toBe(4);
});

test('large imported collections page every term and retain edits beyond the first page', async ({page}) => {
  const {p, modal} = await open(page);
  const raw =
    'headword,preferred\n' + Array.from({length: 126}, (_, i) => `བོད་ ${i},Tibetan ${i}`).join('\n');
  await page.getByLabel('Paste glossary data', {exact: true}).fill(raw);
  await page.getByRole('button', {name: 'Inspect input', exact: true}).click();
  await page.getByRole('button', {name: 'Preview import', exact: true}).click();
  await expect(modal).toContainText('126 entries to import');
  await page.getByRole('button', {name: 'Accept import', exact: true}).click();
  await expect(modal).toHaveCount(0);
  await glossaryTerms(page);
  await expect(page.locator('.glossary-entries .glossary-entry')).toHaveCount(50);
  await page.getByRole('button', {name: 'Next terms', exact: true}).click();
  await page.getByRole('button', {name: 'Next terms', exact: true}).click();
  await expect(page.locator('.glossary-entries .glossary-entry')).toHaveCount(26);
  await page.locator('.glossary-entry').last().locator('summary').click();
  await page
    .locator('.glossary-entry')
    .last()
    .getByLabel('Preferred translation', {exact: true})
    .fill('Final retained term');
  await page.getByRole('button', {name: 'Apply changes', exact: true}).click();
  await expect(page.locator('.policy-save-status')).toHaveText('Saved revision 2');
  await page.getByLabel('Filter terms', {exact: true}).fill('Final retained term');
  await expect(page.locator('.glossary-entries .glossary-entry')).toHaveCount(1);
  const policy = (await (await page.request.get('/api/policies')).json()).find(
    (c: any) => c.scope_id === p.project.project_id
  );
  expect(policy.entries).toHaveLength(126);
  expect(policy.entries[0].preferred).toBe('Tibetan 0');
  expect(policy.entries[125].preferred).toBe('Final retained term');
});

test('a delayed replacement preview cannot accept the previous import snapshot', async ({page}) => {
  const {p, modal} = await open(page);
  await map(page, 'Tibetan,English\nབོད་,Tibetan');
  await page.getByRole('button', {name: 'Preview import', exact: true}).click();
  await expect(modal.getByRole('button', {name: 'Accept import', exact: true})).toBeEnabled();
  const oldReport = await modal
    .getByRole('link', {name: 'Download complete import report'})
    .getAttribute('href');
  let release!: () => void, observed!: () => void;
  const held = new Promise<void>(resolve => {
    release = resolve;
  });
  const started = new Promise<void>(resolve => {
    observed = resolve;
  });
  await page.route('**/api/policy-imports/previews', async route => {
    if (route.request().method() !== 'POST') return route.continue();
    observed();
    await held;
    await route.continue();
  });
  await page.getByRole('button', {name: 'Preview import', exact: true}).click();
  await started;
  await expect(modal.getByRole('button', {name: 'Accept import', exact: true})).toHaveCount(0);
  await expect(modal).toContainText('Generating import preview');
  release();
  await expect(modal.getByRole('button', {name: 'Accept import', exact: true})).toBeEnabled();
  await expect(modal.getByRole('link', {name: 'Download complete import report'})).not.toHaveAttribute(
    'href',
    oldReport!
  );
  await modal.getByRole('button', {name: 'Accept import', exact: true}).click();
  await expect(modal).toHaveCount(0);
  const collections = await (await page.request.get('/api/policies')).json();
  const own = collections.filter((policy: any) => policy.scope_id === p.project.project_id);
  expect(own).toHaveLength(1);
  expect(own[0].entries).toHaveLength(1);
  expect(own[0].revision).toBe(1);
});
