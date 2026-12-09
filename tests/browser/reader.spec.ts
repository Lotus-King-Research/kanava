import {
  chooseProject,
  goToPassage,
  menuCommand,
  showRail,
  openSettings,
  readingCommand
} from './navigation_helpers';
import {test, expect} from '@playwright/test';
import {selectView} from './view_helpers';

test('reader keeps logical grouping, all layouts, saved position, and exact editing navigation', async ({
  page
}) => {
  const errors: string[] = [];
  page.on('pageerror', e => errors.push(e.message));
  const fixtureResponse = await page.request.post('/__test/appearance/project?unique=true', {
    headers: {'X-Kanava-Client': 'reader'}
  });
  const fixture = await fixtureResponse.json();
  await page.goto('/');
  await chooseProject(page, new RegExp(fixture.project.title));
  const edition = await page.getByLabel('Translation edition', {exact: true}).inputValue();
  await page.getByRole('button', {name: 'Read', exact: true}).click();
  await expect(page.locator('.reading-unit[data-segment="1"] .source-text')).toHaveText('ཆོས་ཀྱི་དབྱིངས།');
  const first = page.locator('.reading-unit[data-segment="1"]');
  expect(
    await first
      .locator('[data-reader-part]')
      .evaluateAll(nodes => nodes.map(node => (node as HTMLElement).dataset.readerPart))
  ).toEqual(['target', 'source']);
  await expect(page.getByRole('button', {name: 'Next passages'})).toHaveCount(0);
  // The reading layout is one of Read's options, in the bar's Reading control.
  await readingCommand(page, 'Translation + phonetics + Tibetan');
  await expect(first.locator('[data-reader-part]')).toHaveCount(3);
  await goToPassage(page, 24);
  const chosen = page.locator('.reading-unit[data-segment="24"]');
  await expect(chosen.locator('.source-text')).toBeVisible();
  await expect
    .poll(async () => {
      const state = await (await page.request.get(`/api/editions/${edition}/reading-position`)).json();
      return state.position?.segment_id;
    })
    .toBe(24);
  await page.reload();
  await expect(chosen.locator('.source-text')).toBeVisible();
  await page.getByRole('button', {name: 'Reading layout', exact: true}).click();
  await expect(
    page.getByRole('menuitemradio', {name: 'Translation + phonetics + Tibetan', exact: true})
  ).toHaveAttribute('aria-checked', 'true');
  await page.keyboard.press('Escape');
  await expect(chosen.locator('.source-text')).toBeVisible();
  await chosen.getByRole('button', {name: 'Edit passage', exact: true}).click();
  await expect(page.getByRole('textbox', {name: 'Translation passage 24', exact: true})).toBeFocused();
  await page
    .getByRole('textbox', {name: 'Translation passage 24', exact: true})
    .fill('A passage kept at its source location.');
  await page.getByRole('button', {name: 'Read', exact: true}).click();
  await expect(chosen.locator('.target-text')).toHaveText('A passage kept at its source location.');
  await expect(chosen.getByRole('button', {name: /· Draft$/})).toBeVisible();
  await page.screenshot({path: 'test-results/reader-continuous.png'});
  expect(errors).toEqual([]);
  expect(fixture.source_edition.active_text_version_id).toBeTruthy();
});

