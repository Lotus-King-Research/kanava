import {chooseProject} from './navigation_helpers';
import {test, expect, type Page} from '@playwright/test';
const headers = {'X-Kanava-Client': 'review-refresh-fixture'};
async function open(page: Page) {
  const project = await (await page.request.post('/__test/alignment/project', {headers})).json();
  await page.goto('/'); await chooseProject(page, new RegExp(project.project.title));
  const eid = await page.getByLabel('Translation edition', {exact: true}).inputValue();
  await page.locator('[data-segment="1"]').hover();await page.locator('[data-segment="1"]').getByRole('button', {name: 'Alignment', exact: true}).click();
  return {eid, other: project.editions.find((e: any) => e.translation_edition_id !== eid).translation_edition_id};
}
async function review(page: Page, eid: string) {expect((await page.request.post(`/__test/review/${eid}/1`, {headers})).ok()).toBeTruthy();}

test('review completion refreshes suggestions without disturbing mapping controls or the editor caret', async ({page}) => {
  const {eid} = await open(page); await page.locator('.token-bank .token').first().click();
  await page.getByLabel('Explanation', {exact: true}).fill('My relationship explanation');
  const target = page.getByRole('textbox', {name: 'Translation passage 1', exact: true}); await target.focus(); await target.press('End');
  const before = await target.evaluate(node => ({text: node.textContent, offset: getSelection()?.anchorOffset}));
  // A review arriving while Words is open leaves the mapping controls and the caret alone.
  await review(page, eid); await page.waitForTimeout(2500);
  await expect(page.getByLabel('Explanation', {exact: true})).toHaveValue('My relationship explanation');
  await expect(page.locator('.token-bank .token').first()).toHaveAttribute('aria-pressed', 'true'); await expect(target).toBeFocused();
  expect(await target.evaluate(node => ({text: node.textContent, offset: getSelection()?.anchorOffset}))).toEqual(before);
  // The Review tab shows it, and its count follows.
  await page.getByRole('tab', {name: /^Review/}).click(); await expect(page.locator('.review-result')).toContainText('AI review · changes requested');
  await expect(page.locator('.suggestion')).toContainText('Written Tibetan'); await expect(page.getByRole('tab', {name: /^Review/})).toContainText(/\d/);
  await page.locator('.review-findings').scrollIntoViewIfNeeded(); await page.screenshot({path: 'test-results/review-refresh.png'});
  await page.locator('.suggestion').getByRole('button', {name: 'Accept', exact: true}).click();
  await expect(target).toHaveText('Written Tibetan text.');
  const state = await (await page.request.get(`/api/editions/${eid}/segments/1`)).json();
  expect(state.head.revision).toBe(1); expect(state.ready).toBe(false); expect(state.draft.origin).toBe('accepted_suggestion');
});

test('a late suggestion response cannot replace text in another edition', async ({page}) => {
  const {eid, other} = await open(page); await review(page, eid); await page.getByRole('tab', {name: /^Review/}).click();
  await expect(page.locator('.suggestion')).toBeVisible();
  let release!: () => void; const held = new Promise<void>(resolve => {release = resolve;});
  let received!: () => void; const sent = new Promise<void>(resolve => {received = resolve;});
  await page.route('**/proposals/decide', async route => {const response = await route.fetch(); received(); await held; await route.fulfill({response});});
  await page.locator('.suggestion').getByRole('button', {name: 'Accept', exact: true}).click(); await sent;
  await page.getByLabel('Translation edition', {exact: true}).selectOption(other);
  await expect(page.locator('.suggestion')).toHaveCount(0);
  const target = page.getByRole('textbox', {name: 'Translation passage 1', exact: true}); await target.fill('Independent edition text.');
  await expect(page.locator('[data-segment="1"] .save-status')).toHaveAttribute('data-activity','saved'); release();
  await page.getByRole('button', {name: 'Processing', exact: true}).click(); await expect(page.getByRole('dialog', {name: 'Processing'})).toBeVisible();
  await expect(target).toHaveText('Independent edition text.');
  const origin = await (await page.request.get(`/api/editions/${eid}/segments/1`)).json();
  expect(origin.draft.text).toBe('Written Tibetan text.');
});
