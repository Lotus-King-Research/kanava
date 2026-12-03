import {randomUUID} from 'node:crypto';
import {expect, test} from '@playwright/test';

test('Golden Edition fills the workspace and contains long readings at desktop and compact widths', async ({page}) => {
  const body = 'དང་པོ་ནི། རཏྣ་བྷ་ཝ་བཛྲ། དཱི་པཾ་ཀ་ར། དབྱིངས་ཉིད་རང་གྲོལ། '.repeat(24) +
    'ཟབ་མོ་སྙིང་ཐིག་སྦས་པའི་གཏེར་དུ་བཞག །';
  const source = 'ཆོས་ཀྱི་དབྱིངས།\n\n' + body;
  const other = 'ཆོས་ཀྱི་དབྱིངས།\n\n' + 'དྷརྨ་ཀཱིརྟི་'.repeat(38) + body;
  const headers = () => ({'x-kanava-client': 'golden-workbench-test', 'x-operation-id': randomUUID()});
  const start = await page.request.post('/api/golden-editions', {headers: headers(), data: {
    title: 'Golden Edition browser fixture', automatic: [], base_witness_id: 'base',
    witnesses: [
      {witness_id: 'base', name: 'Base witness', text: source},
      {witness_id: 'other', name: 'A witness with a long additional passage and a long name', text: other},
    ],
  }});
  expect(start.ok()).toBe(true);
  let preparation = await start.json();
  const path = '/api/golden-editions/' + preparation.preparation_id;
  for (const action of ['run', 'run', 'accept', 'run']) {
    const control = await page.request.post(path + '/control', {
      headers: headers(), data: {action, expected_version: preparation.entity_version},
    });
    expect(control.ok()).toBe(true);
    if (action === 'run') {
      const step = await page.request.post('/__test/golden-edition/run', {headers: headers()});
      expect(await step.json()).toEqual({processed: true});
    }
    preparation = await (await page.request.get(path)).json();
    expect(preparation.state, preparation.error?.message).not.toBe('blocked');
  }
  expect(preparation.stage).toBe('choose');
  await page.setViewportSize({width: 1440, height: 900});
  await page.goto('/?project=' + preparation.project_id);
  const place = page.getByRole('region', {name: 'Golden Edition', exact: true});
  const inspector = place.getByRole('complementary', {name: 'Variant inspector'});
  const insertion = place.locator('.golden-mark[data-gap=true]').first();
  await expect(insertion).toBeVisible();
  await expect(page.locator('dialog[open]')).toHaveCount(0);
  expect(await place.evaluate(node => node.getBoundingClientRect().width)).toBe(1440);

  const checkWidth = async () => {
    const overflow = await place.evaluate(node => [...node.querySelectorAll(
      '.golden-desk, .golden-document-body, .golden-variant-panel, .golden-variant-panel .pane-body, .golden-decision',
    )].map(el => el.scrollWidth - el.clientWidth));
    expect(overflow.every(value => value <= 1)).toBe(true);
  };
  await insertion.click();
  await expect(inspector.getByRole('button', {name: 'Record reading'})).toBeInViewport();
  await checkWidth();
  await place.getByRole('button', {name: 'Visible witnesses'}).click();
  const filters = page.getByRole('dialog', {name: 'Visible witnesses'});
  await filters.getByRole('checkbox', {name: /long additional passage/}).uncheck();
  await expect(insertion).toHaveCount(0);
  await page.keyboard.press('Escape');
  await expect(place).toBeVisible();

  await page.setViewportSize({width: 390, height: 850});
  await page.reload();
  await expect(insertion).toBeVisible();
  await expect(inspector).toBeHidden();
  await insertion.click();
  await expect(inspector.getByRole('button', {name: 'Record reading'})).toBeInViewport();
  await checkWidth();
  await page.keyboard.press('Escape');
  await expect(inspector).toBeHidden();
  await expect(place).toBeVisible();
});
