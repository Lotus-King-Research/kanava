import {chooseProject} from './navigation_helpers';
import {test, expect, type Page} from '@playwright/test';
const headers = {'X-Kanava-Client': 'word-adoption-fixture'};
const ctrl = process.platform === 'darwin' ? 'Meta' : 'Control';
async function open(page: Page) {
  const project = await (await page.request.post('/__test/alignment/project', {headers})).json();
  await page.goto('/');
  await chooseProject(page, new RegExp(project.project.title));
  await expect(page.getByRole('textbox', {name: 'Translation passage 1', exact: true})).toBeVisible();
  const eid = await page.getByLabel('Translation edition', {exact: true}).inputValue();
  const other = project.editions.find((e: any) => e.translation_edition_id !== eid).translation_edition_id;
  return {eid, other};
}
async function state(page: Page, eid: string) {
  return (await page.request.get(`/api/editions/${eid}/segments/1`)).json();
}
async function correct(page: Page, eid: string, boundaries = [2, 4, 5, 8]) {
  const s = await state(page, eid);
  const response = await page.request.post(`/api/editions/${eid}/segments/1/source-tokens`, {
    headers,
    data: {
      operation_id: crypto.randomUUID(),
      client_id: 'fixture',
      expected_sequence: s.draft?.sequence ?? 0,
      expected_parent_revision: s.head.revision,
      expected_source_snapshot_id: s.source_tokens.token_snapshot_id,
      expected_preference_version: s.source_token_preference_version,
      boundaries,
      reason: 'Synthetic correction in another edition'
    }
  });
  expect(response.ok()).toBeTruthy();
  return response.json();
}
const alignment = (page: Page) =>
  page.locator('[data-segment="1"]').getByRole('button', {name: 'Alignment', exact: true});
const openAlignment = async (page: Page) => {
  await page.locator('[data-segment="1"]').hover();
  await alignment(page).click();
};

test('compare and adopt another edition’s grouping, then undo without changing text or history', async ({
  page
}) => {
  const {eid, other} = await open(page);
  const before = await state(page, eid);
  const changed = await correct(page, other);
  await openAlignment(page);
  await page.getByText('Compare word groupings', {exact: true}).click();
  await expect(page.locator('.word-grouping')).toHaveCount(2);
  for (const line of await page.locator('.word-grouping').all())
    await expect(line).toHaveText(before.segment.source_text);
  await page.screenshot({path: 'test-results/word-adoption.png'});
  await page.getByRole('button', {name: 'Adopt preferred grouping', exact: true}).click();
  await expect(page.locator('.word-adoption')).toHaveCount(0);
  const after = await state(page, eid);
  expect(after.head).toEqual(before.head);
  expect(after.draft.text).toBe(before.head.target_text);
  expect(after.draft.alignment).toBeNull();
  expect(after.source_tokens).toEqual(changed.source_tokens);
  await expect(page.locator('.mapping-proposals').getByText('queued', {exact: true})).toBeVisible();
  const target = page.getByRole('textbox', {name: 'Translation passage 1', exact: true});
  await target.press(`${ctrl}+z`);
  await expect(page.locator('[data-segment="1"] .save-status')).toHaveAttribute('data-activity', 'saved');
  const undone = await state(page, eid);
  expect(undone.source_tokens).toEqual(before.source_tokens);
  expect(undone.draft.alignment).toEqual(before.head.alignment);
  expect(undone.head).toEqual(before.head);
  await page.reload();
  await openAlignment(page);
  await expect(page.locator('.word-adoption')).toBeVisible();
});

test('a changed preferred grouping rejects the displayed comparison', async ({page}) => {
  const {eid, other} = await open(page);
  const before = await state(page, eid);
  await correct(page, other);
  await openAlignment(page);
  await correct(page, other, [1, 4, 5, 8]);
  await page.getByRole('button', {name: 'Adopt preferred grouping', exact: true}).click();
  await expect(
    page.getByText('The preferred word grouping changed. Reopen Alignment to compare it again.', {
      exact: true
    })
  ).toBeVisible();
  const after = await state(page, eid);
  expect(after.head).toEqual(before.head);
  expect(after.draft).toBeNull();
  if ((await alignment(page).getAttribute('aria-pressed')) === 'true') await openAlignment(page);
  await openAlignment(page);
  await page.getByRole('button', {name: 'Adopt preferred grouping', exact: true}).click();
  await expect(page.locator('.word-adoption')).toHaveCount(0);
  expect((await state(page, eid)).source_tokens.tokens[0].end).toBe(1);
});

test('a delayed adoption response cannot overwrite the edition switched to', async ({page}) => {
  const {eid, other} = await open(page);
  await correct(page, other);
  await openAlignment(page);
  let release!: () => void;
  const held = new Promise<void>(resolve => {
    release = resolve;
  });
  let received!: () => void;
  const sent = new Promise<void>(resolve => {
    received = resolve;
  });
  await page.route(`**/editions/${eid}/segments/1/source-tokens/adopt`, async route => {
    const response = await route.fetch();
    received();
    await held;
    await route.fulfill({response});
  });
  await page.getByRole('button', {name: 'Adopt preferred grouping', exact: true}).click();
  await sent;
  await page.getByLabel('Translation edition', {exact: true}).selectOption(other);
  const target = page.getByRole('textbox', {name: 'Translation passage 1', exact: true});
  await target.fill('The other edition keeps its own words.');
  await expect(page.locator('[data-segment="1"] .save-status')).toHaveAttribute('data-activity', 'saved');
  release();
  await expect(
    page.getByText('Word grouping adopted. Review the proposed alignment before saving a revision.', {
      exact: true
    })
  ).toBeVisible();
  await expect(target).toHaveText('The other edition keeps its own words.');
  expect((await state(page, eid)).draft.text).toBe('Tibetan text.');
});
