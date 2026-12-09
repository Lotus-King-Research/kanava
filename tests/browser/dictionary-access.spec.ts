import {test, expect} from '@playwright/test';
import {menuCommand, openSettings, openProjectSettings, newProject} from './navigation_helpers';

test('organization limits project setup, persists selections, and defines the empty policy', async ({
  page
}) => {
  const errors: string[] = [];
  page.on('pageerror', error => errors.push(error.message));
  await page.goto('/');
  await openSettings(page, 'Dictionaries');
  const organization = page
    .locator('details')
    .filter({has: page.locator('summary', {hasText: 'Organization Reference dictionary allowlist'})});
  await organization.locator('summary').click();
  const permit = page.waitForResponse(
    response =>
      response.request().method() === 'PUT' &&
      response.url().endsWith('/settings/global/reference_dictionaries')
  );
  await organization.getByRole('checkbox', {name: 'Allow Lotus King for agents', exact: true}).check();
  expect((await permit).ok()).toBeTruthy();
  await page.keyboard.press('Escape');
  const modal = await newProject(page);
  await modal.getByText('Reference dictionaries for agents', {exact: true}).click();
  await expect(modal.getByRole('checkbox', {name: /^Allow .* for agents$/})).toHaveCount(1);
  await expect(
    modal.getByText(
      'Use the Organization glossary and your own language knowledge. Do not consult any other dictionary or glossary.',
      {exact: true}
    )
  ).toBeVisible();
  await modal.getByRole('checkbox', {name: 'Allow Lotus King for agents', exact: true}).check();
  await modal.getByRole('textbox', {name: 'Title', exact: true}).fill('Dictionary access setup');
  await modal.getByRole('textbox', {name: 'Tibetan source', exact: true}).fill('ཆོས་');
  await modal.getByRole('switch', {name: 'Auto-translate', exact: true}).click();
  const creation = page.waitForResponse(
    response => response.request().method() === 'POST' && response.url().endsWith('/api/projects')
  );
  await modal.getByRole('button', {name: 'Create project', exact: true}).click();
  const created = await (await creation).json();
  const pid = created.project.project_id;
  const access = await page.request.get('/api/dictionaries/access', {params: {project_id: pid}});
  expect((await access.json()).allowed_sources).toEqual(['lotus_king']);
  const card = (await openProjectSettings(page, 'Processing')).locator(`[data-project="${pid}"]`);
  await card.getByText('Reference dictionaries for agents', {exact: true}).click();
  await expect(card.getByRole('checkbox', {name: 'Allow Lotus King for agents', exact: true})).toBeChecked();
  const clearing = page.waitForResponse(
    response =>
      response.request().method() === 'PUT' &&
      response.url().endsWith(`/settings/${pid}/reference_dictionaries`)
  );
  await card.getByRole('checkbox', {name: 'Allow Lotus King for agents', exact: true}).uncheck();
  expect((await clearing).ok()).toBeTruthy();
  const policy = await page.request.get(
    `/api/editions/${created.editions[0].translation_edition_id}/policy-context`
  );
  expect((await policy.json()).effective.reference_dictionaries.instructions).toBe(
    'Use the Organization glossary and your own language knowledge. Do not consult any other dictionary or glossary.'
  );
  expect(errors).toEqual([]);
});
