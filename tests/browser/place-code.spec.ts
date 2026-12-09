import {test, expect} from '@playwright/test';
import {chooseProject, menuCommand} from './navigation_helpers';

// Each place's code loads apart from the app's own (#438, #442): the first screen needs only its own, and the rest
// follows once it is drawn.
const headers = {'X-Kanava-Client': 'place-code'};

test('the rest of the code arrives once the first screen is drawn, with no place opened', async ({page}) => {
  const scripts: string[] = [];
  page.on('request', request => {
    if (request.resourceType() === 'script') scripts.push(new URL(request.url()).pathname);
  });
  await page.goto('/');
  await expect(page.getByRole('region', {name: 'Library', exact: true})).toBeVisible();
  for (const name of [
    'references',
    'notes',
    'processing',
    'search',
    'source',
    'settings',
    'policies',
    'golden_edition',
    'publications',
    'glossary_table'
  ])
    await expect
      .poll(() => scripts.some(path => path.startsWith(`/assets/${name}-`)), {message: name})
      .toBe(true);
});

test('a place whose code did not load says to reload the window, and the text stays as it was', async ({
  page
}) => {
  const p = await (await page.request.post('/__test/rhythm/project', {headers})).json();
  // As after an update, when the files this window started from are gone.
  await page.route(/\/assets\/references-[^/]+\.js$/, route => route.abort());
  await page.goto('/');
  await chooseProject(page, new RegExp(p.project.title));
  await expect(page.locator('#notifications .notice')).toHaveCount(0);
  await menuCommand(page, 'References');
  await expect(page.locator('#notifications .notice.error')).toHaveText(
    'This part of Kanava did not load, perhaps because Kanava was updated. Reload the window to continue.'
  );
  await expect(page.getByRole('region', {name: 'References', exact: true})).toHaveCount(0);
  await expect(page.locator('.pair-row').first()).toBeVisible();
});
