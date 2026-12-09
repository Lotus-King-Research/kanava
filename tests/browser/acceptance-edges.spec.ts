import {chooseProject, goToPassage, menuCommand} from './navigation_helpers';
import {test, expect} from '@playwright/test';
const headers = {'X-Kanava-Client': 'kanava-local-v1'};

test('context overflow retains full source, editable drafts and explicit resume after reload', async ({
  page
}) => {
  const response = await page.request.post('/__test/context/overflow', {headers});
  expect(response.ok()).toBeTruthy();
  const p = await response.json();
  expect(p.subprocesses_started).toBe(0);
  await page.goto('/');
  await chooseProject(page, new RegExp(p.project.title));
  const target = page.getByRole('textbox', {name: 'Translation passage 1', exact: true});
  await target.fill('Still editable: 🪷 e\u0301');
  await expect(page.locator('[data-segment="1"] .save-status')).toHaveAttribute('data-activity', 'saved');
  await menuCommand(page, 'Processing');
  const card = page.locator(`[data-job="${p.job_id}"]`);
  await expect(card).toContainText('Blocked · passage too long');
  await expect(card).toContainText('The passage, glossary, and guidelines exceed the model’s context limit.');
  // A reload restores the place that was open, over the text that kept the draft.
  await page.reload();
  await expect(page.getByRole('region', {name: 'Processing', exact: true})).toBeVisible();
  await page.keyboard.press('Escape');
  await expect(target).toHaveText('Still editable: 🪷 e\u0301');
  await menuCommand(page, 'Processing');
  await expect(card).toContainText('Blocked · passage too long');
  await card.getByRole('button', {name: 'Resume', exact: true}).click();
  await expect(card).toContainText('Waiting');
  const version = p.source_edition.active_text_version_id;
  const source = (await (await page.request.get(`/api/sources/${version}`)).json()).version;
  expect(source.source_sha256).toBe(p.source_sha256);
  expect(Array.from(source.source_text).length).toBe(p.source_scalars);
  await page.keyboard.press('Escape');
  await expect(page.getByRole('region', {name: 'Processing', exact: true})).toHaveCount(0);
  await expect(target).toHaveText('Still editable: 🪷 e\u0301');
});

const typography = [
  {
    name: 'compact',
    values: {
      'bo-size': 16,
      'bo-leading': 1.65,
      'bo-weight': 100,
      'target-size': 14,
      'target-leading': 1.3,
      'source-width': 25,
      'gutter': 16
    }
  },
  {
    name: 'large-open',
    values: {
      'bo-size': 40,
      'bo-leading': 3,
      'bo-weight': 900,
      'target-size': 32,
      'target-leading': 2.4,
      'source-width': 70,
      'gutter': 16
    }
  },
  {
    name: 'large-dense',
    values: {
      'bo-size': 40,
      'bo-leading': 1.65,
      'bo-weight': 900,
      'target-size': 32,
      'target-leading': 1.3,
      'source-width': 48,
      'gutter': 96
    }
  }
];
for (const profile of typography)
  test(`mixed Tibetan stacks retain exact editable text at ${profile.name} bounds`, async ({page}) => {
    const response = await page.request.post('/__test/typography/boundaries', {headers});
    expect(response.ok()).toBeTruthy();
    const p = await response.json(),
      pid = p.project.project_id;
    const pref = await page.request.put('/api/appearance/preferences', {
      headers,
      data: {
        project_id: pid,
        layer: 'project',
        expected_version: 0,
        data: {values: profile.values}
      }
    });
    expect(pref.ok()).toBeTruthy();
    await page.goto('/');
    await chooseProject(page, new RegExp(p.project.title));
    await goToPassage(page, 2);
    const row = page.locator('[data-segment="2"]'),
      source = row.locator('.source-text');
    const target = page.getByRole('textbox', {name: 'Translation passage 2', exact: true});
    const text = 'Āḥ Hūṃ — 🪷 e\u0301\nAn exact retained line.';
    await target.fill(text);
    await expect(row.locator('.save-status')).toHaveAttribute('data-activity', 'saved');
    await expect(source).toHaveCSS('font-size', `${profile.values['bo-size']}px`);
    expect(await source.textContent()).toBe(p.passages[1]);
    for (const surface of [source, target]) {
      const size = await surface.evaluate(node => ({client: node.clientWidth, scroll: node.scrollWidth}));
      expect(size.client).toBeGreaterThan(0);
      expect(size.scroll).toBeLessThanOrEqual(size.client + 1);
    }
    await page.getByRole('button', {name: 'Read', exact: true}).click();
    await expect(page.getByRole('button', {name: 'Read', exact: true})).toHaveAttribute(
      'aria-current',
      'page'
    );
    await goToPassage(page, 2);
    await expect(page.locator('.reading-unit[data-segment="2"] .target-text')).toHaveText(text);
    await page.screenshot({path: `test-results/typography-boundary-${profile.name}.png`});
    await page.getByRole('button', {name: 'Translate', exact: true}).click();
    await expect(target).toHaveText(text);
    await page.reload();
    await expect(target).toHaveText(text);
    expect(await source.textContent()).toBe(p.passages[1]);
  });
