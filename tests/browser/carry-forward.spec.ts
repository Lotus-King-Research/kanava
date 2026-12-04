import {test, expect, type Page} from '@playwright/test';
import {chooseProject} from './navigation_helpers';

// Translation memory across a source correction (#47): a localized correction keeps unchanged English with its
// provenance and offers the earlier wording where the passage or its context changed. Fixture translations are
// synthetic; nothing calls a model.
const headers = {'X-Kanava-Client': 'carry-forward-tests'};
const row = (page: Page, id: number) => page.locator(`.pair-row[data-segment="${id}"]`);
const conversation = (page: Page) => page.locator('#passage-inspector .conversation');
async function show(page: Page, id: number) {
  await row(page, id).hover(); await row(page, id).getByRole('button', {name: 'Review', exact: true}).click(); await expect(conversation(page)).toBeVisible();
}
async function sources(page: Page) {
  await page.keyboard.press('ControlOrMeta+k'); await page.keyboard.type('Sources');
  const option = page.getByRole('dialog', {name: 'Search', exact: true}).getByRole('option').first();
  await expect(option).toContainText('Sources'); await page.keyboard.press('Enter');
  await expect(page.getByRole('region', {name: 'Settings', exact: true}).getByRole('region', {name: 'Sources', exact: true})).toBeVisible();
}

test('a localized source correction keeps unchanged English with its provenance and offers the earlier wording', async ({page}) => {
  const errors: string[] = []; page.on('pageerror', error => errors.push(error.message));
  const p = await (await page.request.post('/__test/carry/project', {headers})).json();
  await page.goto('/'); await chooseProject(page, new RegExp(p.project.title));
  await expect(row(page, 1)).toContainText('Tibetan script.');

  await sources(page); await page.getByRole('button', {name: 'Edit source', exact: true}).click();
  const line = page.getByRole('textbox', {name: 'Source draft passage 3', exact: true});
  await line.fill('སེམས་ ཉིད་ཀྱི།'); await page.getByLabel('Editorial reason', {exact: true}).fill('Correct the reading of line three.');
  await expect(page.locator('.source-edit-status')).toHaveText('Source draft saved');
  await page.getByRole('button', {name: 'Finish source edit', exact: true}).click();
  await expect(page.getByRole('dialog')).toContainText('Unchanged passages keep their English');
  await page.getByRole('button', {name: 'Finish and translate', exact: true}).click();
  await expect(page.getByRole('region', {name: 'Edit source', exact: true})).toHaveCount(0);
  await expect(page.locator('#notifications .notice').filter({hasText: 'Kept the English of 2 unchanged passages; translating 3 changed or neighbouring passages.'})).toBeVisible();

  // The new edition already holds the unchanged lines; the corrected line and its neighbours wait for translation.
  const eid = await page.getByLabel('Translation edition', {exact: true}).inputValue();
  const report = await (await page.request.get(`/api/editions/${eid}/carry-forward`)).json();
  expect(report.counts).toMatchObject({carried: 2, translate: 3, kept: 0});
  expect(report.entries.map((e: {segment_id: number; outcome: string; reason: string}) => [e.segment_id, e.outcome, e.reason])).toEqual([
    [1, 'carried', 'unchanged'], [2, 'translate', 'context_changed'], [3, 'translate', 'source_edited'], [4, 'translate', 'context_changed'], [5, 'carried', 'unchanged']]);
  await expect(row(page, 1)).toContainText('Tibetan script.'); await expect(row(page, 5)).toContainText('Primordial wisdom.');
  await expect(row(page, 3)).not.toContainText('Mind itself.');

  // Provenance: where the carried wording came from, what was checked, and that Ready did not travel.
  await show(page, 1);
  await expect(conversation(page).locator('.conv-overview')).toContainText('carried the wording forward from the earlier source');
  const carried = conversation(page).locator('.conv-thread[data-state=done]').filter({hasText: 'Carried from the earlier source'});
  await expect(carried).toBeVisible(); await carried.locator('.conv-thread-head').click();
  await expect(carried).toContainText('revision 1, passage 1 of the earlier source');
  await expect(carried).toContainText('Kept one alignment group');
  const state = await (await page.request.get(`/api/editions/${eid}/segments/1`)).json();
  expect(state.head.origin).toBe('memory_reuse'); expect(state.ready).toBe(false);
  expect(state.memory.carried.revision.origin.translation_edition_id).not.toBe(eid);

  // The corrected line offers the earlier English explicitly; taking it makes a guarded working draft.
  await show(page, 3);
  const offered = conversation(page).locator('.conv-thread').filter({hasText: 'Earlier English for this passage'});
  await expect(offered).toContainText('The Tibetan of this passage was corrected');
  await expect(offered.locator('.conv-proposal')).toContainText('Mind itself.');
  await expect(offered).toContainText('It translated this earlier Tibetan:');
  await page.screenshot({path: 'test-results/carry-forward-suggestion.png'});
  await offered.getByRole('button', {name: 'Use this wording', exact: true}).click();
  await expect(row(page, 3)).toContainText('Mind itself.');
  await expect.poll(async () => (await (await page.request.get(`/api/editions/${eid}/segments/3`)).json()).draft?.origin).toBe('memory_reuse');
  expect(errors).toEqual([]);
});
