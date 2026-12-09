import {test, expect} from '@playwright/test';
import {openSettings} from './navigation_helpers';

test('a custom model and its role assignments survive reopening Settings', async ({page, request}) => {
  const url = '/api/settings/models';
  const before = await (await request.get(url)).json();
  await page.goto('/');
  const settings = await openSettings(page, 'Models');
  try {
    await settings.getByText('Add a model manually').click();
    await settings.getByLabel('Model name').fill('gpt-99-astra');
    await settings.getByRole('button', {name: 'Add model', exact: true}).click();
    await expect(settings.getByText('This model family is disabled in Kanava.')).toBeVisible();
    await settings.getByLabel('Model name').fill('gpt-99-sol');
    await settings.getByLabel('Reasoning effort').selectOption('high');
    await settings.getByRole('button', {name: 'Add model', exact: true}).click();
    await settings.getByLabel('Tertiary', {exact: true}).selectOption('codex/gpt-99-sol/high');
    await settings.getByLabel('Corrections and Auto-fix').selectOption('tertiary');
    await settings.getByRole('button', {name: 'Save changes'}).click();
    await expect(settings.getByRole('button', {name: 'Save changes'})).toBeDisabled();
    await expect(settings.getByText('Save or discard your changes before refreshing.')).toHaveCount(0);
    await page.reload();
    const reopened = await openSettings(page, 'Models');
    await expect(reopened.getByLabel('Tertiary', {exact: true})).toHaveValue('codex/gpt-99-sol/high');
    await expect(reopened.getByLabel('Corrections and Auto-fix')).toHaveValue('tertiary');
  } finally {
    const current = await (await request.get(url)).json();
    const restored = await request.put(url, {
      headers: {'X-Kanava-Client': 'test'},
      data: {
        expected_version: current.version,
        slots: before.slots,
        roles: before.roles,
        custom: before.custom
      }
    });
    expect(restored.ok()).toBeTruthy();
  }
});
