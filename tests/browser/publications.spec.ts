import {test, expect} from '@playwright/test';
import {writeFile} from 'node:fs/promises';

// These exercise exported documents, separately from the forthcoming publication workbench.
test('all five HTML and PDF layouts render from frozen text with offline Tibetan fonts', async ({page, browser}) => {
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
        headers: {...headers, 'X-Operation-ID': `browser-render-${layout}`}, data: {document_id: document.document_id, formats: ['html', 'text', 'markdown', 'pdf']},
      });
      expect(rendered.ok(), await rendered.text()).toBeTruthy(); const publication = await rendered.json();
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
      if (layout === 'target_phonetics_source') await preview.screenshot({path: 'test-results/publication-three-lines.png'});
    }
  } finally { await standalone.close(); }
});
