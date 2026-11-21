import {chooseProject, menuCommand} from './navigation_helpers';
import {test, expect} from '@playwright/test';

/** Project settings is the one home for how a project is configured: titled sections, the editions' glossary and
 * guidelines with a way to each, and both ways of adding editions. */
test('Project settings holds the project, its processing, sources, editions and archive', async ({page}) => {
  const errors: string[] = []; page.on('pageerror', error => errors.push(error.message));
  const p = await (await page.request.post('/__test/source/project', {headers: {'X-Kanava-Client': 'settings-tests'}})).json();
  await page.goto('/'); await chooseProject(page, new RegExp(p.project.title));
  await menuCommand(page, 'Project settings');
  const settings = page.getByRole('region', {name: 'Project settings', exact: true});
  await expect(settings.locator('.settings-heading')).toHaveText(['Project', 'Processing', 'Sources', 'Editions', 'Archive']);
  const processing = settings.getByRole('region', {name: 'Processing', exact: true});
  await expect(processing.getByLabel('Processing mode', {exact: true})).toBeVisible();
  await expect(processing.getByRole('switch')).toHaveText(['Auto-translate', 'Auto-review', 'Auto-fix', 'Final edit']);
  await expect(processing.getByText('Reference dictionaries for agents', {exact: true})).toBeVisible();
  await expect(settings.getByRole('region', {name: 'Sources', exact: true}).locator('.source-edition-entry')).toHaveCount(1);

  // Each edition shows its glossary and guidelines and opens them for that edition.
  const editions = settings.getByRole('region', {name: 'Editions', exact: true}), items = editions.locator('.settings-item');
  await expect(items.first()).toContainText('Glossary & guidelines');
  const open = await page.evaluate(() => (document.querySelector('[aria-label="Translation edition"]') as HTMLSelectElement | null)?.value);
  const other = editions.locator(`.settings-item:not([data-edition="${open}"])`).filter({has: page.getByRole('button', {name: 'Edit glossary', exact: true})}).first();
  const id = await other.getAttribute('data-edition');
  expect(id).not.toBe(open);
  await other.getByRole('button', {name: 'Edit glossary', exact: true}).click();
  await expect(page.getByRole('region', {name: 'Glossary', exact: true})).toBeVisible();
  await page.keyboard.press('Escape');
  await expect(page.getByLabel('Translation edition', {exact: true})).toHaveValue(id!);

  // Add edition adds one edition with its own name and purpose; Add language adds a language's standard editions.
  await menuCommand(page, 'Project settings');
  const count = await items.count();
  await editions.getByRole('button', {name: 'Add edition…', exact: true}).click();
  const edition = page.getByRole('dialog', {name: 'Add edition', exact: true});
  await expect(edition.getByLabel('Editorial purpose', {exact: true})).toHaveValue('custom');
  await edition.getByLabel('Name', {exact: true}).fill('Study edition');
  const added = page.waitForResponse(r => r.url().endsWith(`/projects/${p.project.project_id}/editions`) && r.request().method() === 'POST');
  await edition.getByRole('button', {name: 'Create edition', exact: true}).click();
  expect((await added).ok()).toBeTruthy();
  await expect(editions.getByRole('heading', {name: 'Study edition', exact: true})).toBeVisible();
  await expect(items).toHaveCount(count + 1);
  await editions.getByRole('button', {name: 'Add language…', exact: true}).click();
  const language = page.getByRole('dialog', {name: 'Add language', exact: true});
  await language.getByLabel('Language tag', {exact: true}).fill('fr');
  const languages = page.waitForResponse(r => r.url().endsWith(`/projects/${p.project.project_id}/languages`) && r.request().method() === 'POST');
  await language.getByRole('button', {name: 'Add language', exact: true}).click();
  const result = await (await languages).json();
  await expect(items).toHaveCount(count + 1 + result.editions.length);
  await expect(editions).toContainText('fr · readable translation');
  expect(errors).toEqual([]);
});
