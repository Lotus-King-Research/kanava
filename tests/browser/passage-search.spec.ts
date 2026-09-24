import {chooseProject, showNavigation} from './navigation_helpers';
import {test, expect, type Page} from '@playwright/test';
const headers = {'X-Kanava-Client': 'passage-search-fixture'};
const ctrl = process.platform === 'darwin' ? 'Meta' : 'Control';
async function open(page: Page) {
  const p = await (await page.request.post('/__test/alignment/project', {headers})).json();
  await page.goto('/'); await chooseProject(page, new RegExp(p.project.title));
  await expect(page.getByRole('textbox', {name: 'Translation passage 1', exact: true})).toBeVisible();
  const eid = await page.getByLabel('Translation edition', {exact: true}).inputValue();
  for (const segment of [2, 4]) expect((await page.request.post(`/api/editions/${eid}/segments/${segment}/ready`, {
    headers: {...headers, 'X-Operation-Id': crypto.randomUUID()}, data: {revision: 1, acknowledge_findings: true, ready: true}})).ok()).toBeTruthy();
  return {p, eid, other: p.editions.find((e: any) => e.translation_edition_id !== eid).translation_edition_id};
}
async function rows(page: Page) {return page.locator('.editing-unit').evaluateAll(nodes => nodes.map(n => Number((n as HTMLElement).dataset.segment)));}
async function filter(page: Page, value: string) {await page.getByLabel('Passage filter', {exact: true}).selectOption(value);}

test('Ready and unresolved filters follow source order and keep edition readiness independent', async ({page}) => {
  const {other} = await open(page); await filter(page, 'ready'); await expect.poll(() => rows(page)).toEqual([2, 4]);
  await page.getByRole('button', {name: 'Next unresolved', exact: true}).click();
  await expect(page.getByText('No unresolved passages in these results.', {exact: true})).toBeVisible();
  await filter(page, 'not_ready'); await expect.poll(() => rows(page)).toEqual([1, 3]);
  await page.getByRole('button', {name: 'Next unresolved', exact: true}).click();
  await expect(page.getByRole('textbox', {name: 'Translation passage 3', exact: true})).toBeFocused();
  await page.getByRole('button', {name: 'Previous unresolved', exact: true}).click();
  await expect(page.getByRole('textbox', {name: 'Translation passage 1', exact: true})).toBeFocused();
  await page.getByLabel('Translation edition', {exact: true}).selectOption(other);
  await expect.poll(() => rows(page)).toEqual([1, 2, 3, 4]);
  await page.getByRole('button', {name: 'Next unresolved', exact: true}).click();
  await expect(page.getByRole('textbox', {name: 'Translation passage 2', exact: true})).toBeFocused();
  await page.screenshot({path: 'test-results/passage-filters.png'});
});

test('annotation search is literal, preserves source identity, and survives reload', async ({page}) => {
  const {p, eid} = await open(page);
  expect((await page.request.put(`/api/projects/${p.project.project_id}/annotations/fixture-${eid}`, {headers, data: {
    operation_id: crypto.randomUUID(), expected_revision: 0, annotation: {type: 'research', body: '[.*] An exact research note.',
      text_version_id: p.source_edition.active_text_version_id, translation_edition_id: eid, segment_id: 3}}})).ok()).toBeTruthy();
  await page.getByLabel('Search scope', {exact: true}).selectOption('annotations');
  await page.getByLabel('Search text', {exact: true}).fill('[.*]'); await page.getByLabel('Search text', {exact: true}).press('Tab');
  await expect.poll(() => rows(page)).toEqual([3]);
  await page.reload(); await expect(page.getByLabel('Search text', {exact: true})).toHaveValue('[.*]');
  await expect(page.getByLabel('Search scope', {exact: true})).toHaveValue('annotations'); await expect.poll(() => rows(page)).toEqual([3]);
  await page.getByLabel('Search scope', {exact: true}).selectOption('target'); await expect(page.getByText('No matching passages.', {exact: true})).toBeVisible();
  await page.getByLabel('Search text', {exact: true}).fill('Tibetan'); await page.getByLabel('Search text', {exact: true}).press('Tab');
  await expect.poll(() => rows(page)).toEqual([1, 2, 3, 4]);
});

