import {test, expect, type Page} from '@playwright/test';
import {chooseProject} from './navigation_helpers';
const headers = {'X-Kanava-Client': 'versions-fixture'};
async function setup(page: Page) {
  const p = await (await page.request.post('/__test/pairs/project', {headers})).json();
  await page.goto('/');
  await chooseProject(page, new RegExp(p.project.title));
  return p;
}
const pair = (page: Page, id = 1) => page.locator(`.pair-row[data-segment="${id}"]`);
// Versions are the first section of the passage inspector's History tab.
const pane = (page: Page) => page.getByRole('region', {name: 'Translation versions', exact: true});
const inspected = (page: Page) => page.locator('#passage-inspector .inspector-header .pane-title');
async function open(page: Page, id = 1) {
  await pair(page, id).hover();
  await pair(page, id).getByRole('button', {name: 'History', exact: true}).click();
  await expect(pane(page).locator('.version-entry')).not.toHaveCount(0);
  await page.evaluate(async () => {
    await Promise.all(document.getAnimations().map(a => a.finished.catch(() => {})));
  });
}
async function saved(page: Page, text: string) {
  const target = page.getByRole('textbox', {name: 'Translation passage 1', exact: true});
  await target.fill(text);
  await expect(pair(page).locator('.save-status')).toHaveAttribute('data-activity', 'saved');
}

test('Versions opens the History tab with original AI text, exact string hash and timestamp', async ({
  page
}) => {
  await setup(page);
  await open(page);
  const item = pane(page).locator('.version-entry').first();
  await expect(item.locator('.version-author')).toHaveText('Translator · AI');
  await expect(item.locator('.version-text')).toHaveText('Tibetan text.');
  const hash = await page.evaluate(async () =>
    [...new Uint8Array(await crypto.subtle.digest('SHA-256', new TextEncoder().encode('Tibetan text.')))]
      .map(v => v.toString(16).padStart(2, '0'))
      .join('')
  );
  await expect(item.locator('code')).toHaveText(hash);
  expect(await item.locator('time').getAttribute('datetime')).toMatch(/T.*Z$/);
  await expect(page.locator('#passage-inspector')).toContainText('Timeline');
  await expect(page.getByRole('tab', {name: /^History/})).toHaveAttribute('aria-selected', 'true');
  await expect(inspected(page)).toHaveText('Passage 1');
  const box = await pane(page).boundingBox(),
    workspace = await page.locator('.workspace').boundingBox();
  expect(box!.x).toBeGreaterThanOrEqual(workspace!.x + workspace!.width - 1);
  await expect(page.locator('.app-bar')).toBeVisible();
  await pair(page).hover();
  await pair(page).getByRole('button', {name: 'History', exact: true}).click();
  await expect(pane(page)).toHaveCount(0);
});

test('every autosave, including empty and Unicode text, appears without acceptance', async ({page}) => {
  await setup(page);
  await open(page);
  await saved(page, 'First reviewer wording.');
  await expect(pane(page).locator('.version-entry').first().locator('.version-text')).toHaveText(
    'First reviewer wording.',
    {timeout: 15000}
  );
  await expect(pane(page).locator('.version-entry').first().locator('.version-author')).toHaveText('You');
  await saved(page, 'é 😀\nSecond line.');
  await saved(page, '');
  await expect(pane(page).locator('.version-entry')).toHaveCount(4);
  await expect(pane(page).locator('.version-entry').first().locator('.version-empty')).toHaveText(
    'Empty translation'
  );
  const eid = await page.getByLabel('Translation edition', {exact: true}).inputValue();
  const history = await (await page.request.get(`/api/editions/${eid}/segments/1/versions`)).json();
  expect(history.items[1].text).toBe('é 😀\nSecond line.');
  expect(history.items.every((v: any) => v.kind === 'draft' || v.version === 1)).toBe(true);
});

test('comparison and copying retain exact text without mutating the pair', async ({page, context}) => {
  await setup(page);
  await saved(page, 'A precise change.');
  await open(page);
  const item = pane(page).locator('.version-entry').first();
  await item.getByRole('button', {name: 'Compare with previous version', exact: true}).click();
  await expect(item.locator('.pair-disclosure')).toContainText('Tibetan text.');
  await context.grantPermissions(['clipboard-read', 'clipboard-write']);
  // The fingerprint is behind the version's Details (S5).
  await item.locator('details.version-details > summary').click();
  await item.getByRole('button', {name: 'Copy version hash', exact: true}).click();
  expect(await page.evaluate(() => navigator.clipboard.readText())).toBe(
    await item.locator('code').textContent()
  );
  await item.getByRole('button', {name: 'Copy version text', exact: true}).click();
  expect(await page.evaluate(() => navigator.clipboard.readText())).toBe('A precise change.');
  await item.getByRole('button', {name: 'Compare with previous version', exact: true}).click();
  await expect(item.locator('.pair-disclosure')).toBeHidden();
  await expect(page.getByRole('textbox', {name: 'Translation passage 1', exact: true})).toHaveText(
    'A precise change.'
  );
});

