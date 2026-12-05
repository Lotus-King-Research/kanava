import {test, expect, type Page} from '@playwright/test';
import {chooseProject, menuCommand, newProject, openSettings, settingsSection} from './navigation_helpers';

// The coherence review of 5 December 2026 (docs/history/COHERENCE-20261205.md): each stage's "Done when", as checks.
const headers = {'X-Kanava-Client': 'coherence'};

/** A realistic text: a title, a stanza, a paragraph, a list, a colophon; passage 9 carries a translator's question. */
async function rhythm(page: Page) {
  const p = await (await page.request.post('/__test/rhythm/project', {headers})).json();
  await page.goto('/'); await chooseProject(page, new RegExp(p.project.title));
  return p;
}

test.describe('Stage 0 · defects', () => {
  test('B1: another Settings section opens at its top', async ({page}) => {
    await page.setViewportSize({width: 1280, height: 600});
    await rhythm(page);
    const settings = await openSettings(page, 'Dictionaries'), body = settings.locator('.fullscreen-body');
    await body.evaluate(node => {node.scrollTop = node.scrollHeight;});
    await expect.poll(() => body.evaluate(node => node.scrollTop)).toBeGreaterThan(0);
    await settingsSection(settings, 'Appearance');
    await expect.poll(() => body.evaluate(node => node.scrollTop)).toBe(0);
  });

  test('B2: the Review summary wraps plainly in the narrow inspector', async ({page}) => {
    await rhythm(page);
    await page.locator('article[aria-label="Passage 9"]').getByRole('button', {name: /AI finding/}).click();
    const overview = page.locator('.conv-overview');
    await expect(overview).toBeVisible();
    expect(await overview.evaluate(node => getComputedStyle(node).getPropertyValue('text-wrap-style'))).not.toBe('pretty');
    expect(await page.locator('.inspector-sentence').first().evaluate(node => getComputedStyle(node).getPropertyValue('text-wrap-style'))).not.toBe('pretty');
  });

  test('B3: a selection left in another passage clears when a passage is chosen', async ({page}) => {
    await rhythm(page);
    const word = page.locator('article[aria-label="Passage 2"] .source-text');
    await word.dblclick({position: {x: 12, y: 12}});
    await expect.poll(() => page.evaluate(() => getSelection()?.toString() ?? '')).not.toBe('');
    await page.locator('article[aria-label="Passage 9"]').getByRole('button', {name: /AI finding/}).click();
    await expect.poll(() => page.evaluate(() => getSelection()?.toString() ?? '')).toBe('');
  });

  test('B4: a menu opened with the pointer shows no focus ring; one opened from the keyboard does', async ({page}) => {
    await rhythm(page);
    const toggle = page.getByRole('button', {name: 'Application menu', exact: true}), menu = page.getByRole('menu', {name: 'Application menu', exact: true});
    // Focus last moved by the keyboard (as after typing in a field); then the menu is clicked.
    await page.getByRole('button', {name: 'Search', exact: true}).focus(); await page.keyboard.press('Tab');
    await toggle.click();
    const first = menu.getByRole('menuitem').first();
    await expect(first).toBeFocused();
    expect(await first.evaluate(node => node.matches(':focus-visible'))).toBe(false);
    await page.keyboard.press('Escape'); await expect(menu).toBeHidden(); await expect(toggle).toBeFocused();
    await page.keyboard.press('Enter');
    await expect(first).toBeFocused();
    expect(await first.evaluate(node => node.matches(':focus-visible'))).toBe(true);
  });

  test('B5: Edit source offers Retry only after a save has failed', async ({page}) => {
    const p = await (await page.request.post('/__test/source/project', {headers})).json();
    await page.goto('/'); await chooseProject(page, new RegExp(p.project.title));
    await menuCommand(page, 'Edit source');
    const place = page.getByRole('region', {name: 'Edit source', exact: true});
    await expect(place.getByRole('textbox', {name: 'Source draft passage 1', exact: true})).toBeVisible();
    const retry = place.getByRole('button', {name: 'Retry source save', exact: true});
    await expect(retry).toBeHidden();
    await page.route('**/api/source-drafts/*', route => route.request().method() === 'PUT' ? route.fulfill({status: 503, body: '{}'}) : route.continue());
    const text = place.getByRole('textbox', {name: 'Source draft passage 1', exact: true});
    await text.click(); await page.keyboard.press('End'); await page.keyboard.type('ཀ');
    await expect(retry).toBeVisible({timeout: 5000});
    await page.unroute('**/api/source-drafts/*');
    await retry.click();
    await expect(retry).toBeHidden({timeout: 5000});
  });

  test('W9: saving from the bar says Saved once, in the bar', async ({page}) => {
    await rhythm(page);
    await page.locator('.bar-save').click();
    await expect(page.locator('.bar-save')).toHaveAttribute('data-state', 'saved');
    // Read once, without retrying: a toast removes itself after five seconds, which a retried check would wait out.
    await page.waitForTimeout(600);
    expect(await page.locator('#notifications').textContent()).not.toContain('Saved to the library.');
  });

  test('A8: the file picker draws its button as the interface does', async ({page}) => {
    await page.goto('/');
    const modal = await newProject(page, 'Completed work');
    const file = modal.getByLabel('Completed package JSON', {exact: true});
    const picker = await file.evaluate(node => {const s = getComputedStyle(node, '::file-selector-button'); return {background: s.backgroundColor, radius: s.borderTopLeftRadius};});
    const inspect = await modal.getByRole('button', {name: 'Inspect file', exact: true}).evaluate(node => {const s = getComputedStyle(node); return {background: s.backgroundColor, radius: s.borderTopLeftRadius};});
    expect(picker).toEqual(inspect);
  });
});
