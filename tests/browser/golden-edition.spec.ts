import {randomUUID} from 'node:crypto';
import {expect, test} from '@playwright/test';

test('Golden Edition scopes previews, decisions and Notes to the selected variant', async ({page}) => {
  const body = 'དང་པོ་ནི། རཏྣ་བྷ་ཝ་བཛྲ། དཱི་པཾ་ཀ་ར། དབྱིངས་ཉིད་རང་གྲོལ། '.repeat(24) +
    'ཟབ་མོ་སྙིང་ཐིག་སྦས་པའི་གཏེར་དུ་བཞག །';
  const title = 'ཆོས་ཀྱི་དབྱིངས།\n\n', opening = 'རིག་པའི་རང་བཞིན། གནས་ལུགས་འདི་ལས། ';
  const addition = 'དྷརྨ་ཀཱིརྟི་';
  const source = title + opening + body;
  const other = title + addition.repeat(38) + opening.replace('རང་བཞིན', 'ངོ་བོ') + body;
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
  const window = await (await page.request.get(path + '/text')).json();
  const insertSite = window.variants.find((site: {start: number; end: number}) => site.start === site.end);
  const otherSite = window.variants.find((site: {start: number; end: number}) => site.start !== site.end);
  expect(otherSite.discussion.segment_id).toBe(insertSite.discussion.segment_id);
  for (const [site, body] of [[insertSite, 'Note at the insertion.'], [otherSite, 'Note at the other variant.']]) {
    const note = await page.request.post('/api/projects/' + preparation.project_id + '/threads', {headers: headers(), data: {
      note_id: randomUUID(), operation_id: randomUUID(), edition_id: preparation.discussion_edition_id,
      segment_id: site.discussion.segment_id, body, assigned_to: 'reviewer',
      source_anchor: {start: site.discussion.start, end: site.discussion.end, text: site.discussion.text},
    }});
    expect(note.ok()).toBe(true);
  }
  await page.setViewportSize({width: 1440, height: 900});
  await page.goto('/?project=' + preparation.project_id);
  const place = page.getByRole('region', {name: 'Golden Edition', exact: true});
  const inspector = place.getByRole('complementary', {name: 'Variant inspector'});
  const insertion = place.locator(`.golden-mark[data-variant="${insertSite.variant_id}"]`);
  const otherMark = place.locator(`.golden-mark[data-variant="${otherSite.variant_id}"]`);
  const reader = place.locator('.golden-text');
  const alternative = inspector.locator('.golden-reading-choice[data-reading="1"]');
  const record = inspector.getByRole('button', {name: 'Record reading'});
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
  await expect(record).toBeInViewport();
  await checkWidth();
  await alternative.click();
  await expect(reader).toContainText(addition);
  expect((await (await page.request.get(path)).json()).decision_count).toBe(0);
  await otherMark.click();
  await expect(reader).not.toContainText(addition);
  await expect(inspector.locator('.pane-context')).toHaveText(otherSite.discussion.text.trim());
  await inspector.getByRole('tab', {name: 'Notes'}).click();
  await expect(inspector.getByText('Note at the other variant.')).toBeVisible();
  await expect(inspector.getByText('Note at the insertion.')).toHaveCount(0);
  await insertion.click();
  await expect(inspector.getByText('Note at the insertion.')).toBeVisible();
  await expect(inspector.getByText('Note at the other variant.')).toHaveCount(0);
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
  await expect(record).toBeInViewport();
  await checkWidth();
  await page.keyboard.press('Escape');
  await expect(inspector).toBeHidden();
  await expect(place).toBeVisible();

  await insertion.click();
  await alternative.click();
  await expect(reader).toContainText(addition);
  await inspector.getByLabel('Editorial reason').fill('Use the additional name attested here.');
  const saved = page.waitForResponse(response => response.url().endsWith(path + '/reading') && response.ok());
  await record.click();
  expect((await (await saved).json()).decision_count).toBe(1);
  await page.reload();
  await expect(reader).toContainText(addition);
});
