import {test, expect, type Page} from '@playwright/test';
import {chooseProject, glossaryTerms, menuCommand} from '../browser/navigation_helpers';
import {writeFile} from 'node:fs/promises';
import {cpus, totalmem, platform} from 'node:os';

/** Loading the project, the collection list and the 100,001 terms is excluded from the interaction budgets below. It
 * gets one budget: the collection list alone takes about 2.5 s on an M1 Max, past the 5 s default on CI runners (#385). */
const LOAD = 60000;
async function openPolicy(page: Page) {
  await page.goto('/');
  await chooseProject(page, /Large policy acceptance fixture/, LOAD);
  await menuCommand(page, 'Glossary');
  const menu = page.getByLabel('Glossary collection', {exact: true});
  await expect(menu.locator('option[value="scale-policy"]')).toHaveCount(1, {timeout: LOAD});
  await menu.selectOption('scale-policy');
  await glossaryTerms(page, LOAD);
  await expect(page.getByLabel('Collection name', {exact: true})).toHaveValue(
    '100,001-entry glossary fixture',
    {timeout: LOAD}
  );
}
async function findLateTerm(page: Page) {
  return page.getByLabel('Filter terms', {exact: true}).evaluate(async node => {
    const input = node as HTMLInputElement,
      started = performance.now();
    input.value = 'scale-100000';
    input.dispatchEvent(new Event('input', {bubbles: true}));
    return new Promise<number>((resolve, reject) => {
      const check = () => {
        const entries = document.querySelectorAll('.glossary-entry');
        if (entries.length === 1 && entries[0].textContent?.includes('Rendering 100000'))
          resolve(performance.now() - started);
        else if (performance.now() - started > 10000)
          reject(new Error('The last glossary term was not found.'));
        else requestAnimationFrame(check);
      };
      requestAnimationFrame(check);
    });
  });
}
test('100,001 terms retain last-entry typing, undo, reload and recovery within interaction budgets', async ({
  page,
  context
}) => {
  const fixture = await (
    await page.request.post('/__test/fixture', {headers: {'X-Kanava-Client': 'policy-scale-test'}})
  ).json();
  await openPolicy(page);
  await findLateTerm(page);
  await page.getByLabel('Filter terms', {exact: true}).fill('scale-099999');
  const search = await findLateTerm(page);
  await page.locator('.glossary-entry summary').click();
  const preferred = page.getByLabel('Preferred translation', {exact: true});
  await preferred.focus();
  await preferred.press('End');
  await preferred.evaluate(node => {
    (window as any).policyTypingSamples = [];
    node.addEventListener(
      'input',
      () => {
        const started = performance.now();
        requestAnimationFrame(() => (window as any).policyTypingSamples.push(performance.now() - started));
      },
      true
    );
  });
  for (const character of ' revised') await page.keyboard.insertText(character);
  const afterInput = performance.now();
  await expect(page.locator('.policy-save-status')).toHaveText(
    'Changes saved · apply them to use them in translation.',
    {timeout: 60000}
  );
  const saveMs = performance.now() - afterInput;
  const samples = await page.evaluate(() => (window as any).policyTypingSamples as number[]);
  await page.screenshot({path: 'test-results/policy-scale/last-term.png'});
  await openPolicy(page);
  await findLateTerm(page);
  await page.locator('.glossary-entry summary').click();
  await expect(page.getByLabel('Preferred translation', {exact: true})).toHaveValue(
    'Rendering 100000 revised'
  );
  await page.getByRole('button', {name: 'Undo change', exact: true}).click();
  await expect(page.getByLabel('Preferred translation', {exact: true})).toHaveValue('Rendering 100000');
  await expect(page.locator('.policy-save-status')).toHaveText(
    'Changes saved · apply them to use them in translation.',
    {timeout: 60000}
  );
  await context.route('**/api/policy-drafts/*', route =>
    route.request().method() === 'PUT' ? route.abort('failed') : route.continue()
  );
  await page.getByLabel('Preferred translation', {exact: true}).fill('Rendering 100000 recovered');
  await expect(page.locator('.policy-save-status')).toContainText('Draft save failed', {timeout: 60000});
  await context.unroute('**/api/policy-drafts/*');
  await openPolicy(page);
  await findLateTerm(page);
  await page.locator('.glossary-entry summary').click();
  await expect(page.getByLabel('Preferred translation', {exact: true})).toHaveValue(
    'Rendering 100000 recovered'
  );
  await page.getByRole('button', {name: 'Retry draft save', exact: true}).click();
  await expect(page.locator('.policy-save-status')).toHaveText(
    'Changes saved · apply them to use them in translation.',
    {timeout: 60000}
  );
  const editionId = await page.getByLabel('Translation edition', {exact: true}).inputValue();
  const pageOfDrafts = await (await page.request.get(`/api/editions/${editionId}/policy-drafts`)).json();
  const draft = await (
    await page.request.get(`/api/policy-drafts/${pageOfDrafts.items[0].id}`, {timeout: 60000})
  ).json();
  expect(draft.policy.entries).toHaveLength(100001);
  expect(draft.policy.entries[0].preferred).toBe('Rendering 000000');
  expect(draft.policy.entries[100000].preferred).toBe('Rendering 100000 recovered');
  const evidence = {
    fixture: {entries: fixture.entries, synthetic: true},
    machine: {cpu: cpus()[0].model, platform: platform(), memory_gb: totalmem() / 1024 ** 3},
    conditions:
      'Warm collection and input surfaces. Initial collection load, resource acquisition and durable-save completion excluded from interaction measurements.',
    literal_search_ms: search,
    typing_to_frame_ms: samples,
    durable_save_ms: saveMs,
    last_entry_reloaded: true,
    undo_reloaded: true,
    failed_save_recovered: true,
    mounted_terms: await page.locator('.glossary-entry').count()
  };
  await writeFile('test-results/policy-scale/evidence.json', JSON.stringify(evidence, null, 2) + '\n');
  expect(samples.length).toBe(8);
  expect(Math.max(...samples)).toBeLessThan(50);
  expect(search).toBeLessThan(300);
  expect(evidence.mounted_terms).toBeLessThanOrEqual(50);
});
