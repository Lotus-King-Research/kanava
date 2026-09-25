import {expect, type Page} from '@playwright/test';

// A project's view now belongs to the portable library, not only its browser.
// Shared fixtures may legitimately reopen in the view left by an earlier test.
export async function selectView(page: Page, view: 'editor' | 'reader') {
  // The bar's modes: Translate is the editor, Read the Reader.
  const control = page.locator('.bar-modes').getByRole('button', {name: view === 'reader' ? 'Read' : 'Translate', exact: true});
  await expect(control).toBeVisible();
  if ((await control.getAttribute('aria-current')) !== 'page') await control.click();
  await expect(control).toHaveAttribute('aria-current', 'page');
  await expect(page.locator(view === 'reader' ? '.text-scroll.continuous-reader[data-mounted="true"]' : '.text-scroll.continuous-editor[data-mounted="true"]')).toBeVisible();
}