test('unresolved shortcuts flush typing, respect composition and leave drafts recoverable', async ({page}) => {
  const {eid} = await open(page); const first = page.getByRole('textbox', {name: 'Translation passage 1', exact: true});
  await first.fill('A draft before moving.'); await first.press(`${ctrl}+Alt+ArrowDown`);
  const third = page.getByRole('textbox', {name: 'Translation passage 3', exact: true}); await expect(third).toBeFocused();
  const saved = await (await page.request.get(`/api/editions/${eid}/segments/1`)).json(); expect(saved.draft.text).toBe('A draft before moving.');
  await third.dispatchEvent('compositionstart'); await third.press(`${ctrl}+Alt+ArrowUp`); await expect(third).toBeFocused();
  await third.dispatchEvent('compositionend', {data: ''}); await third.press(`${ctrl}+Alt+ArrowUp`); await expect(first).toBeFocused();
  await filter(page, 'alignment'); await expect.poll(() => rows(page)).toEqual([1]);
  await expect(first).toHaveText('A draft before moving.');
});

test('a delayed unresolved response cannot navigate a different edition', async ({page}) => {
  const {eid, other} = await open(page);
  let release!: () => void; const held = new Promise<void>(resolve => {release = resolve;});
  let received!: () => void; const sent = new Promise<void>(resolve => {received = resolve;});
  await page.route(`**/editions/${eid}/unresolved?**`, async route => {const response = await route.fetch(); received(); await held; await route.fulfill({response});});
  await page.getByRole('button', {name: 'Next unresolved', exact: true}).click(); await sent;
  await page.getByLabel('Translation edition', {exact: true}).selectOption(other);
  const first = page.getByRole('textbox', {name: 'Translation passage 1', exact: true}); await first.fill('Another edition remains here.');
  await expect(page.locator('[data-segment="1"] .save-status')).toHaveAttribute('data-activity','saved'); release();
  await page.getByRole('button', {name: 'Processing', exact: true}).click();
  await expect(first).toHaveText('Another edition remains here.'); await expect(page.locator('[data-segment="1"]')).toHaveClass(/active/);
});


test('refresh rechecks the current filter after an explicit Ready decision', async ({page}) => {
  await open(page);await filter(page,'not_ready');await expect.poll(()=>rows(page)).toEqual([1,3]);
  await page.locator('[data-segment="1"]').hover();await page.locator('[data-segment="1"]').getByRole('button',{name:'Mark Ready',exact:true}).click();
  await expect(page.getByText('Passage marked Ready.',{exact:true})).toBeVisible();
  await showNavigation(page);await showNavigation(page);await page.getByRole('button',{name:'Refresh text',exact:true}).click();await expect.poll(()=>rows(page)).toEqual([3]);
  await page.getByRole('button',{name:'Reader',exact:true}).click();
  await expect(page.locator('.reading-unit')).toHaveCount(1);await expect(page.locator('.reading-unit')).toHaveAttribute('data-segment','3');
});


test('initial translation uncertainty is visible in findings and the Ready acknowledgement',async({page})=>{
  const p=await(await page.request.post('/__test/search/uncertain',{headers})).json();await page.goto('/');
  await chooseProject(page, new RegExp(p.project.title));await filter(page,'ai_findings');
  await expect.poll(()=>rows(page)).toEqual([1]);await page.locator('[data-segment="1"] .passage-mark[data-mark=finding]').click();
  await expect(page.getByRole('tab',{name:/^Review/})).toHaveAttribute('aria-selected','true');await expect(page.locator('.translation-uncertainty')).toContainText('Retained source uncertainty from the initial translation fixture.');
  await page.locator('[data-segment="1"]').hover();await page.locator('[data-segment="1"]').getByRole('button',{name:'Mark Ready',exact:true}).click();
  const dialog=page.getByRole('dialog',{name:'Review remaining findings',exact:true});await expect(dialog).toContainText('Retained source uncertainty from the initial translation fixture.');
  await dialog.getByRole('button',{name:'Mark Ready with acknowledgement',exact:true}).click();
  await expect(page.locator('[data-segment="1"]')).toHaveAttribute('data-ready','true');
});