test('a delayed version response cannot reopen a closed pane or switch its pair', async ({page}) => {
  await setup(page);
  let arrived!: () => void, release!: () => void;
  const sent = new Promise<void>(r => (arrived = r)),
    held = new Promise<void>(r => (release = r));
  let first = true;
  await page.route('**/api/editions/*/segments/1/versions', async route => {
    if (!first) return route.continue();
    first = false;
    const response = await route.fetch();
    arrived();
    await held;
    await route.fulfill({response});
  });
  await pair(page).hover();
  await pair(page).getByRole('button', {name: 'History', exact: true}).click();
  await sent;
  await pair(page).hover();
  await pair(page).getByRole('button', {name: 'History', exact: true}).click();
  release();
  await expect(pane(page)).toHaveCount(0);
  await open(page, 2);
  await expect(inspected(page)).toHaveText('Passage 2');
  await expect(pair(page, 1).getByRole('button', {name: 'History', exact: true})).toHaveAttribute(
    'aria-expanded',
    'false'
  );
});

test('keyboard focus, Escape and reduced motion respect the inspector', async ({page}) => {
  await setup(page);
  await page.emulateMedia({reducedMotion: 'reduce'});
  const toggle = pair(page).getByRole('button', {name: 'History', exact: true});
  await toggle.focus();
  await toggle.press('Enter');
  await expect(pane(page)).toBeVisible();
  await expect(page.getByRole('tab', {name: /^History/})).toBeFocused();
  await expect.poll(() => page.evaluate(() => document.getAnimations().length)).toBe(0);
  await page.keyboard.press('Escape');
  await expect(pane(page)).toHaveCount(0);
  await expect(toggle).toBeFocused();
});

test('versions keep an exact edition context and share the one inspector with the conversation', async ({
  page
}) => {
  const p = await setup(page);
  await saved(page, 'This edition only.');
  await open(page);
  // The conversation replaces History in the same inspector: never a second side surface.
  await pair(page).hover();
  await pair(page).getByRole('button', {name: 'Review', exact: true}).click();
  await expect(page.locator('#passage-inspector .conversation')).toBeVisible();
  await expect(pane(page)).toHaveCount(0);
  await expect(page.locator('.inspector-shell:not([hidden])')).toHaveCount(1);
  await expect(pair(page).getByRole('button', {name: 'History', exact: true})).toHaveAttribute(
    'aria-pressed',
    'false'
  );
  await page.getByRole('tab', {name: /^History/}).click();
  await expect(pane(page)).toBeVisible();
  await page.evaluate(async () => {
    await Promise.all(document.getAnimations().map(a => a.finished.catch(() => {})));
  });
  // The row still says what it is beside the open inspector, and its tools stay within the translation.
  await expect(pair(page).locator('.save-status')).toHaveText('Draft');
  await expect(pair(page).locator('.save-status')).toBeVisible();
  const rail = await pair(page).evaluate(node => ({
    tools: node.querySelector('.pair-tools')!.getBoundingClientRect().right,
    target: node.querySelector('.target-wrap')!.getBoundingClientRect().right
  }));
  expect(rail.tools).toBeLessThanOrEqual(rail.target + 1);
  const eid = await page.getByLabel('Translation edition', {exact: true}).inputValue();
  const other = p.editions.find((e: any) => e.translation_edition_id !== eid).translation_edition_id;
  await page.getByLabel('Translation edition', {exact: true}).selectOption(other);
  await expect(pane(page)).toHaveCount(0);
  // Below the compact breakpoint the inspector is a sheet over the text, so it is closed before a passage's tools are used.
  await page.setViewportSize({width: 740, height: 1000});
  await page.keyboard.press('Escape');
  await expect(page.locator('#passage-inspector')).toBeHidden();
  await open(page);
  const sheet = (await page.locator('#passage-inspector').boundingBox())!;
  expect(sheet.x + sheet.width).toBeLessThanOrEqual(741);
  await expect(pane(page).locator('.version-text')).toHaveText('Tibetan text.');
  await page
    .locator('#passage-inspector')
    .getByRole('button', {name: 'Close inspector', exact: true})
    .click();
  await expect(pane(page)).toHaveCount(0);
  expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBe(740);
});

