import {expect, type Page} from '@playwright/test';

// A project's view now belongs to the portable library, not only its browser.
// Shared fixtures may legitimately reopen in the view left by an earlier test.
export async function selectView(page: Page, view: 'editor' | 'reader') {
  const toggle = page.getByRole('button', {name: /^(Reader|Editor)$/, exact: true});
  await expect(toggle).toBeVisible();
  const command = view === 'reader' ? 'Reader' : 'Editor';
  if ((await toggle.getAttribute('aria-label')) === command) await toggle.click();
  await expect(page.getByRole('button', {name: view === 'reader' ? 'Editor' : 'Reader', exact: true})).toBeVisible();
}
