import {test, expect, type APIResponse, type Response} from '@playwright/test';
import {readFile} from 'node:fs/promises';
import {chooseProject, goToPassage, showRail, menuCommand, newProject} from './navigation_helpers';
import {openPublish} from './view_helpers';

const headers = {'X-Kanava-Client': 'agent-cli'};
for (const actual of [false, true]) {
  test(`${actual ? 'actual pinned Blazing Lamp' : 'completed package'}: native editor, notes, reader, guarded reload and draft publication`, async ({
    page
  }) => {
    test.setTimeout(120000);
    test.skip(
      actual && !process.env.KANAVA_BLAZING_PACKAGE,
      'Set KANAVA_BLAZING_PACKAGE for actual-book proof.'
    );
    const input = JSON.parse(
      await readFile(
        actual ? process.env.KANAVA_BLAZING_PACKAGE! : 'tests/fixtures/completed-work.json',
        'utf8'
      )
    );
    let response: APIResponse | Response;
    if (actual) {
      // Exercise the real prepared file through the normal Library dialog, without route mocks.
      await page.goto('/');
      await newProject(page, 'Completed work');
      const importer = page.getByRole('dialog', {name: 'New project', exact: true});
      await importer
        .getByLabel('Completed-work file', {exact: true})
        .setInputFiles(process.env.KANAVA_BLAZING_PACKAGE!);
      await importer.getByRole('button', {name: 'Inspect file', exact: true}).click();
      const importButton = importer.getByRole('button', {name: 'Import', exact: true});
      await expect(importButton).toBeEnabled();
      const received = page.waitForResponse(
        r => r.url().endsWith('/api/completed-packages/import') && r.request().method() === 'POST'
      );
      await importButton.click();
      response = await received;
      await expect(importer).toHaveCount(0);
    } else {
      response = await page.request.post('/api/completed-packages/import', {
        headers,
        data: {operation_id: 'completed-browser', package: input}
      });
    }
    expect(response.ok(), await response.text()).toBeTruthy();
    const imported = await response.json();
    const initial = await (await page.request.get(`/api/editions/${imported.edition_id}/segments/1`)).json();
    const errors: string[] = [];
    page.on('pageerror', e => errors.push(e.message));
    await page.goto('/');
    await chooseProject(page, input.manifest.title);
    const first = page.getByRole('textbox', {name: 'Translation passage 1', exact: true});
    await expect(first).toHaveText(initial.draft.text.trim());
    const rail = await showRail(page);
    await expect(rail).toContainText(actual ? 'Tantra of the Blazing Lamp' : 'Tibetan.');
    const sid = actual ? 6 : 2;
    await goToPassage(page, sid);
    const row = page.locator(`.pair-row[data-segment="${sid}"]`);
    await row.hover();
    await row.getByRole('button', {name: 'Review', exact: true}).click();
    const note = page
      .locator('#passage-inspector .conv-thread')
      .filter({hasText: actual ? 'T-001' : 'N-1'})
      .first();
    await expect(note).toBeVisible();
    await expect(note.locator('.conv-who').first()).toContainText('Imported evidence');
    await expect(note.locator('strong').first()).toHaveText('Id');
    if (actual) {
      await goToPassage(page, 2);
      const supplement = page.locator('.pair-row[data-segment="2"]');
      await supplement.hover();
      // Navigation updates the already-open conversation; clicking its toggle would close it.
      await expect(page.locator('#passage-inspector .inspector-header .pane-title')).toHaveText('Passage 2');
      const evidence = page.locator('#passage-inspector .conv-thread .note-evidence').first();
      await evidence.locator('summary').click();
      await expect(evidence.locator('img')).toBeVisible();
      await expect
        .poll(() => evidence.locator('img').evaluate((img: HTMLImageElement) => img.naturalWidth))
        .toBeGreaterThan(0);
      await page.screenshot({path: 'test-results/completed-blazing-note.png'});
    }
    await goToPassage(page, 1);
    await first.fill(initial.draft.text + ' Local edit proof.');
    await page.getByRole('button', {name: 'Read', exact: true}).click();
    const reader = page.locator('.reading-unit[data-segment="1"]');
    await expect(reader.locator('.target-text')).toHaveText(initial.draft.text + ' Local edit proof.');
    await page.reload();
    await expect(reader.locator('.target-text')).toHaveText(initial.draft.text + ' Local edit proof.');
    await reader.getByRole('button', {name: 'Edit passage', exact: true}).click();
    await expect(first).toBeFocused();
    const state = await (await page.request.get(`/api/editions/${imported.edition_id}/segments/1`)).json();
    expect(state.head).toBeNull();
    expect(state.ready).toBe(false);
    const conflict = await page.request.put(`/api/editions/${imported.edition_id}/segments/1/draft`, {
      headers,
      data: {
        client_id: 'browser-proof',
        operation_id: 'stale-' + actual,
        expected_sequence: 1,
        expected_parent_revision: 0,
        text: 'Stale overwrite'
      }
    });
    expect(conflict.status()).toBe(409);
    const modal = await openPublish(page);
    const files = modal.getByRole('group', {name: 'Files', exact: true});
    await files.getByLabel('HTML', {exact: true}).check();
    await files.getByLabel('PDF', {exact: true}).uncheck();
    await modal
      .getByRole('group', {name: 'Include notes', exact: true})
      .getByLabel('Editorial comments', {exact: true})
      .check();
    await modal.getByRole('button', {name: 'Create publication', exact: true}).click();
    await expect(modal.getByRole('status')).toHaveText('Publication saved.', {timeout: 60000});
    const preview = modal.frameLocator('iframe');
    await expect(preview.locator('.unit')).toHaveCount(imported.pairs);
    await expect(preview.locator('.notes ol > li')).toHaveCount(actual ? 73 : 1);
    await expect(preview.locator('.note-calls a').first()).toHaveAttribute('href', /^#note-/);
    await expect(preview.locator('.unit .target').first()).toHaveText(
      initial.draft.text + ' Local edit proof.'
    );
    await page.screenshot({path: `test-results/completed-${actual ? 'blazing' : 'fixture'}-publication.png`});
    // Notes opens over Publish, as every place opens over the mode on screen.
    await menuCommand(page, 'Notes');
    await expect(
      page.getByRole('region', {name: 'Notes', exact: true}).locator('.thread-pane')
    ).toBeVisible();
    expect(errors).toEqual([]);
    const jobs = await (await page.request.get(`/api/projects/${imported.project_id}/jobs`)).json();
    expect(jobs.filter((job: {kind: string}) => job.kind !== 'publication')).toHaveLength(0);
  });
}
