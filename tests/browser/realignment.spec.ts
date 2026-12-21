import {chooseProject, menuCommand} from './navigation_helpers';
import {test, expect, type Page} from '@playwright/test';
const ctrl = process.platform === 'darwin' ? 'Meta' : 'Control',
  headers = {'X-Kanava-Client': 'realignment-tests'};
async function open(page: Page) {
  const result = await page.request.post('/__test/alignment/project', {headers});
  expect(result.ok()).toBeTruthy();
  const project = await result.json();
  await page.goto('/');
  await chooseProject(page, new RegExp(project.project.title));
  await expect(page.getByRole('textbox', {name: 'Translation passage 1', exact: true})).toBeVisible();
  return page.getByLabel('Translation edition', {exact: true}).inputValue();
}
async function proposals(page: Page, eid: string) {
  return (await page.request.get(`/api/editions/${eid}/segments/1/alignment-proposals`)).json();
}
async function edit(page: Page) {
  const target = page.getByRole('textbox', {name: 'Translation passage 1', exact: true});
  await target.fill('An edited translation.');
  await expect(page.locator('[data-segment="1"] .save-status')).toHaveAttribute('data-activity', 'saved');
  await page.locator('[data-segment="1"]').hover();
  await page.locator('[data-segment="1"]').getByRole('button', {name: 'Alignment', exact: true}).click();
  return target;
}

test('automatic mapping proposals preserve the exact text, require acceptance, and support undo', async ({
  page
}) => {
  const eid = await open(page);
  const target = await edit(page);
  let items = await proposals(page, eid);
  expect(items[0].automatic).toBe(true);
  await expect(page.getByRole('button', {name: 'Pause alignment', exact: true})).toBeVisible();
  expect(
    (await page.request.post(`/__test/alignment/complete/${items[0].request_id}`, {headers})).ok()
  ).toBeTruthy();
  await expect(page.getByRole('button', {name: 'Accept alignment', exact: true})).toBeVisible();
  await expect(target).toHaveText('An edited translation.');
  let state = await (await page.request.get(`/api/editions/${eid}/segments/1`)).json();
  expect(state.draft.alignment).toBeNull();
  expect(state.head.revision).toBe(1);
  await expect(page.getByText('Human semantic review remains required.', {exact: true})).toBeVisible();
  await page.screenshot({path: 'test-results/mapping-proposal.png'});
  await page.getByRole('button', {name: 'Accept alignment', exact: true}).click();
  await expect(page.locator('[data-segment="1"] .save-status')).toHaveAttribute('data-aligned', 'true');
  state = await (await page.request.get(`/api/editions/${eid}/segments/1`)).json();
  expect(state.draft.alignment_valid).toBe(true);
  expect(state.head.revision).toBe(1);
  expect(state.ready).toBe(false);
  await target.press(`${ctrl}+z`);
  await expect(page.locator('[data-segment="1"] .save-status')).toHaveAttribute('data-activity', 'saved');
  state = await (await page.request.get(`/api/editions/${eid}/segments/1`)).json();
  expect(state.draft.alignment).toBeNull();
  expect(state.draft.text).toBe('An edited translation.');
  items = await proposals(page, eid);
  expect(items.some((i: any) => i.state === 'accepted')).toBe(true);
});

test('a stale mapping cannot be accepted and decline preserves intervening text', async ({page}) => {
  const eid = await open(page);
  const target = await edit(page);
  const item = (await proposals(page, eid))[0];
  await target.fill('A subsequent translation.');
  await expect(page.locator('[data-segment="1"] .save-status')).toHaveAttribute('data-activity', 'saved');
  expect(
    (await page.request.post(`/__test/alignment/complete/${item.request_id}`, {headers})).ok()
  ).toBeTruthy();
  const toggle = page.locator('[data-segment="1"]').getByRole('button', {name: 'Alignment', exact: true});
  if ((await toggle.getAttribute('aria-pressed')) === 'true') await toggle.click();
  await page.locator('[data-segment="1"]').hover();
  await toggle.click();
  const card = page.locator(`[data-request-id="${item.request_id}"]`);
  await expect(card.getByText('conflicted', {exact: true})).toBeVisible();
  await expect(card.getByRole('button', {name: 'Accept alignment', exact: true})).toHaveCount(0);
  await card.getByRole('button', {name: 'Decline alignment', exact: true}).click();
  await expect(card.getByText('declined', {exact: true})).toBeVisible();
  await expect(target).toHaveText('A subsequent translation.');
});

test('mapping completion keeps the active caret and pause, retry and cancellation remain visible', async ({
  page
}) => {
  const eid = await open(page);
  const target = await edit(page);
  const item = (await proposals(page, eid))[0];
  await page.getByRole('button', {name: 'Pause alignment', exact: true}).click();
  await expect(page.getByRole('button', {name: 'Retry alignment', exact: true})).toBeVisible();
  await page.getByRole('button', {name: 'Retry alignment', exact: true}).click();
  await expect(page.getByRole('button', {name: 'Cancel alignment', exact: true})).toBeVisible();
  await page.getByRole('button', {name: 'Cancel alignment', exact: true}).click();
  await expect(page.getByText('cancelled', {exact: true})).toBeVisible();
  await page.getByRole('button', {name: 'Retry alignment', exact: true}).click();
  await target.focus();
  await target.press('End');
  const caret = await target.evaluate(node => ({
    text: node.textContent,
    offset: getSelection()?.anchorOffset
  }));
  expect(
    (await page.request.post(`/__test/alignment/complete/${item.request_id}`, {headers})).ok()
  ).toBeTruthy();
  await expect(page.getByRole('button', {name: 'Accept alignment', exact: true})).toBeVisible();
  await expect(target).toBeFocused();
  expect(
    await target.evaluate(node => ({text: node.textContent, offset: getSelection()?.anchorOffset}))
  ).toEqual(caret);
});

test('a manually accepted revision is reviewed when asked, and the review shows in Processing', async ({
  page
}) => {
  const eid = await open(page);
  await page.locator('[data-segment="1"]').hover();
  await page.locator('[data-segment="1"]').getByRole('button', {name: 'Alignment', exact: true}).click();
  await page.getByRole('button', {name: 'Accept revision', exact: true}).click();
  await expect(page.getByText('Revision accepted.', {exact: true})).toBeVisible();
  // A person's own change starts no review; the passage's foot asks for one.
  const jobs = async () =>
    (await (await page.request.get(`/api/editions/${eid}/segments/1`)).json()).review_request;
  expect(await jobs()).toBe('available');
  const ask = page
    .locator('#passage-inspector .inspector-footer')
    .getByRole('button', {name: 'Ask for a review', exact: true});
  await ask.click();
  await expect(ask).toHaveCount(0);
  expect(await jobs()).toBe('waiting');
  await menuCommand(page, 'Processing');
  const review = page
    .locator('.run-card[data-state="queued"]')
    .filter({has: page.locator('.run-kind').getByText('Review', {exact: true})});
  await expect(review).toBeVisible();
  await expect(review.getByRole('button', {name: 'Pause', exact: true})).toBeVisible();
  const state = await (await page.request.get(`/api/editions/${eid}/segments/1`)).json();
  expect(state.head.revision).toBe(2);
  expect(state.ready).toBe(false);
});
