import {test, expect, type Page} from '@playwright/test';
import {chooseProject, menuCommand, openSettings, settingsSection} from './navigation_helpers';
import {openPublish} from './view_helpers';

// The whole-system review of 8 December 2026, its interface findings (#420–#431): each count says what it counts, on
// one basis, and each thing has one name.
const headers = {'X-Kanava-Client': 'names-and-counts'};

/** The realistic text: 22 passages in two editions; passage 9 carries a translator's question. */
async function rhythm(page: Page) {
  const p = await (await page.request.post('/__test/rhythm/project', {headers})).json();
  await page.goto('/');
  await chooseProject(page, new RegExp(p.project.title));
  return p;
}

test('#420: each count on a passage names its unit', async ({page}) => {
  await rhythm(page);
  const row = page.locator('article[aria-label="Passage 9"]'),
    mark = row.getByRole('button', {name: /finding/});
  // The gutter's ◆ counts findings, and says so.
  await expect(mark).toHaveAccessibleName(/^\d+ findings? to review$/);
  await mark.click();
  await expect(page.locator('.inspector-header .pane-title')).toHaveText('Passage 9');
  // Review counts what is open there by kind, where you point at it and to a screen reader; its chips say it in words.
  const review = page.getByRole('tab', {name: /^Review/});
  await expect(review).toHaveAccessibleName('Review · 1 point open');
  await expect(review.locator('.tab-count')).toHaveText('1');
  await expect(review.locator('.tab-count')).toHaveAttribute('data-tooltip', '1 point open');
  await review.locator('.tab-count').hover();
  await expect(page.locator('#kanava-icon-tooltip')).toHaveText('1 point open');
  await expect(page.locator('#passage-inspector .conv-chip[data-turn=you]')).toHaveText('1 point for you');
  // History counts accepted revisions.
  await expect(page.getByRole('tab', {name: /^History/})).toHaveAccessibleName(
    'History · 1 accepted revision'
  );
});

test('#421: search, Publish and the Library count each passage once, or say they count translations', async ({
  page
}) => {
  test.setTimeout(90000);
  const p = await rhythm(page);
  // "Virtue!" is passage 21's English in both editions: two matches, one passage.
  await page.keyboard.press('ControlOrMeta+Shift+f');
  const search = page.getByRole('region', {name: 'Project search', exact: true});
  await search.getByRole('searchbox', {name: 'Search the whole project', exact: true}).fill('Virtue');
  await expect(search.getByRole('listitem')).toHaveCount(2);
  await expect(search.locator('.project-search-status')).toHaveText('1 passage matches');
  await page.keyboard.press('Escape');
  // Publish counts its problems, and the passages they are in, each once.
  const answered = page.waitForResponse(response => response.url().includes('/publication-problems'));
  const view = await openPublish(page);
  await view.getByLabel('Publication status').selectOption('final');
  const diagnostics: {path: string}[] = (await (await answered).json()).diagnostics;
  const passages = new Set(diagnostics.map(item => /^segments\.(\d+)$/.exec(item.path)?.[1]).filter(Boolean))
    .size;
  expect(passages).toBeGreaterThan(0);
  expect(passages).toBeLessThanOrEqual(22);
  await expect(view.locator('.publication-problems summary')).toHaveText(
    new RegExp(
      `^${diagnostics.length} problems? in ${passages} passages?( and \\d+ notes?)? for a final publication$`
    )
  );
  // The Library sums the current editions, so its numbers are translations: passage 9 waits in both editions.
  await menuCommand(page, 'Library');
  const library = page.getByRole('region', {name: 'Library', exact: true});
  await expect(
    library.getByRole('button', {name: `${p.project.title}: 2 translations wait for you`, exact: true})
  ).toBeVisible();
  for (const column of ['col-text', 'col-accepted', 'col-ready', 'col-waiting'])
    await expect(library.locator(`thead th.${column}`)).toHaveAttribute('data-tooltip', /^Translations /);
  await expect(
    page
      .getByRole('region', {name: 'Waiting for you', exact: true})
      .getByRole('button', {name: /^Waiting for you: \d+ translations? in \d+ projects?/})
  ).toBeVisible();
});

test('#427: search offers no export that does not exist', async ({page}) => {
  await rhythm(page);
  const search = page.getByRole('dialog', {name: 'Search', exact: true});
  for (const [words, offered] of [
    ['EPUB', false],
    ['PDF', true]
  ] as const) {
    await page.keyboard.press('ControlOrMeta+k');
    await expect(search).toBeVisible();
    await page.keyboard.type(words);
    await expect(search.getByRole('option', {name: /^Publish/})).toHaveCount(offered ? 1 : 0);
    await page.keyboard.press('Escape');
    await expect(search).toBeHidden();
  }
});