test('reader typography preserves a Tibetan selection and logical scroll anchor', async ({page}) => {
  await page.request.post('/__test/appearance/project', {headers: {'X-Kanava-Client': 'reader'}});
  await page.goto('/');
  await chooseProject(page, /Appearance acceptance fixture/);
  await selectView(page, 'reader');
  await goToPassage(page, 15);
  const source = page.locator('.reading-unit[data-segment="15"] .source-text');
  await expect(source).toBeVisible();
  await source.evaluate(node => {
    const range = document.createRange();
    range.selectNodeContents(node);
    const selected = getSelection()!;
    selected.removeAllRanges();
    selected.addRange(range);
  });
  const before = await source.evaluate(node => {
    const range = document.createRange();
    range.setStart(node.firstChild!, 0);
    range.collapse(true);
    return range.getBoundingClientRect().top;
  });
  expect(before).toBeGreaterThan(0);
  await openSettings(page, 'Appearance');
  await page.getByLabel('Edit appearance for').selectOption('reader');
  const size = page.locator('[data-parameter="bo-size"] input[type="number"]');
  await size.fill('38');
  await size.press('Tab');
  await expect(source).toHaveCSS('font-size', '38px');
  await page
    .getByRole('region', {name: 'Settings', exact: true})
    .getByRole('button', {name: 'Close Settings', exact: true})
    .click();
  await expect.poll(() => page.evaluate(() => getSelection()?.toString())).toBe('ཆོས་ཀྱི་དབྱིངས།');
  await expect
    .poll(async () =>
      Math.abs(
        (await source.evaluate(node => {
          const range = document.createRange();
          range.setStart(node.firstChild!, 0);
          range.collapse(true);
          return range.getBoundingClientRect().top;
        })) - before
      )
    )
    .toBeLessThan(12);
  // The native selection must remain attached when distant virtual rows appear or disappear.
  await page.locator('.text-scroll').evaluate(node => {
    node.scrollTop += 8000;
  });
  await expect(source).toBeAttached();
  expect(await page.evaluate(() => getSelection()?.toString())).toBe('ཆོས་ཀྱི་དབྱིངས།');
});

test('reader retains failed position saves, survives reload, and keeps empty searches stable', async ({
  page
}) => {
  const errors: string[] = [];
  page.on('pageerror', error => errors.push(error.message));
  const project = await (
    await page.request.post('/__test/appearance/project?unique=true', {
      headers: {'X-Kanava-Client': 'reader'}
    })
  ).json();
  await page.goto('/');
  await chooseProject(page, new RegExp(project.project.title));
  await expect(page.locator('#app')).toHaveAttribute('data-project', project.project.project_id);
  await selectView(page, 'reader');
  const edition = await page.getByLabel('Translation edition', {exact: true}).inputValue();
  // Establish an acknowledged starting position so the injected write failure is real.
  await expect(page.locator('.continuous-reader')).toBeVisible();
  await goToPassage(page, 1);
  await expect
    .poll(
      async () =>
        (await (await page.request.get(`/api/editions/${edition}/reading-position`)).json()).position
          ?.segment_id
    )
    .toBe(1);
  let failures = 0;
  await page.route('**/reading-position', async route => {
    if (route.request().method() === 'PUT') {
      failures++;
      await route.abort('failed');
    } else await route.continue();
  });
  await goToPassage(page, 22);
  await expect(page.locator('.reader-recovery')).toHaveText('Reading position stored in this browser.');
  await page.getByRole('button', {name: 'Translate', exact: true}).click();
  expect(failures).toBeLessThan(8);
  await page.getByRole('button', {name: 'Read', exact: true}).click();
  // The view transition has its own durable workspace acknowledgement. Keep
  // position writes failing until Reader is actually reopened, then test reload.
  await expect(page.locator('.continuous-reader')).toBeVisible();
  expect(failures).toBeLessThan(8);
  await page.unroute('**/reading-position');
  await page.reload();
  await expect(page.locator('.continuous-reader')).toBeVisible();
  await expect
    .poll(
      async () =>
        (await (await page.request.get(`/api/editions/${edition}/reading-position`)).json()).position
          ?.segment_id
    )
    .toBe(22);
  // Find (⌘F) works in the reader too.
  await page.keyboard.press('ControlOrMeta+f');
  await page.getByRole('searchbox', {name: 'Find in text', exact: true}).fill('not-a-passage-000');
  await page.getByRole('searchbox', {name: 'Find in text', exact: true}).press('Enter');
  await expect(page.getByText('No passage contains “not-a-passage-000”.', {exact: true})).toBeVisible();
  await expect(page.locator('.reading-unit')).toHaveCount(0);
  // Observe two normal processing polls; neither may replace a deliberate empty search.
  let jobPolls = 0;
  page.on('response', response => {
    const url = new URL(response.url());
    if (/\/projects\/[^/]+\/status$/.test(url.pathname)) jobPolls++;
  });
  await expect.poll(() => jobPolls, {timeout: 6000}).toBeGreaterThanOrEqual(2);
  await expect(page.getByText('No passage contains “not-a-passage-000”.', {exact: true})).toBeVisible();
  expect(errors).toEqual([]);
});

