import {test, expect, type Page} from '@playwright/test';
import {
  chooseProject,
  goToPassage,
  menuCommand,
  openSettings,
  openProjectSettings,
  readingCommand
} from './navigation_helpers';
import {selectView} from './view_helpers';

// Stage 5 (#9): one bar, visible status, the outline rail, the Library as a desk, the quiet Reader,
// autosave and the translator's vocabulary. One test for each item of the issue's "Done when".
const headers = {'X-Kanava-Client': 'bar-and-desk-tests'};
async function rhythm(page: Page) {
  const p = await (await page.request.post('/__test/rhythm/project', {headers})).json();
  await page.goto('/');
  await chooseProject(page, new RegExp(p.project.title));
  return p;
}
async function alignment(page: Page) {
  const p = await (await page.request.post('/__test/alignment/project', {headers})).json();
  await page.goto('/');
  await chooseProject(page, new RegExp(p.project.title));
  await expect(page.getByRole('textbox', {name: 'Translation passage 1', exact: true})).toBeVisible();
  return p;
}
const bar = (page: Page) => page.locator('.app-bar');
const modes = (page: Page) => bar(page).getByRole('navigation', {name: 'Mode', exact: true});

test('switching to Read after Ready uses the new index for Contents', async ({page}) => {
  await page.clock.install();
  await rhythm(page);
  await page
    .getByRole('textbox', {name: 'Translation passage 2', exact: true})
    .press('ControlOrMeta+Alt+Enter');
  await expect(bar(page).locator('.bar-progress-text')).toHaveText('1 / 22 Ready');
  const reads: string[] = [];
  page.on('request', request => {
    const url = new URL(request.url());
    if (url.pathname.endsWith('/reading-index')) reads.push(url.searchParams.get('view') ?? 'refresh');
  });
  await selectView(page, 'reader');
  await page.clock.fastForward(1800);
  await expect(bar(page).locator('.bar-progress-text')).toHaveText('1 / 22 Ready');
  expect(reads).toEqual(['reader']);
});

