import {chooseProject, goToPassage} from './navigation_helpers';
import {test, expect} from '@playwright/test';
import {writeFile} from 'node:fs/promises';
import {cpus, platform, release, totalmem} from 'node:os';

test('100-project corpus reads 20,000 passages continuously with a bounded DOM and warm navigation', {
  tag: '@reader-scale'
}, async ({page}) => {
  test.setTimeout(120000);
  const response = await page.request.post('/__test/reader/scale', {
    headers: {'X-Kanava-Client': 'scale-fixture'},
    timeout: 60000
  });
  expect(response.ok(), await response.text()).toBeTruthy();
  const fixture = await response.json();
  expect(fixture.scale.library_projects).toBeGreaterThanOrEqual(100);
  expect(fixture.scale.segments).toBe(20000);
  expect(fixture.scale.source_scalars).toBeGreaterThanOrEqual(1900000);
  await page.goto('/');
  await page.getByRole('searchbox', {name: 'Search projects', exact: true}).fill('Long reading');
  await chooseProject(page, /Long reading acceptance fixture/);
  await page.getByRole('button', {name: 'Read', exact: true}).click();
  await expect(page.locator('.text-scroll.reader-view[data-mounted="true"]')).toBeVisible({timeout: 15000});
  await goToPassage(page, 1);
  await expect(page.locator('.reading-unit[data-segment="1"] .source-text')).toBeVisible();
  await goToPassage(page, 19500);
  const last = page.locator('.reading-unit[data-segment="19500"]');
  await expect(last.locator('.source-text')).toContainText('19500');
  await expect(last.locator('.source-text')).toBeVisible();
  expect(await page.locator('.reading-unit').count()).toBeLessThan(120);
  await page.locator('.text-scroll').evaluate(node => {
    node.scrollTop += 2200;
  });
  await expect.poll(() => page.locator('.rail-position').textContent()).not.toContain('19500 /');
  expect(await page.locator('.reading-unit').count()).toBeLessThan(120);
  await goToPassage(page, 19500);
  await last.getByRole('button', {name: 'Edit passage', exact: true}).click();
  await expect(page.getByRole('textbox', {name: 'Translation passage 19500', exact: true})).toBeFocused();
  const editor = page.getByRole('textbox', {name: 'Translation passage 19500', exact: true});
  await editor.fill('A retained scale-test draft.');
  await editor.evaluate(node => {
    const samples: number[] = [];
    (window as unknown as {typingSamples: number[]}).typingSamples = samples;
    let start = 0;
    node.addEventListener('beforeinput', () => {
      start = performance.now();
    });
    node.addEventListener('input', () => {
      const began = start;
      requestAnimationFrame(() => samples.push(performance.now() - began));
    });
  });
  await editor.press('End');
  await page.keyboard.type(' Measured.', {delay: 20});
  await expect
    .poll(() => page.evaluate(() => (window as unknown as {typingSamples: number[]}).typingSamples.length))
    .toBe(10);
  const typingMs = await page.evaluate(() => (window as unknown as {typingSamples: number[]}).typingSamples);
  const selectionMs = await editor.evaluate(
    node =>
      new Promise<number>(resolve => {
        const start = performance.now();
        document.addEventListener(
          'selectionchange',
          () => requestAnimationFrame(() => resolve(performance.now() - start)),
          {once: true}
        );
        const range = document.createRange();
        range.setStart(node.firstChild!, 2);
        range.setEnd(node.firstChild!, 10);
        const selection = getSelection()!;
        selection.removeAllRanges();
        selection.addRange(range);
      })
  );
  expect(Math.max(...typingMs)).toBeLessThan(50);
  expect(selectionMs).toBeLessThan(50);
  const edition = await page.getByLabel('Translation edition', {exact: true}).inputValue();
  await page.getByRole('button', {name: 'Read', exact: true}).click();
  await expect(page.locator('.reading-unit[data-segment="19500"] .target-text')).toHaveText(
    'A retained scale-test draft. Measured.'
  );
  const searchStart = performance.now();
  const index = await page.request.get(
    `/api/editions/${edition}/reading-index?query=scale-test&scope=target`
  );
  const searchMs = performance.now() - searchStart;
  expect((await index.json()).items.map((i: {segment_id: number}) => i.segment_id)).toEqual([19500]);
  await page.getByRole('button', {name: 'Translate', exact: true}).click();
  // Start from a completed warm view, rather than timing a second switch
  // while the first view is still loading the 20,000-passage index.
  await expect(page.getByRole('textbox', {name: 'Translation passage 19500', exact: true})).toHaveText(
    'A retained scale-test draft. Measured.'
  );
  await expect(page.getByRole('textbox', {name: 'Translation passage 19500', exact: true})).toBeInViewport();
  const read = page.getByRole('button', {name: 'Read', exact: true});
  // Measure the browser's click-to-render interval on its own clock.
  await read.evaluate(button =>
    button.addEventListener('click', () => performance.mark('reader-switch'), {capture: true, once: true})
  );
  const [navigation] = await Promise.all([
    page.waitForFunction(
      () => {
        const start = performance.getEntriesByName('reader-switch', 'mark')[0];
        const text = document.querySelector('.reading-unit[data-segment="19500"] .target-text')?.textContent;
        return start && text === 'A retained scale-test draft. Measured.'
          ? performance.now() - start.startTime
          : false;
      },
      null,
      {timeout: 10000}
    ),
    read.click()
  ]);
  const navigationMs = await navigation.jsonValue();
  const proof = {
    fixture: fixture.scale,
    machine: {
      platform: platform(),
      release: release(),
      cpu: cpus()[0].model,
      memory_gb: totalmem() / 1024 ** 3
    },
    conditions:
      'Warm local storage, bundled browser fonts and a fully rendered editor; acquisition and first load excluded. Navigation starts at the browser click and ends on the first frame with the exact retained reader text.',
    warm_navigation_ms: navigationMs,
    literal_search_ms: searchMs,
    typing_to_frame_ms: typingMs,
    selection_to_frame_ms: selectionMs,
    mounted_rows: await page.locator('.reading-unit').count()
  };
  await writeFile('test-results/reader-scale.json', JSON.stringify(proof, null, 2) + '\n');
  const navigationBudgetMs = 1000;
  if (navigationMs >= navigationBudgetMs) {
    const requests = await page.evaluate(() => {
      const start = performance.getEntriesByName('reader-switch', 'mark')[0].startTime;
      return performance
        .getEntriesByType('resource')
        .filter(entry => entry.startTime >= start && new URL(entry.name).pathname.startsWith('/api/'))
        .map(entry => ({
          endpoint: new URL(entry.name).pathname.split('/').at(-1),
          start_ms: Math.round(entry.startTime - start),
          duration_ms: Math.round(entry.duration)
        }));
    });
    console.log('Warm Reader requests', JSON.stringify(requests));
  }
  expect(navigationMs).toBeLessThan(navigationBudgetMs);
  expect(searchMs).toBeLessThan(300);
  await page.screenshot({path: 'test-results/reader-scale.png'});

  // #323: Go to while the Reader is still coming up from Translate near 19,500 is where the Reader settles,
  // even when the Reader's own window at 19,500 arrives after Go to's.
  await page.getByRole('button', {name: 'Translate', exact: true}).click();
  await expect(page.getByRole('textbox', {name: 'Translation passage 19500', exact: true})).toBeInViewport();
  let letGo = () => {};
  const held = new Promise<void>(resolve => {
    letGo = resolve;
  });
  let windows = 0;
  await page.route(`**/editions/${edition}/reading-window`, async route => {
    if (windows++ === 0) await held;
    await route.continue();
  });
  await read.click();
  await expect.poll(() => windows).toBeGreaterThan(0);
  await page.keyboard.press('ControlOrMeta+p');
  const go = page.getByRole('combobox', {name: 'Search', exact: true});
  await expect(go).toBeFocused();
  await go.fill('1');
  await expect(page.getByRole('option', {name: /^Passage 1\b/})).toBeVisible();
  await go.press('Enter');
  await expect(go).toHaveCount(0);
  letGo();
  const first = page.locator('.reading-unit[data-segment="1"]');
  await expect(first).toBeInViewport({timeout: 10000});
  await page.waitForTimeout(1000);
  await expect(first).toBeInViewport();
  await first.hover();
  await first.getByRole('button', {name: 'Edit passage', exact: true}).click();
  await expect(page.getByRole('textbox', {name: 'Translation passage 1', exact: true})).toBeFocused();
});