test('all history pages remain reachable without jumping the inspected text on new saves', async ({page}) => {
  await setup(page);
  const eid = await page.getByLabel('Translation edition', {exact: true}).inputValue();
  for (let n = 0; n < 24; n++) {
    const response = await page.request.put(`/api/editions/${eid}/segments/1/draft`, {
      headers,
      data: {
        client_id: 'fixture',
        operation_id: crypto.randomUUID(),
        expected_sequence: n,
        expected_parent_revision: 1,
        text: 'Wording ' + n
      }
    });
    expect(response.ok()).toBe(true);
  }
  await open(page);
  await expect(pane(page).locator('.version-entry')).toHaveCount(20);
  await pane(page).getByRole('button', {name: 'Older versions', exact: true}).click();
  await expect(pane(page).locator('.version-entry')).toHaveCount(25);
  const original = pane(page).locator('.version-entry').last();
  await original.scrollIntoViewIfNeeded();
  const before = (await original.boundingBox())!.y;
  await page.request.put(`/api/editions/${eid}/segments/1/draft`, {
    headers,
    data: {
      client_id: 'fixture',
      operation_id: crypto.randomUUID(),
      expected_sequence: 24,
      expected_parent_revision: 1,
      text: 'A newer wording'
    }
  });
  await expect(pane(page).locator('.version-fresh')).toBeVisible({timeout: 15000});
  expect(Math.abs((await original.boundingBox())!.y - before)).toBeLessThan(50);
  await pane(page).locator('.version-fresh').click();
  await expect(pane(page).locator('.version-entry').first().locator('.version-text')).toHaveText(
    'A newer wording'
  );
});

test('rapid toggle reversal and pair switching leave one truthful version pane', async ({page}) => {
  await setup(page);
  await open(page);
  const toggle = pair(page).getByRole('button', {name: 'History', exact: true});
  await pair(page).hover();
  await toggle.click();
  await page.waitForTimeout(55);
  await pair(page).hover();
  await toggle.click();
  await expect(inspected(page)).toHaveText('Passage 1');
  await expect(pane(page)).toBeVisible();
  await pair(page, 2).hover();
  await pair(page, 2).getByRole('button', {name: 'History', exact: true}).click();
  await expect(inspected(page)).toHaveText('Passage 2');
  await expect(pane(page)).toHaveCount(1);
  await expect(toggle).toHaveAttribute('aria-expanded', 'false');
  await expect(pair(page, 2).getByRole('button', {name: 'History', exact: true})).toHaveAttribute(
    'aria-expanded',
    'true'
  );
});

test('version controls cannot trigger Ready and failed saves are not shown as persisted', async ({page}) => {
  await setup(page);
  await open(page);
  await pane(page).getByRole('button', {name: 'About versions', exact: true}).focus();
  await page.keyboard.press('Control+Alt+Enter');
  const eid = await page.getByLabel('Translation edition', {exact: true}).inputValue();
  expect((await (await page.request.get(`/api/editions/${eid}/segments/1`)).json()).ready).toBe(false);
  await page.route('**/api/editions/*/segments/1/draft', route =>
    route.request().method() === 'PUT' ? route.abort() : route.continue()
  );
  await page.getByRole('textbox', {name: 'Translation passage 1', exact: true}).fill('Not yet saved.');
  await expect(pair(page).locator('.save-status')).toContainText('Not saved');
  await expect(pane(page).locator('.version-entry')).toHaveCount(1);
  await expect(page.getByRole('textbox', {name: 'Translation passage 1', exact: true})).toHaveText(
    'Not yet saved.'
  );
  await open(page, 2);
  await pair(page, 1).hover();
  await pair(page, 1).getByRole('button', {name: 'History', exact: true}).click();
  await expect(inspected(page)).toHaveText('Passage 2');
  await expect(pair(page, 1).getByRole('button', {name: 'History', exact: true})).toHaveAttribute(
    'aria-expanded',
    'false'
  );
  await expect(pair(page, 2).getByRole('button', {name: 'History', exact: true})).toHaveAttribute(
    'aria-expanded',
    'true'
  );
});

test('mouse opening and closing Versions preserves the exact translation selection', async ({page}) => {
  await setup(page);
  const text = page.getByRole('textbox', {name: 'Translation passage 1', exact: true});
  await text.focus();
  await text.evaluate(node => {
    const range = document.createRange();
    range.setStart(node.firstChild!, 0);
    range.setEnd(node.firstChild!, 7);
    const selection = getSelection()!;
    selection.removeAllRanges();
    selection.addRange(range);
  });
  await open(page);
  expect(await page.evaluate(() => getSelection()?.toString())).toBe('Tibetan');
  await pair(page).hover();
  await pair(page).getByRole('button', {name: 'History', exact: true}).click();
  await expect(pane(page)).toHaveCount(0);
  expect(await page.evaluate(() => getSelection()?.toString())).toBe('Tibetan');
});