test('one 52 px bar names the text, its edition and progress, and always marks the current place', async ({
  page,
  browser
}) => {
  const p = await rhythm(page);
  // One chrome height and a 4 px step, so its title has air under the window's top edge.
  expect((await bar(page).boundingBox())!.height).toBe(52);
  await expect(bar(page).locator('.bar-title-text')).toHaveText(p.project.title);
  await expect(bar(page).locator('.bar-subtitle')).toHaveText('A Bank of Clouds in the Sky');
  await expect(
    bar(page).getByRole('combobox', {name: 'Translation edition', exact: true}).locator('option:checked')
  ).toHaveText('Readable · en');
  await expect(bar(page).locator('.bar-progress-text')).toHaveText('0 / 22 Ready');
  // Progress follows a Ready decision, wherever it was made.
  const eid = await bar(page).getByRole('combobox', {name: 'Translation edition', exact: true}).inputValue();
  const ready = await page.request.post(`/api/editions/${eid}/segments/2/ready`, {
    headers: {...headers, 'X-Operation-Id': crypto.randomUUID()},
    data: {revision: 1, acknowledge_findings: true}
  });
  expect(ready.ok(), await ready.text()).toBeTruthy();
  await expect(bar(page).locator('.bar-progress-text')).toHaveText('1 / 22 Ready');
  // Translate · Read · Publish, the current one marked; Read says the text is still a draft.
  await expect(modes(page).getByRole('button')).toHaveText(['Translate', 'Read', 'Publish']);
  await expect(modes(page).getByRole('button', {name: 'Translate', exact: true})).toHaveAttribute(
    'aria-current',
    'page'
  );
  await expect(bar(page).locator('.bar-draft')).toBeHidden();
  await selectView(page, 'reader');
  await expect(bar(page).locator('.bar-draft')).toBeVisible();
  // Publish is a mode too: Esc stays in it, and Read takes the text back.
  const publish = page.getByRole('region', {name: 'Publish', exact: true});
  await modes(page).getByRole('button', {name: 'Publish', exact: true}).click();
  await expect(publish).toBeVisible();
  await expect(modes(page).getByRole('button', {name: 'Publish', exact: true})).toHaveAttribute(
    'aria-current',
    'page'
  );
  await expect(modes(page).getByRole('button', {name: 'Read', exact: true})).not.toHaveAttribute(
    'aria-current',
    'page'
  );
  // Publish chooses its editions in its own setup, so the bar leaves its edition picker out (weak spots E6).
  await expect(bar(page).getByRole('combobox', {name: 'Translation edition', exact: true})).toHaveCount(0);
  await page.keyboard.press('Escape');
  await expect(publish).toBeVisible();
  await modes(page).getByRole('button', {name: 'Read', exact: true}).click();
  await expect(publish).toBeHidden();
  await expect(modes(page).getByRole('button', {name: 'Read', exact: true})).toHaveAttribute(
    'aria-current',
    'page'
  );
  await expect(bar(page).getByRole('combobox', {name: 'Translation edition', exact: true})).toBeVisible();
  // Under a place no mode is lit; closing the place gives the mode back (weak spots E4).
  await menuCommand(page, 'Guidelines');
  await expect(page.locator('.fullscreen-view[data-view=guidelines]')).toBeVisible();
  await expect(modes(page).locator('[aria-current]')).toHaveCount(0);
  await page.getByRole('button', {name: 'Close Guidelines', exact: true}).click();
  await expect(page.locator('.fullscreen-view[data-view=guidelines]')).toHaveCount(0);
  await expect(modes(page).getByRole('button', {name: 'Read', exact: true})).toHaveAttribute(
    'aria-current',
    'page'
  );
  // Each thing once: Appearance only in Settings, one Project settings, and no Manage library.
  await expect(page.getByRole('button', {name: 'Appearance', exact: true})).toHaveCount(0);
  await page.getByRole('button', {name: 'Application menu', exact: true}).click();
  const menu = page.getByRole('menu', {name: 'Application menu', exact: true});
  const items = await menu
    .getByRole('menuitem')
    .evaluateAll(nodes => nodes.map(node => node.getAttribute('aria-label')));
  expect(new Set(items).size).toBe(items.length);
  expect(items).toContain('Project settings');
  expect(items).not.toContain('Manage library');
  await page.keyboard.press('Escape');
  // With no text open there is nothing to translate, read or publish.
  const context = await browser.newContext();
  const library = await context.newPage();
  await library.goto('/');
  await expect(library.getByRole('searchbox', {name: 'Search projects', exact: true})).toBeVisible();
  await expect(library.locator('.bar-modes button')).toHaveCount(0);
  await expect(library.getByRole('button', {name: 'Publish', exact: true})).toHaveCount(0);
  await context.close();
});

test('Check the AI connection names the provider it checked and does not vouch for another reviewer (#325)', async ({
  page
}) => {
  await rhythm(page);
  await page.route('**/api/execution/preflight', route =>
    route.fulfill({
      json: {
        schema_version: 1,
        cli_version: 'codex-cli 0.170.0',
        role: 'translation',
        provider: 'codex',
        review_provider: 'gemini'
      }
    })
  );
  await bar(page)
    .getByRole('button', {name: /^Processing/})
    .click();
  await page
    .getByRole('dialog', {name: 'Processing', exact: true})
    .getByRole('button', {name: 'Check the AI connection', exact: true})
    .click();
  await expect(page.locator('.notice').last()).toHaveText(
    'The translation AI is connected: Codex (codex-cli 0.170.0). Reviews use Gemini, which this check does not cover.'
  );
  await expect(page.locator('.notice', {hasText: 'The AI is connected'})).toHaveCount(0);
  // An unavailable review slot is not reported as covered (#386).
  await page.unroute('**/api/execution/preflight');
  await page.route('**/api/execution/preflight', route =>
    route.fulfill({
      json: {
        schema_version: 1,
        cli_version: 'codex-cli 0.170.0',
        role: 'translation',
        provider: 'codex',
        review_provider: null
      }
    })
  );
  await page
    .getByRole('dialog', {name: 'Processing', exact: true})
    .getByRole('button', {name: 'Check the AI connection', exact: true})
    .click();
  await expect(page.locator('.notice').last()).toHaveText(
    'The translation AI is connected: Codex (codex-cli 0.170.0). The review connection is unknown or unavailable, so this check does not cover reviews.'
  );
});

