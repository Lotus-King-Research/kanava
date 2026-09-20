import {chooseProject, showNavigation} from './navigation_helpers';
import {test, expect} from '@playwright/test';
import {writeFile} from 'node:fs/promises';
import {cpus, platform, release, totalmem} from 'node:os';

test('100-project corpus reads 20,000 passages continuously with a bounded DOM and warm navigation', async ({page}) => {
  test.setTimeout(120000);
  const response = await page.request.post('/__test/reader/scale', {headers: {'X-Kanava-Client': 'scale-fixture'}, timeout: 60000});
  expect(response.ok(), await response.text()).toBeTruthy(); const fixture = await response.json();
  expect(fixture.scale.library_projects).toBeGreaterThanOrEqual(100); expect(fixture.scale.segments).toBe(20000); expect(fixture.scale.source_scalars).toBeGreaterThanOrEqual(1900000);
  await page.goto('/'); await page.getByRole('searchbox', {name: 'Search projects', exact: true}).fill('Long reading');
  await chooseProject(page, /Long reading acceptance fixture/);
  await page.getByRole('button', {name: 'Reader', exact: true}).click();
  await showNavigation(page); await page.getByLabel('Go to passage').fill('1'); await page.getByRole('button', {name: 'Go', exact: true}).click();
  await expect(page.locator('.reading-unit[data-segment="1"] .source-text')).toBeVisible();
  await showNavigation(page); await page.getByLabel('Go to passage').fill('19500'); await page.getByRole('button', {name: 'Go', exact: true}).click();
  const last = page.locator('.reading-unit[data-segment="19500"]'); await expect(last.locator('.source-text')).toContainText('19500');
  await expect(last.locator('.source-text')).toBeVisible();
  expect(await page.locator('.reading-unit').count()).toBeLessThan(120);
  await page.locator('.text-scroll').evaluate(node => { node.scrollTop += 2200; });
  await expect.poll(() => page.locator('.reader-position').textContent()).not.toContain('19500 of');
  expect(await page.locator('.reading-unit').count()).toBeLessThan(120);
  await showNavigation(page); await page.getByLabel('Go to passage').fill('19500'); await page.getByRole('button', {name: 'Go', exact: true}).click();
  await last.getByRole('button', {name: 'Edit passage', exact: true}).click();
  await expect(page.getByRole('textbox', {name: 'Translation passage 19500', exact: true})).toBeFocused();
  const editor = page.getByRole('textbox', {name: 'Translation passage 19500', exact: true});
  await editor.fill('A retained scale-test draft.');
  await editor.evaluate(node => { const samples: number[] = []; (window as unknown as {typingSamples: number[]}).typingSamples = samples;
    let start = 0; node.addEventListener('beforeinput', () => { start = performance.now(); });
    node.addEventListener('input', () => { const began = start; requestAnimationFrame(() => samples.push(performance.now() - began)); }); });
  await editor.press('End'); await page.keyboard.type(' Measured.', {delay: 20});
  await expect.poll(() => page.evaluate(() => (window as unknown as {typingSamples: number[]}).typingSamples.length)).toBe(10);
  const typingMs = await page.evaluate(() => (window as unknown as {typingSamples: number[]}).typingSamples);
  const selectionMs = await editor.evaluate(node => new Promise<number>(resolve => { const start = performance.now();
    document.addEventListener('selectionchange', () => requestAnimationFrame(() => resolve(performance.now() - start)), {once: true});
    const range = document.createRange(); range.setStart(node.firstChild!, 2); range.setEnd(node.firstChild!, 10); const selection = getSelection()!; selection.removeAllRanges(); selection.addRange(range); }));
  expect(Math.max(...typingMs)).toBeLessThan(50); expect(selectionMs).toBeLessThan(50);
  const edition = await page.getByLabel('Translation edition', {exact: true}).inputValue();
  await page.getByRole('button', {name: 'Reader', exact: true}).click();
  await expect(page.locator('.reading-unit[data-segment="19500"] .target-text')).toHaveText('A retained scale-test draft. Measured.');
  const searchStart = performance.now();
  const index = await page.request.get(`/api/editions/${edition}/reading-index?query=scale-test&scope=target`);
  const searchMs = performance.now() - searchStart;
  expect((await index.json()).items.map((i: {segment_id: number}) => i.segment_id)).toEqual([19500]);
  await page.getByRole('button', {name: 'Editor', exact: true}).click();
  // Start from a completed warm view, rather than timing a second switch
  // while the first view is still loading the 20,000-passage index.
  await expect(page.getByRole('textbox', {name: 'Translation passage 19500', exact: true})).toHaveText('A retained scale-test draft. Measured.');
  await expect(page.getByRole('textbox', {name: 'Translation passage 19500', exact: true})).toBeInViewport();
  const start = performance.now(); await page.getByRole('button', {name: 'Reader', exact: true}).click();
  // Assertion retry backoff can add a second after the text has rendered.
  // Observe the first animation frame containing the exact requested text.
  await page.waitForFunction(() => document.querySelector('.reading-unit[data-segment="19500"] .target-text')?.textContent === 'A retained scale-test draft. Measured.', null, {timeout: 10000});
  const navigationMs = performance.now() - start;
  const proof = {fixture: fixture.scale, machine: {platform: platform(), release: release(), cpu: cpus()[0].model, memory_gb: totalmem()/1024**3}, conditions: 'Warm local storage, bundled browser fonts and a fully rendered editor; acquisition and first load excluded. Navigation includes button interaction and animation-frame observation of the exact retained reader text.', warm_navigation_ms: navigationMs, literal_search_ms: searchMs, typing_to_frame_ms: typingMs, selection_to_frame_ms: selectionMs, mounted_rows: await page.locator('.reading-unit').count()};
  await writeFile('test-results/reader-scale.json', JSON.stringify(proof, null, 2)+'\n');
  expect(navigationMs).toBeLessThan(1000); expect(searchMs).toBeLessThan(300);
  await page.screenshot({path: 'test-results/reader-scale.png'});
});