test('resizing to a sheet keeps the focused new-thread field and its unfinished message', async ({page}) => {
  await setup(page);
  await open(page);
  await pair(page).hover();
  await pair(page).getByRole('button', {name: 'Review', exact: true}).click();
  const note = page.getByRole('textbox', {name: 'New note', exact: true});
  await note.fill('Unfinished note stays here.');
  await note.focus();
  await page.setViewportSize({width: 740, height: 1000});
  await expect(pane(page)).toHaveCount(0);
  await expect(note).toBeVisible();
  await expect(note).toHaveValue('Unfinished note stays here.');
  await expect(note).toBeFocused();
  await expect(pair(page).getByRole('button', {name: 'History', exact: true})).toHaveAttribute(
    'aria-expanded',
    'false'
  );
});

test('a newer version arriving during an older-page request appears on its own, and paging stays usable', async ({
  page
}) => {
  await setup(page);
  const eid = await page.getByLabel('Translation edition', {exact: true}).inputValue();
  for (let n = 0; n < 23; n++) {
    const response = await page.request.put(`/api/editions/${eid}/segments/1/draft`, {
      headers,
      data: {
        client_id: 'fixture',
        operation_id: crypto.randomUUID(),
        expected_sequence: n,
        expected_parent_revision: 1,
        text: 'Checkpoint ' + n
      }
    });
    expect(response.ok()).toBe(true);
  }
  await open(page);
  let arrived!: () => void, release!: () => void;
  const sent = new Promise<void>(resolve => (arrived = resolve)),
    held = new Promise<void>(resolve => (release = resolve));
  await page.route('**/versions?before=*', async route => {
    const response = await route.fetch();
    arrived();
    await held;
    await route.fulfill({response});
  });
  const more = pane(page).getByRole('button', {name: 'Older versions', exact: true});
  await more.click();
  await sent;
  await expect(more).toBeDisabled();
  // A newer version arrives while the older page is on its way.
  expect(
    (
      await page.request.put(`/api/editions/${eid}/segments/1/draft`, {
        headers,
        data: {
          client_id: 'fixture',
          operation_id: crypto.randomUUID(),
          expected_sequence: 23,
          expected_parent_revision: 1,
          text: 'Checkpoint 23'
        }
      })
    ).ok()
  ).toBe(true);
  const returned = page.waitForResponse(r => r.url().includes('/versions?before='));
  release();
  await returned;
  await page.unroute('**/versions?before=*');
  await expect(pane(page)).not.toHaveAttribute('aria-busy', 'true');
  // The pane then shows it on its own, or offers it where you are reading.
  const fresh = pane(page).getByRole('button', {name: /show latest$/});
  await expect
    .poll(
      async () => {
        if (await fresh.isVisible()) await fresh.click();
        return pane(page).locator('.version-entry', {hasText: 'Checkpoint 23'}).count();
      },
      {timeout: 10000}
    )
    .toBe(1);
  // Every version can still be paged to, each once.
  for (let page_ = 0; page_ < 5 && (await more.isVisible()); page_++) {
    await more.click();
    await expect(pane(page)).not.toHaveAttribute('aria-busy', 'true');
  }
  await expect(pane(page).locator('.version-entry')).toHaveCount(25);
  expect(
    new Set(
      await pane(page)
        .locator('.version-entry')
        .evaluateAll(nodes => nodes.map(n => n.getAttribute('data-version')))
    ).size
  ).toBe(25);
});

test('History names who made each version from the naming table, an agent as Agent (#423)', async ({
  page,
  browser,
  baseURL
}) => {
  await setup(page);
  const eid = await page.getByLabel('Translation edition', {exact: true}).inputValue();
  // A draft an agent saves through the API, with the access of a person who can open the project (scripts/serve_test.py).
  const agent = await browser.newContext({baseURL});
  await agent.addCookies([{name: 'kanava-test-person', value: 'person-first', url: baseURL!}]);
  try {
    const path = `/api/editions/${eid}/segments/1`,
      state = await (await agent.request.get(path)).json();
    const saved = await agent.request.put(`${path}/draft`, {
      headers: {...headers, 'X-Kanava-Test-Agent': 'grant-first'},
      data: {
        client_id: 'agent-fixture',
        operation_id: crypto.randomUUID(),
        expected_sequence: state.draft?.sequence ?? 0,
        expected_parent_revision: state.head?.revision ?? 0,
        text: 'An agent’s wording.',
        source_token_snapshot_id: state.source_tokens.token_snapshot_id
      }
    });
    expect(saved.ok(), await saved.text()).toBeTruthy();
  } finally {
    await agent.close();
  }
  await page.reload();
  await open(page);
  const authors = pane(page).locator('.version-entry .version-author');
  await expect(authors.first()).toHaveText('Agent');
  await expect(authors.last()).toHaveText('Translator · AI');
  await expect(pane(page)).not.toContainText('Agent · AI');
  await expect(pane(page)).not.toContainText('Authorship not recorded');
});