test('processing is visible at all times, and blocked work shows a chip with Retry', async ({page}) => {
  const p = await alignment(page);
  const chip = bar(page).getByRole('button', {name: /^Processing/});
  // The fixture's translation run waits: processing is switched off in the test library.
  await expect(chip).toHaveText(/Processing off/);
  await expect(chip).toHaveAttribute('data-tone', 'off');
  const retry = bar(page).getByRole('button', {name: 'Retry', exact: true});
  await expect(retry).toBeHidden();
  expect(
    (await (await page.request.post(`/__test/jobs/block/${p.project.project_id}`, {headers})).json()).blocked
  ).toBe(1);
  await expect(chip).toHaveText(/Blocked · rate limited/);
  await expect(chip).toHaveAttribute('data-tone', 'attention');
  await expect(retry).toBeVisible();
  // The popover says what happened and offers the same way on.
  await chip.click();
  const panel = page.getByRole('dialog', {name: 'Processing', exact: true});
  await expect(panel).toContainText('The AI service reported a usage limit.');
  await expect(panel.getByRole('button', {name: 'Retry', exact: true})).toBeVisible();
  await page.keyboard.press('Escape');
  await expect(panel).toBeHidden();
  await retry.click();
  await expect(page.getByText('Started the stopped work again.', {exact: true})).toBeVisible();
  await expect(chip).toHaveText(/Processing off/);
  await expect(retry).toBeHidden();
  // The history is a dialog, one line per run.
  await menuCommand(page, 'Processing');
  const history = page.getByRole('region', {name: 'Processing', exact: true});
  const line = history.locator('.run-card').first().locator('.run-line');
  await expect(line).toBeVisible();
  expect((await line.boundingBox())!.height).toBeLessThan(40);
  await expect(history).not.toContainText(/bounded|pipeline|\bjob\b/i);
});

test('one save state in the bar, edits save themselves, and no Save buttons remain for edits', async ({
  page,
  context
}) => {
  const p = await alignment(page);
  const save = bar(page).locator('.bar-save'),
    target = page.getByRole('textbox', {name: 'Translation passage 1', exact: true});
  await expect(save).toHaveText('Saved');
  let release!: () => void;
  const held = new Promise<void>(resolve => (release = resolve));
  await page.route('**/segments/1/draft', async route => {
    if (route.request().method() === 'PUT') await held;
    await route.continue();
  });
  await target.fill('A draft on its way.');
  await expect(save).toHaveText('Saving…');
  await expect(save).toHaveAttribute('data-state', 'saving');
  release();
  await expect(save).toHaveText('Saved');
  await page.unroute('**/segments/1/draft');
  // The library out of reach is Offline; back in reach, Saved.
  await context.setOffline(true);
  await expect(save).toHaveText('Offline');
  await context.setOffline(false);
  await expect(save).toHaveText('Saved');
  // Project details save as you type, and the bar follows.
  const manage = await openProjectSettings(page);
  await expect(manage.getByRole('button', {name: /^Save/})).toHaveCount(0);
  const card = manage.locator(`[data-project="${p.project.project_id}"]`);
  await expect(card).toBeVisible();
  const renamed = 'Renamed while typing ' + p.project.project_id;
  const patched = page.waitForResponse(
    r => r.url().endsWith(`/projects/${p.project.project_id}/management`) && r.request().method() === 'PATCH'
  );
  await card.getByLabel('Title', {exact: true}).fill(renamed);
  expect((await patched).ok()).toBeTruthy();
  await expect(bar(page).locator('.bar-title-text')).toHaveText(renamed);
  await page.keyboard.press('Escape');
  await expect(manage).toHaveCount(0);
  for (const command of ['Backups', 'Workspace']) {
    const modal = await openSettings(page, command);
    await expect(modal).toBeVisible();
    await expect(modal.getByRole('button', {name: /^Save/})).toHaveCount(0);
    await page.keyboard.press('Escape');
    await expect(modal).toHaveCount(0);
  }
});

