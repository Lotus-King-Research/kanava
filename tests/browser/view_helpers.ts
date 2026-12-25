import {expect, type Page} from '@playwright/test';

// A project's view now belongs to the portable library, not only its browser.
// Shared fixtures may legitimately reopen in the view left by an earlier test.
export async function selectView(page: Page, view: 'editor' | 'reader') {
  // The bar's modes: Translate is the editor, Read the Reader.
  const control = page
    .locator('.bar-modes')
    .getByRole('button', {name: view === 'reader' ? 'Read' : 'Translate', exact: true});
  await expect(control).toBeVisible();
  if ((await control.getAttribute('aria-current')) !== 'page') await control.click();
  await expect(control).toHaveAttribute('aria-current', 'page');
  await expect(
    page.locator(
      view === 'reader'
        ? '.text-scroll.continuous-reader[data-mounted="true"]'
        : '.text-scroll.continuous-editor[data-mounted="true"]'
    )
  ).toBeVisible();
}
/** Publish, the third mode: the bar marks it current and its view takes the text area. Returns the Publish view. */
export async function openPublish(page: Page) {
  const control = page.locator('.bar-modes').getByRole('button', {name: 'Publish', exact: true});
  if ((await control.getAttribute('aria-current')) !== 'page') await control.click();
  await expect(control).toHaveAttribute('aria-current', 'page');
  const view = page.getByRole('region', {name: 'Publish', exact: true});
  await expect(view).toBeVisible();
  return view;
}
/** Publish keeps typography for the person, in every project of the library these tests share: puts it back as it was. */
export async function restoreHouse(page: Page) {
  const house = (await (await page.request.get('/api/appearance/context')).json()).layers.house;
  if (!Object.keys(house.data.values).length) return;
  const restored = await page.request.put('/api/appearance/preferences', {
    headers: {'X-Kanava-Client': 'browser-fixture'},
    data: {
      project_id: null,
      layer: 'house',
      expected_version: house.version,
      data: {...house.data, values: {}}
    }
  });
  expect(restored.ok()).toBeTruthy();
}
/** A passage's Review tab, opened from its row: the note tool opens the inspector on Options, and Review is beside it. */
export async function showReview(page: Page, id = 1) {
  const row = page.locator(`.pair-row[data-segment="${id}"]`),
    review = page.locator('#passage-inspector').getByRole('tab', {name: /^Review/});
  await row.hover();
  await row.getByRole('button', {name: 'Options', exact: true}).click();
  await expect(page.locator('#passage-inspector .inspector-header .pane-title')).toHaveText(`Passage ${id}`);
  await expect(page.locator('#passage-inspector').getByRole('tab', {name: /^Options/})).toHaveAttribute(
    'aria-selected',
    'true'
  );
  await review.click();
  await expect(review).toHaveAttribute('aria-selected', 'true');
}
/** Reloads with Review open on a passage: the inspector comes back on it, so its tool, which would close it, is left. */
export async function reloadOnReview(page: Page, id = 1) {
  await expect(page).toHaveURL(new RegExp(`[?&]passage=${id}(&|$)`));
  await page.reload();
  await expect(page.locator('#passage-inspector .inspector-header .pane-title')).toHaveText(`Passage ${id}`);
  await expect(page.locator('#passage-inspector .conversation')).toBeVisible();
}