test('a reader opened before segmentation shows arriving passages automatically', async ({page}) => {
  const response = await page.request.post('/api/projects', {
    headers: {'X-Kanava-Client': 'reader-fixture', 'X-Operation-Id': 'waiting-reader-fixture'},
    data: {title: 'Waiting reader fixture', text: 'བོད།', auto_process: false}
  });
  expect(response.ok(), await response.text()).toBeTruthy();
  const fixture = await response.json();
  await page.goto('/');
  await chooseProject(page, /Waiting reader fixture/);
  await expect(page.locator('.segmentation-status')).toHaveText('Dividing into passages · paused.');
  await expect(page.locator('.source-preview')).toHaveText('བོད།');
  await expect(page.locator('.outline-rail .rail-nav')).toBeHidden();
  await expect(page.locator('.outline-rail')).not.toContainText('1 / 0');
  await page.getByRole('button', {name: 'Read', exact: true}).click();
  await expect(page.locator('.segmentation-status')).toHaveText('Dividing into passages · paused.');
  await page.request.post(`/__test/jobs/block/${fixture.project.project_id}`, {
    headers: {'X-Kanava-Client': 'reader-fixture'}
  });
  await expect(page.locator('.segmentation-status')).toHaveText(
    'Dividing into passages · blocked · rate limited.'
  );
  const edition = fixture.editions.find((item: {purpose: string}) => item.purpose === 'readable');
  const archive = await page.request.patch(`/api/editions/${edition.translation_edition_id}`, {
    headers: {'X-Kanava-Client': 'reader-fixture'},
    data: {operation_id: 'waiting-reader-archive', expected_version: 1, name: edition.name, archived: true}
  });
  expect(archive.ok(), await archive.text()).toBeTruthy();
  await page.request.post(
    `/__test/reader/segment/${fixture.project.project_id}/${fixture.source_edition.active_text_version_id}`,
    {headers: {'X-Kanava-Client': 'reader-fixture'}}
  );
  await expect(page.locator('.reading-unit[data-segment="1"] .source-text')).toHaveText('བོད།');
});

test('an idle Reader shows another window’s phonetic and passage style edits where it is (#345)', async ({
  page
}) => {
  const headers = {'X-Kanava-Client': 'reader-remote'};
  const p = await (await page.request.post('/__test/rhythm/project', {headers})).json();
  const source = p.source_edition.source_edition_id,
    version = p.source_edition.active_text_version_id;
  await page.goto('/');
  await chooseProject(page, new RegExp(p.project.title));
  await page.getByRole('button', {name: 'Read', exact: true}).click();
  await readingCommand(page, 'Translation + phonetics + Tibetan');
  const unit = page.locator('.reading-unit[data-segment="2"]');
  await expect(unit).toHaveAttribute('data-format', 'body');
  const generated = await (
    await page.request.post(`/api/source-editions/${source}/phonetics/2/generate`, {
      headers: {...headers, 'X-Operation-Id': crypto.randomUUID()}
    })
  ).json();
  await page.waitForTimeout(2000);
  const phonetic = 'Remote phonetic ' + crypto.randomUUID().slice(0, 6);
  expect(
    (
      await page.request.put(`/api/sources/${version}/segments/2/formatting`, {
        headers: {...headers, 'X-Operation-Id': crypto.randomUUID()},
        data: {
          operation_id: crypto.randomUUID(),
          expected_revision: 0,
          old_formatting: 'body',
          new_formatting: 'h2',
          reason: 'Another window'
        }
      })
    ).ok()
  ).toBeTruthy();
  expect(
    (
      await page.request.put(`/api/source-editions/${source}/phonetics/2?text_version_id=${version}`, {
        headers: {...headers, 'X-Operation-Id': crypto.randomUUID()},
        data: {
          operation_id: crypto.randomUUID(),
          expected_revision: generated.revision,
          text: phonetic,
          reason: 'Another window'
        }
      })
    ).ok()
  ).toBeTruthy();
  const top = await page.locator('.text-scroll').evaluate(node => node.scrollTop);
  await expect(unit).toHaveAttribute('data-format', 'h2', {timeout: 8000});
  await expect(unit.locator('[data-reader-part="phonetic"]')).toContainText(phonetic, {timeout: 8000});
  expect(Math.abs((await page.locator('.text-scroll').evaluate(node => node.scrollTop)) - top)).toBeLessThan(
    80
  );
});