test('the bar redrawn while a save runs still returns to Saved: switch edition from ⌘K, then open Glossary', async ({
  page
}) => {
  const p = await (await page.request.post('/__test/source/project', {headers})).json();
  expect(p.editions.length).toBeGreaterThan(1);
  await page.goto('/');
  await chooseProject(page, new RegExp(p.project.title));
  const save = () => bar(page).locator('.bar-save');
  await expect(save()).toHaveText('Saved');
  const palette = async (command: string) => {
    await page.keyboard.press('ControlOrMeta+k');
    const dialog = page.getByRole('dialog', {name: 'Search', exact: true});
    await expect(dialog).toBeVisible();
    await page.keyboard.type(command);
    await expect(dialog.getByRole('option').first()).toContainText(command);
    await page.keyboard.press('Enter');
    await expect(dialog).toBeHidden();
  };
  // Switching redraws the bar just as the edition choice is being saved; that save ends before the bar's next check.
  const edition = bar(page).getByRole('combobox', {name: 'Translation edition', exact: true}),
    before = await edition.inputValue();
  await palette('Edition: ');
  await expect(edition).not.toHaveValue(before);
  await expect(save()).toHaveText('Saved');
  await expect(save()).toHaveAttribute('data-state', 'saved');
  await palette('Glossary');
  await expect(page.getByRole('region', {name: 'Glossary', exact: true})).toBeVisible();
  await expect(save()).toHaveText('Saved');
  await expect(save()).toHaveAttribute('data-state', 'saved');
});

test('a left outline rail shows headings, a state map and position, and the navigator popover is gone', async ({
  page
}) => {
  await rhythm(page);
  await expect(page.getByRole('button', {name: 'Navigate passages', exact: true})).toHaveCount(0);
  const rail = page.getByRole('complementary', {name: 'Contents', exact: true});
  await expect(page.locator('.workbench-body')).toHaveAttribute('data-rail', 'column');
  await expect(rail.getByRole('navigation', {name: 'Headings', exact: true}).getByRole('button')).toHaveText([
    'A Bank of Clouds in the Sky'
  ]);
  await expect(rail.locator('.rail-position')).toHaveText('1 / 22');
  const map = rail.getByRole('slider', {name: 'Position in the text', exact: true});
  await expect(map).toHaveAttribute('aria-valuemax', '22');
  await expect(rail.locator('.rail-findings')).toHaveText(/^◆\s*1 passage with findings$/);
  // Arrow keys on the map settle into one jump, which Back returns from.
  await map.focus();
  for (let i = 0; i < 14; i++) await map.press('ArrowDown');
  await expect(map).toHaveAttribute('aria-valuetext', 'Passage 15 of 22');
  await expect(page.locator('.pair-row[data-segment="15"]')).toBeInViewport();
  await expect(rail.locator('.rail-position')).toHaveText('15 / 22');
  await page.goBack();
  await expect(rail.locator('.rail-position')).toHaveText('1 / 22');
  // Where the window is narrower the rail is a strip that opens over the text, and no line of it moves.
  await page.setViewportSize({width: 1280, height: 900});
  await expect(page.locator('.workbench-body')).toHaveAttribute('data-rail', 'strip');
  const first = page.locator('.pair-row[data-segment="2"] .target-text'),
    before = (await first.boundingBox())!;
  const toggle = rail.getByRole('button', {name: 'Contents', exact: true});
  await expect(rail.locator('.rail-legend')).toBeHidden();
  await toggle.click();
  await expect(toggle).toHaveAttribute('aria-expanded', 'true');
  await expect(rail.locator('.rail-legend')).toBeVisible();
  expect(await first.boundingBox()).toEqual(before);
  await page.keyboard.press('Escape');
  await expect(toggle).toHaveAttribute('aria-expanded', 'false');
  await expect(toggle).toBeFocused();
});

