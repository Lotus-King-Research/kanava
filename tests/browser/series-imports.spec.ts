import {test, expect} from '@playwright/test';
import {readdir, readFile} from 'node:fs/promises';
import {join} from 'node:path';
import {goToPassage, showRail, textReady, newProject} from './navigation_helpers';
import {openPublish} from './view_helpers';

const cases = [
  {adapter: 'tashi-v1', pairs: 117, notes: 80},
  {adapter: 'pearls-v1', pairs: 674, notes: 2597},
  {adapter: 'root-v1', pairs: 2667, notes: 0}
];
const headers = {'X-Kanava-Client': 'agent-cli'};
for (const example of cases)
  test(`actual ${example.adapter}: prepared file imports, retains structure and reads through closing material`, async ({
    page
  }) => {
    test.setTimeout(240000);
    const folder = process.env.KANAVA_SERIES_DIR;
    test.skip(!folder, 'Set KANAVA_SERIES_DIR to the three prepared original-source packages.');
    let file = '',
      input: any;
    for (const name of await readdir(folder!)) {
      if (!name.endsWith('.json')) continue;
      const candidate = JSON.parse(await readFile(join(folder!, name), 'utf8'));
      if (candidate.manifest?.adapter === example.adapter) {
        file = join(folder!, name);
        input = candidate;
        break;
      }
    }
    expect(file).toBeTruthy();
    expect(input.manifest.pair_ids).toHaveLength(example.pairs);
    const errors: string[] = [];
    page.on('pageerror', e => errors.push(e.message));
    await page.goto('/');
    await newProject(page, 'Completed work');
    const dialog = page.getByRole('dialog', {name: 'New project', exact: true});
    await dialog.getByLabel('Completed-work file', {exact: true}).setInputFiles(file);
    await dialog.getByRole('button', {name: 'Inspect file', exact: true}).click();
    await expect(dialog.getByRole('button', {name: 'Import', exact: true})).toBeEnabled({timeout: 60000});
    await expect(dialog).toContainText(`${example.pairs} pairs`);
    await expect(dialog).toContainText('No translation or review queued.');
    await dialog.getByRole('button', {name: 'Import', exact: true}).click();
    await expect(dialog).toHaveCount(0, {timeout: 120000});
    await textReady(page);
    const pid = await page.locator('#app').getAttribute('data-project');
    const eid = await page.getByLabel('Translation edition', {exact: true}).inputValue();
    const projectResponse = await page.request.get(`/api/projects/${pid}`);
    expect(projectResponse.ok()).toBeTruthy();
    const project = await projectResponse.json();
    expect(project.editions).toHaveLength(1);
    const noteResponse = await page.request.get(`/api/projects/${pid}/annotations`);
    expect(noteResponse.ok()).toBeTruthy();
    const notes = await noteResponse.json();
    if (example.notes) expect(notes).toHaveLength(example.notes);
    else expect(notes.length).toBeGreaterThanOrEqual(513);
    const rail = await showRail(page);
    expect(await rail.innerText()).toBeTruthy();
    if (example.adapter === 'tashi-v1') {
      const image = page.locator('.pair-row[data-segment="2"] img').first();
      await expect(image).toBeVisible();
      await expect.poll(() => image.evaluate((n: HTMLImageElement) => n.naturalWidth)).toBeGreaterThan(0);
      const response = await page.request.get(`/api/editions/${eid}/segments/2`);
      const data = await response.json();
      expect(data.segment.source_text).toBe('');
      expect(data.head).toBeNull();
      expect(data.ready).toBe(false);
      await page.screenshot({path: 'test-results/series-tashi-source-image.png'});
    }
    const last = example.pairs;
    await goToPassage(page, last);
    const row = page.locator(`.pair-row[data-segment="${last}"]`);
    await expect(row).toBeVisible();
    const finalResponse = await page.request.get(`/api/editions/${eid}/segments/${last}`);
    expect(finalResponse.ok()).toBeTruthy();
    const final = await finalResponse.json();
    await expect(row.getByRole('textbox', {name: `Translation passage ${last}`, exact: true})).toHaveText(
      final.draft.text
    );
    expect(final.head).toBeNull();
    expect(final.ready).toBe(false);
    await page.getByRole('button', {name: 'Read', exact: true}).click();
    await expect(page.locator('#app')).toHaveAttribute('data-view', 'reader');
    await goToPassage(page, last);
    await expect(page.locator(`.reading-unit[data-segment="${last}"] .target-text`)).toHaveText(
      final.draft.text
    );
    await page.reload();
    await textReady(page);
    await expect(page.locator('#app')).toHaveAttribute('data-project', pid!);
    const jobs = await (await page.request.get(`/api/projects/${pid}/jobs`)).json();
    expect(jobs).toHaveLength(0);
    await page.screenshot({path: `test-results/series-${example.adapter}-closing.png`});
    if (example.adapter === 'tashi-v1') {
      const response = await page.request.post(`/api/projects/${pid}/publication-preview`, {
        headers,
        data: {
          source_edition_id: project.source_editions[0].source_edition_id,
          translation_edition_id: eid,
          layout: 'target_source',
          mode: 'draft',
          annotation_types: ['editorial']
        }
      });
      expect(response.ok(), await response.text()).toBeTruthy();
      const preview = await response.json();
      expect(preview.html).toContain('data:image/png;base64,');
      expect(preview.html).not.toContain('![Native Sanskrit title');
      const publication = await openPublish(page);
      await publication.getByLabel('Editorial comments', {exact: true}).check();
      const files = publication.getByRole('group', {name: 'Files', exact: true});
      await files.getByLabel('HTML', {exact: true}).check();
      await files.getByLabel('PDF', {exact: true}).uncheck();
      await publication.getByRole('button', {name: 'Create publication', exact: true}).click();
      await expect(publication.getByRole('status')).toHaveText('Publication saved.', {timeout: 90000});
      const frame = publication.frameLocator('iframe');
      await expect(frame.locator('.unit')).toHaveCount(117);
      const printedImage = frame.locator('img').first();
      await expect(printedImage).toBeVisible();
      await expect
        .poll(() => printedImage.evaluate((n: HTMLImageElement) => n.naturalWidth))
        .toBeGreaterThan(0);
      await page.screenshot({path: 'test-results/series-tashi-publication-image.png'});
    }
    expect(errors).toEqual([]);
  });