test('#428: every Settings section starts at one height and says what it holds, by name', async ({page}) => {
  test.setTimeout(90000);
  await page.setViewportSize({width: 1440, height: 900});
  await rhythm(page);
  const settings = await openSettings(page, 'General'),
    tops = new Map<string, number>();
  for (const section of [
    'General',
    'Processing',
    'Sources',
    'Editions',
    'Models',
    'AI review',
    'Dictionaries',
    'Backups',
    'Appearance',
    'Workspace',
    'Keyboard shortcuts'
  ]) {
    await settingsSection(settings, section);
    const heading = settings.locator('.settings-content h3').filter({visible: true}).first();
    await expect(heading).toBeVisible();
    tops.set(section, Math.round((await heading.boundingBox())!.y));
  }
  expect(new Set(tops.values()), JSON.stringify(Object.fromEntries(tops))).toHaveProperty('size', 1);
  await settingsSection(settings, 'AI review');
  await expect(
    settings.getByText('The model that reviews translations, and how Kanava reaches it.', {exact: true})
  ).toBeVisible();
  // A dictionary whose file another catalogue entry shares names that entry by its title, not its label.
  await settingsSection(settings, 'Dictionaries');
  const twins = settings.getByText(/^Upstream file is identical to /);
  await expect(twins.first()).toBeVisible();
  for (const text of await twins.allTextContents()) expect(text).not.toMatch(/_/);
});

test('#429: a run waiting while processing is off says it will not start until processing is on', async ({
  page
}) => {
  await rhythm(page);
  await expect(page.locator('.app-bar').getByRole('button', {name: /^Processing/})).toHaveText(
    /Processing off/
  );
  await menuCommand(page, 'Processing');
  const region = page.getByRole('region', {name: 'Processing', exact: true});
  const card = region.locator('.run-card[data-state=queued]').first();
  await expect(card.locator('.run-state')).toHaveText(/^Waiting/);
  await expect(card.locator('.run-note')).toHaveText('Will not start until processing is on.');
});

test('#430: Read after a Find with no matches shows its empty state and no other notice', async ({page}) => {
  await rhythm(page);
  await page.locator('article[aria-label="Passage 4"] [role=textbox]').click();
  await page.keyboard.press('ControlOrMeta+f');
  await page.getByRole('searchbox', {name: 'Find in text', exact: true}).fill('zzqqxx');
  await expect(page.getByText('No passage contains “zzqqxx”')).toBeVisible();
  // Find's words survive the reload; every notice from here on is recorded.
  await page.reload();
  await expect(page.getByText('No passage contains “zzqqxx”')).toBeVisible();
  await page.evaluate(() => {
    const seen: string[] = ((window as unknown as {notices: string[]}).notices = []);
    new MutationObserver(records => {
      for (const record of records) for (const node of record.addedNodes) seen.push(node.textContent ?? '');
    }).observe(document.querySelector('#notifications')!, {childList: true});
  });
  await page.locator('.bar-modes').getByRole('button', {name: 'Read', exact: true}).click();
  await expect(page.locator('.bar-modes').getByRole('button', {name: 'Read', exact: true})).toHaveAttribute(
    'aria-current',
    'page'
  );
  await expect(page.getByText('No passage contains “zzqqxx”')).toBeVisible();
  await expect(page.getByRole('button', {name: 'Show all passages', exact: true})).toBeVisible();
  await page.waitForTimeout(800);
  expect(await page.evaluate(() => (window as unknown as {notices: string[]}).notices)).toEqual([]);
});

test('#431: at phone width a Library title has most of its row', async ({page}) => {
  const p = await rhythm(page);
  await page.setViewportSize({width: 390, height: 844});
  await menuCommand(page, 'Library');
  const row = page.locator('tr.ledger-row').filter({hasText: p.project.title}).first();
  await expect(row).toBeVisible();
  const [whole, title] = await Promise.all([row.boundingBox(), row.locator('.ledger-project').boundingBox()]);
  expect(title!.width / whole!.width).toBeGreaterThan(0.75);
  // Ready and Waiting stay in the row, under their heads, and nothing scrolls sideways.
  await expect(row.locator('.col-ready')).toBeVisible();
  await expect(row.locator('.col-waiting')).toBeVisible();
  const [ready, head] = await Promise.all([
    row.locator('.col-ready').boundingBox(),
    page.locator('thead th.col-ready').boundingBox()
  ]);
  expect(Math.abs(ready!.x - head!.x)).toBeLessThan(2);
  expect(await page.evaluate(() => document.scrollingElement!.scrollWidth)).toBeLessThanOrEqual(390);
});