test('the Library opens with Continue, and every project shows both titles, summed progress with each edition under +, last activity and status', async ({
  page
}) => {
  const p = await rhythm(page);
  const saved = page.waitForResponse(
    r => r.url().includes('/editing-position') && r.request().method() === 'PUT'
  );
  await goToPassage(page, 12);
  await saved;
  await bar(page).locator('.bar-title').click();
  const library = page.getByRole('region', {name: 'Library', exact: true});
  const card = library.locator('.continue-card');
  await expect(card).toContainText(p.project.title);
  await expect(card).toContainText('A Bank of Clouds in the Sky');
  await expect(card.locator('.continue-place')).toContainText(/^Passage 1\d of 22 · Readable · en · /);
  const search = library.getByRole('searchbox', {name: 'Search projects', exact: true});
  await search.fill(p.project.title);
  await expect(library.locator('.library-continue')).toBeHidden();
  const row = library.locator(`tr.ledger-row[data-project="${p.project.project_id}"]`),
    entry = row.locator('.library-text');
  await expect(entry.locator('.library-english')).toHaveText('A Bank of Clouds in the Sky');
  // One line sums the current editions; + shows each edition in the same columns.
  await expect(row.locator('.col-text')).toContainText(' / 44');
  await expect(row.locator('.col-ready .ledger-ready')).toHaveText('0');
  await row.getByRole('button', {name: `Editions of ${p.project.title}`, exact: true}).click();
  const editions = library.locator('tr.ledger-edition:visible');
  await expect(editions).toHaveCount(2);
  await expect(editions.first()).toContainText('Readable translation · en');
  await expect(editions.first().locator('.col-text')).toContainText(' / 22');
  await expect(editions.first().locator('.col-ready .ledger-ready')).toHaveText('0');
  await expect(row.locator('.col-last')).not.toHaveText('—');
  await expect(row.locator('.library-status')).toHaveText(/Processing off|Idle/);
  // The ledger lines up with the row of tools.
  const tools = (await library.locator('.library-find').boundingBox())!,
    table = (await library.locator('.library-ledger').boundingBox())!;
  expect(Math.abs(tools.x - table.x)).toBeLessThan(1);
  expect(Math.abs(tools.x + tools.width - table.x - table.width)).toBeLessThan(1);
  // Creating is the Library's one action, and its dialog's button says what it creates.
  await library.getByRole('button', {name: 'New project', exact: true}).click();
  await expect(
    page
      .getByRole('dialog', {name: 'New project', exact: true})
      .getByRole('button', {name: 'Create project', exact: true})
  ).toBeVisible();
});

test('the Reader shows text only, with review state on demand, stanzas grouped, and a document-level draft mark', async ({
  page
}) => {
  await rhythm(page);
  await selectView(page, 'reader');
  const unit = (id: number) => page.locator(`.reading-unit[data-segment="${id}"]`),
    footer = unit(3).locator('.reading-unit-footer');
  await expect(footer).toHaveCSS('opacity', '0');
  await expect(footer).toHaveCSS('position', 'absolute');
  await unit(3).locator('.target-text').hover();
  await expect(footer).toHaveCSS('opacity', '1');
  // One state vocabulary with the editor (#2).
  await expect(footer.getByRole('button').first()).toHaveText('3 · Translated');
  // A passage's parts sit close; the lines of a stanza group; passages stand apart.
  const gap = (before: [number, string], after: [number, string]) =>
    page.evaluate(
      ([before, after]) => {
        const part = ([id, side]: [number, string]) =>
          document
            .querySelector(`.reading-unit[data-segment="${id}"] [data-reader-part="${side}"]`)!
            .getBoundingClientRect();
        return part(after).top - part(before).bottom;
      },
      [before, after] as const
    );
  await expect(unit(2).locator('[data-reader-part="source"]')).toBeVisible();
  await expect(unit(3).locator('[data-reader-part="source"]')).toBeVisible();
  const gaps = {
    inner: await gap([3, 'target'], [3, 'source']),
    line: await gap([2, 'source'], [3, 'target']),
    apart: 0
  };
  // Two prose paragraphs further on, once the Reader has them in view.
  await goToPassage(page, 19);
  await expect(unit(19).locator('[data-reader-part="source"]')).toBeVisible();
  await expect(unit(20).locator('[data-reader-part="target"]')).toBeVisible();
  gaps.apart = await gap([19, 'source'], [20, 'target']);
  expect(gaps.inner).toBeGreaterThanOrEqual(12);
  expect(gaps.inner).toBeLessThanOrEqual(16);
  expect(gaps.line).toBeGreaterThan(gaps.inner);
  expect(gaps.line).toBeLessThan(gaps.apart);
  expect(Math.round(gaps.apart)).toBe(40);
  // Review state shown: every passage's line joins the flow; the bar says the text is a draft.
  await readingCommand(page, 'Show review state');
  const shown = unit(19).locator('.reading-unit-footer');
  await expect(shown).toHaveCSS('position', 'static');
  await expect(shown).toHaveCSS('opacity', '1');
  await expect(bar(page).locator('.bar-draft')).toHaveText(/Draft/i);
});

