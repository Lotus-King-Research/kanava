import {chooseProject} from './navigation_helpers';
import {test, expect} from '@playwright/test';
import {writeFile} from 'node:fs/promises';

// Independent file rendering and the publication workbench exercise the same retained document.
test('all five HTML, DOCX and PDF layouts render from frozen text with offline Tibetan fonts', async ({page, browser}) => {
  test.setTimeout(90000);
  const headers = {'X-Kanava-Client': 'local'};
  const projects = await (await page.request.get('/api/projects')).json();
  const project = projects.find((p: {title: string}) => p.title === 'Typography and editing fixture');
  const detail = await (await page.request.get(`/api/projects/${project.project_id}`)).json();
  const source = detail.source_editions.find((s: {is_original: boolean}) => s.is_original);
  const edition = detail.editions.find((e: {source_edition_id: string; purpose: string}) => e.source_edition_id === source.source_edition_id && e.purpose === 'close');
  for (let segment = 1; segment <= 4; segment++) {
    const response = await page.request.post(`/api/source-editions/${source.source_edition_id}/phonetics/${segment}/generate`, {headers});
    expect(response.ok()).toBeTruthy();
  }
  const standalone = await browser.newContext({offline: true, viewport: {width: 1100, height: 1000}});
  const preview = await standalone.newPage();
  try {
    for (const layout of ['target', 'target_phonetics', 'target_phonetics_source', 'source', 'target_source']) {
      const response = await page.request.post(`/api/projects/${project.project_id}/publication-documents`, {
        headers: {...headers, 'X-Operation-ID': `browser-publication-${layout}`},
        data: {source_edition_id: source.source_edition_id, translation_edition_id: layout === 'source' ? null : edition.translation_edition_id, layout, mode: 'draft'},
      });
      expect(response.ok(), await response.text()).toBeTruthy(); const document = await response.json();
      const rendered = await page.request.post(`/api/projects/${project.project_id}/publications`, {
        headers: {...headers, 'X-Operation-ID': `browser-render-${layout}`}, data: {document_id: document.document_id, formats: ['html', 'text', 'markdown', 'docx', 'pdf']},
      });
      expect(rendered.ok(), await rendered.text()).toBeTruthy(); const publication = await rendered.json();
      const word = await page.request.get(`/api/publications/${publication.publication_id}/outputs/docx`);
      expect(word.ok()).toBeTruthy();
      expect(word.headers()['content-type']).toContain('wordprocessingml');
      await writeFile(`test-results/publication-${layout}.docx`, await word.body());
      const pdf = await page.request.get(`/api/publications/${publication.publication_id}/outputs/pdf`);
      expect(pdf.ok()).toBeTruthy();
      await writeFile(`test-results/publication-${layout}.pdf`, await pdf.body());
      const output = await page.request.get(`/api/publications/${publication.publication_id}/outputs/html`);
      expect(output.headers()['content-disposition']).toContain('attachment');
      const html = await output.text();
      await writeFile(`test-results/publication-${layout}.html`, html);
      await preview.goto('about:blank'); await preview.setContent(html); await preview.evaluate(() => document.fonts.ready);
      await expect(preview.locator('.unit')).toHaveCount(4);
      for (let index = 0; index < 4; index++) {
        const unit = preview.locator('.unit').nth(index);
        const original = document.units[index];
        if (layout !== 'source') expect(await unit.locator('.target').textContent()).toBe(original.target_text);
        if (layout.includes('phonetics')) expect(await unit.locator('.phonetic').textContent()).toBe(original.phonetic_text);
        if (layout === 'source' || layout.endsWith('_source')) {
          expect(await unit.locator('.source').textContent()).toBe(original.source_text);
          expect(await preview.evaluate(() => document.fonts.check('24px "Noto Serif Tibetan"', 'བོད་ ཡིག།'))).toBeTruthy();
        }
      }
      expect(await preview.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBeTruthy();
      await expect(preview.getByText(/Draft publication/)).toBeVisible();
      await expect(preview.locator('.unit-state')).toHaveCount(0);
      if (layout === 'target_phonetics_source') await preview.screenshot({path: 'test-results/publication-three-lines.png'});
    }
  } finally { await standalone.close(); }
});

test('publication GUI saves current text, keeps old previews, gates final, and exposes print typography', async ({page}) => {
  test.setTimeout(90000);
  await page.goto('/');
  await chooseProject(page, /Typography and editing fixture/);
  const editor = page.getByRole('textbox', {name: 'Translation passage 1', exact: true});
  await editor.fill('The exact draft at publication time.');
  await page.getByRole('button', {name: 'Publish', exact: true}).click();
  const modal = page.getByRole('dialog', {name: 'Publish', exact: true});
  await modal.getByRole('group', {name: 'Files', exact: true}).getByLabel('Word', {exact: true}).uncheck();
  await modal.getByRole('group', {name: 'Files', exact: true}).getByLabel('PDF', {exact: true}).uncheck();
  await modal.getByRole('button', {name: 'Publication typography'}).click();
  const typography = page.getByRole('dialog', {name: 'Publication typography', exact: true});
  await expect(typography.getByLabel('Edit appearance for')).toHaveValue('publication');
  await typography.locator('[data-parameter="target-size"] input[type="number"]').fill('22');
  await typography.locator('[data-parameter="target-size"] input[type="number"]').press('Tab');
  await typography.getByRole('button', {name: 'Close', exact: true}).click();
  await modal.getByRole('button', {name: 'Create publication', exact: true}).click();
  await expect(modal.getByRole('status')).toHaveText('Publication saved.', {timeout: 45000});
  const preview = modal.frameLocator('iframe');
  await expect(preview.locator('.unit .target').first()).toHaveText('The exact draft at publication time.');
  await expect(preview.locator('.unit .target').first()).toHaveCSS('font-size', '22px');
  await expect(preview.locator('.unit .source')).toHaveCount(4);
  const firstText = modal.getByRole('link', {name: 'Text', exact: true}); const firstURL = await firstText.getAttribute('href');
  const downloadPromise = page.waitForEvent('download'); await firstText.click();
  const download = await downloadPromise; expect(download.suggestedFilename()).toMatch(/\.txt$/);
  await modal.getByLabel('Publication status').selectOption('final');
  await expect(modal.locator('.publication-result h3')).toHaveText('Final preview · Translation + Tibetan');
  await expect(preview.locator('.draft-status,.unit-state')).toHaveCount(0);
  await expect(modal.locator('.publication-result').getByText(/checks need attention/)).toBeVisible();
  await expect(modal.getByRole('link', {name: 'Text', exact: true})).toHaveCount(0);
  await modal.getByRole('button', {name: 'Create publication', exact: true}).click();
  await expect(modal.getByRole('status')).toContainText('Final');
  await expect(modal.getByRole('alert').getByText(/checks need attention/)).toBeVisible();
  await modal.locator('.publication-history-item').filter({hasText: 'Draft'}).first().click();
  await expect(modal.getByRole('link', {name: 'Text', exact: true})).toHaveAttribute('href', firstURL!);
  await expect(preview.locator('.draft-status')).toBeVisible();
  await modal.getByLabel('Layout', {exact: true}).selectOption('source');
  await expect(modal.getByLabel('Translation edition', {exact: true})).toBeDisabled();
  await modal.getByRole('button', {name: 'Create publication', exact: true}).click();
  await expect(modal.getByRole('status')).toHaveText('Publication saved.', {timeout: 45000});
  await expect(preview.locator('.unit .source')).toHaveCount(4); await expect(preview.locator('.unit .target')).toHaveCount(0);
  await expect(modal.locator('.publication-result h3')).toHaveText('Final · Tibetan');
  await page.screenshot({path: 'test-results/publication-workspace.png'});
  await modal.getByRole('button', {name: 'Close', exact: true}).click();
  await editor.fill('A later draft does not change that publication.');
  await page.getByRole('button', {name: 'Publish', exact: true}).click();
  await modal.locator('.publication-history-item').filter({hasText: 'Draft'}).first().click();
  await expect(preview.locator('.unit .target').first()).toHaveText('The exact draft at publication time.');
  // Restore the shared editing fixture; subsequent memory tests intentionally inspect its latest draft.
  await modal.getByRole('button', {name: 'Close', exact: true}).click();
  await editor.fill('Tibetan text.');
  await expect(page.locator('.segment-row').first().locator('.save-status')).toHaveAttribute('data-activity','saved');
});
