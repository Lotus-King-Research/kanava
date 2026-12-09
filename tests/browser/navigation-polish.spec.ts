import {test, expect, type Page} from '@playwright/test';
import {chooseProject, showRail} from './navigation_helpers';
const headers = {'X-Kanava-Client': 'navigation-polish'};
async function open(page: Page) {
  const p = await (await page.request.post('/__test/alignment/project', {headers})).json();
  await page.goto('/');
  await chooseProject(page, new RegExp(p.project.title));
  return p;
}

test('a delayed Library search cannot replace newer results or expose stale choices', async ({page}) => {
  const p = await open(page);
  await page.locator('.bar-title').click();
  const modal = page.getByRole('region', {name: 'Library', exact: true}),
    search = modal.getByRole('searchbox');
  let entered!: () => void, release!: () => void;
  const sent = new Promise<void>(r => (entered = r)),
    held = new Promise<void>(r => (release = r));
  await page.route('**/api/library?*', async route => {
    if (new URL(route.request().url()).searchParams.get('query') !== p.project.title) return route.continue();
    const response = await route.fetch();
    entered();
    await held;
    await route.fulfill({response});
  });
  await search.fill(p.project.title);
  await sent;
  await expect(modal.locator('.library-texts')).toHaveJSProperty('inert', true);
  await search.fill('a literal query with no match 657308');
  await expect(modal.locator('.library-empty')).toBeVisible();
  release();
  await expect(modal.locator('.library-text')).toHaveCount(0);
  await expect(modal.locator('.library-count')).toHaveText('0 projects found');
});

test('Library pages every text and a keyboard choice opens its exact project', async ({page}) => {
  await open(page);
  const prefix = 'Library paging ' + crypto.randomUUID();
  for (let index = 0; index < 45; index++) {
    const response = await page.request.post('/api/projects', {
      headers: {...headers, 'X-Operation-Id': crypto.randomUUID()},
      data: {title: prefix + ' ' + String(index).padStart(2, '0'), text: 'བོད།'}
    });
    expect(response.ok()).toBeTruthy();
  }
  await page.locator('.bar-title').click();
  const modal = page.getByRole('region', {name: 'Library', exact: true}),
    search = modal.getByRole('searchbox');
  await search.fill(prefix);
  await expect(modal.locator('.library-text')).toHaveCount(40);
  await modal.getByRole('button', {name: 'More projects', exact: true}).click();
  await expect(modal.locator('.library-text')).toHaveCount(45);
  const ids = await modal
    .locator('.library-text')
    .evaluateAll(nodes => nodes.map(n => (n as HTMLElement).dataset.project));
  expect(new Set(ids).size).toBe(45);
  await expect(modal.getByRole('button', {name: 'More projects', exact: true})).toHaveCount(0);
  await search.fill(prefix + ' 07');
  await expect(modal.locator('.library-text')).toHaveCount(1);
  const selected = await modal.locator('.library-text').getAttribute('data-project');
  await search.press('ArrowDown');
  await expect(modal.locator('.library-text')).toBeFocused();
  await page.keyboard.press('Enter');
  await expect(page.locator('#app')).toHaveAttribute('data-project', selected!);
  await expect(modal).toHaveCount(0);
});

test('keyboard formatting uses the selected pair and preserves its exact Unicode range', async ({page}) => {
  await open(page);
  const target = page.getByRole('textbox', {name: 'Translation passage 2', exact: true});
  await target.fill('A😀 Tibetan text.');
  await target.evaluate(node => {
    getSelection()!.setBaseAndExtent(node.firstChild!, 4, node.firstChild!, 11);
    document.dispatchEvent(new Event('selectionchange'));
  });
  // The selection offers its formatting in the bubble; from the keyboard it is ⌘I (Ctrl+I), on the selection itself.
  await expect(page.getByRole('toolbar', {name: 'Selection', exact: true})).toBeVisible();
  await target.press('ControlOrMeta+i');
  await expect(target.locator('em,i')).toHaveText('Tibetan');
  await expect(page.locator('[data-segment="1"] .target-text em')).toHaveCount(0);
  await target.press('ControlOrMeta+z');
  await expect(target.locator('em,i')).toHaveCount(0);
  await expect(target).toHaveText('A😀 Tibetan text.');
});

test('switching to Read waits for pending text to save, then shows the Reader with its layout control', async ({
  page
}) => {
  const p = await open(page);
  const target = page.getByRole('textbox', {name: 'Translation passage 1', exact: true});
  let entered!: () => void, release!: () => void;
  const sent = new Promise<void>(r => (entered = r)),
    held = new Promise<void>(r => (release = r));
  await page.route('**/segments/1/draft', async route => {
    const response = await route.fetch();
    entered();
    await held;
    await route.fulfill({response});
  });
  await target.fill('Retain this pending transition.');
  await page.getByRole('button', {name: 'Read', exact: true}).click();
  await sent;
  // Nothing switches while the text is still saving.
  await expect(page.getByRole('button', {name: 'Read', exact: true})).not.toHaveAttribute(
    'aria-current',
    'page'
  );
  await expect(page.locator('.continuous-editor')).toBeVisible();
  release();
  await expect(page.locator('.continuous-reader')).toBeVisible();
  const rail = await showRail(page);
  await expect(rail).toBeVisible();
  await expect(page.getByRole('button', {name: 'Reading layout', exact: true})).toBeVisible();
  expect(await page.locator('#app').getAttribute('data-project')).toBe(p.project.project_id);
  await page.getByRole('button', {name: 'Translate', exact: true}).click();
  await expect(target).toHaveText('Retain this pending transition.');
});

test('menu reversals and reduced motion leave a single truthful application menu', async ({page}) => {
  await open(page);
  const toggle = page.getByRole('button', {name: 'Application menu', exact: true}),
    menu = page.getByRole('menu', {name: 'Application menu', exact: true});
  await toggle.click();
  await expect(menu).toBeVisible();
  await toggle.evaluate(async node => {
    (node as HTMLButtonElement).click();
    await new Promise(requestAnimationFrame);
    (node as HTMLButtonElement).click();
  });
  await expect(menu).toBeVisible();
  await expect(toggle).toHaveAttribute('aria-expanded', 'true');
  await page.keyboard.press('Escape');
  await expect(menu).toBeHidden();
  await page.emulateMedia({reducedMotion: 'reduce'});
  await toggle.click();
  await expect(menu).toBeVisible();
  expect(
    await menu.evaluate(node =>
      node.getAnimations().some(animation => Number(animation.effect?.getTiming().duration) > 0)
    )
  ).toBe(false);
  await page.keyboard.press('Escape');
  await expect(toggle).toHaveAttribute('aria-expanded', 'false');
});