test('reworded guidelines leave Ready as it is; a glossary change withdraws it and Read says draft again', async ({
  page
}) => {
  const p = await alignment(page);
  const eid = await bar(page).getByRole('combobox', {name: 'Translation edition', exact: true}).inputValue();
  for (const id of [1, 2, 3, 4]) {
    const ready = await page.request.post(`/api/editions/${eid}/segments/${id}/ready`, {
      headers: {...headers, 'X-Operation-Id': crypto.randomUUID()},
      data: {revision: 1, acknowledge_findings: true}
    });
    expect(ready.ok(), await ready.text()).toBeTruthy();
  }
  await selectView(page, 'reader');
  await expect(bar(page).locator('.bar-progress-text')).toHaveText('4 / 4 Ready');
  await expect(bar(page).locator('.bar-draft')).toBeHidden();
  const policy = `/api/policies/policy_${crypto.randomUUID().replaceAll('-', '')}`,
    house = {
      name: 'House style',
      scope: 'project',
      scope_id: p.project.project_id,
      guidelines: {style: 'Prefer plain words.'}
    };
  const save = (data: object) =>
    page.request.put(policy, {headers: {...headers, 'X-Operation-Id': crypto.randomUUID()}, data});
  // A new project guideline speaks to every passage, and leaves each Ready mark as it is.
  const reworded = await save(house);
  expect(reworded.ok(), await reworded.text()).toBeTruthy();
  const index = await (await page.request.get(`/api/editions/${eid}/reading-index?items=false`)).json();
  expect(index.counts.ready).toBe(4);
  await expect(bar(page).locator('.bar-progress-text')).toHaveText('4 / 4 Ready');
  await expect(bar(page).locator('.bar-draft')).toBeHidden();
  // A glossary entry for a term of each passage's own Tibetan puts its Ready mark out of date.
  const terms = new Set<string>();
  for (const id of [1, 2, 3, 4]) {
    const state = await (await page.request.get(`/api/editions/${eid}/segments/${id}`)).json();
    terms.add(state.segment.source_text.slice(0, 3));
  }
  const saved = await save({
    ...house,
    expected_revision: 1,
    entries: [...terms].map((headword, i) => ({entry_id: `term-${i}`, headword, preferred: `term ${i}`}))
  });
  expect(saved.ok(), await saved.text()).toBeTruthy();
  await expect(bar(page).locator('.bar-progress-text')).toHaveText('0 / 4 Ready');
  await expect(bar(page).locator('.bar-draft')).toBeVisible();
});

test('the surface speaks the translator’s language, and hashes wait behind Details', async ({page}) => {
  await alignment(page);
  const words =
    /\b(immutable|checkpoint(ed|ing)?|retained|SHA-256|segmentation|policy|policies|pipeline|provenance)\b/i;
  expect(await page.locator('body').innerText()).not.toMatch(words);
  await page.locator('.pair-row[data-segment="1"]').hover();
  await page.locator('.pair-row[data-segment="1"] .version-action').click();
  const entry = page.locator('.version-entry').first();
  await expect(entry).toBeVisible();
  await expect(entry.locator('.version-hash code')).toBeHidden();
  expect(await page.locator('#passage-inspector').innerText()).not.toMatch(words);
  await entry.locator('details.version-details > summary').click();
  await expect(entry.locator('.version-hash code')).toHaveText(/^[0-9a-f]{64}$/);
  await bar(page).locator('.bar-title').click();
  await expect(
    page.getByRole('region', {name: 'Library', exact: true}).locator('.library-text').first()
  ).toBeVisible();
  expect(await page.getByRole('region', {name: 'Library', exact: true}).innerText()).not.toMatch(words);
});
