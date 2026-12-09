import {expect, test, type Page} from '@playwright/test';
import {chooseProject, goToPassage} from './navigation_helpers';
import {selectView} from './view_helpers';

const headers = {'X-Kanava-Client': 'agent-visibility-fixture'};

// These synthetic translations exercise the public save/accept API in the isolated test library.
async function acceptTranslation(page: Page, edition: string, segment: number, text: string) {
  const path = `/api/editions/${edition}/segments/${segment}`;
  const state = await (await page.request.get(path)).json();
  const saved = await page.request.put(`${path}/draft`, {
    headers,
    data: {
      client_id: 'independent-api-client',
      operation_id: crypto.randomUUID(),
      expected_sequence: state.draft?.sequence ?? 0,
      expected_parent_revision: state.head?.revision ?? 0,
      text,
      source_token_snapshot_id: state.source_tokens.token_snapshot_id,
      alignment: [
        {
          source_token_ids: state.source_tokens.tokens
            .filter((token: {kind: string}) => token.kind !== 'whitespace')
            .map((token: {token_id: number}) => token.token_id),
          target_token_ids: [1, 3, 4],
          kind: 'lexical',
          reason: null,
          transliteration_tag: null,
          transliteration_profile_ref: null
        }
      ]
    }
  });
  expect(saved.ok(), await saved.text()).toBeTruthy();
  const draft = await saved.json();
  const accepted = await page.request.post(`${path}/commit`, {
    headers,
    data: {
      operation_id: crypto.randomUUID(),
      expected_sequence: draft.sequence,
      expected_parent_revision: state.head?.revision ?? 0,
      reason: 'Synthetic API visibility fixture'
    }
  });
  expect(accepted.ok(), await accepted.text()).toBeTruthy();
}

async function open(page: Page) {
  const fixture = await (await page.request.post('/__test/appearance/project?unique=true', {headers})).json();
  await page.goto('/');
  await chooseProject(page, fixture.project.title);
  return page.getByLabel('Translation edition', {exact: true}).inputValue();
}

test('open Reader receives accepted API text and preserves selection, focus, row identity and reading position', async ({
  page
}) => {
  // Hash navigation changes the selected passage without replacing the document.
  let documentLoads = 0;
  page.on('domcontentloaded', () => documentLoads++);
  const errors: string[] = [];
  page.on('pageerror', error => errors.push(error.message));
  const edition = await open(page);
  await selectView(page, 'reader');
  await goToPassage(page, 15);
  const row = page.locator('.reading-unit[data-segment="15"]'),
    source = row.locator('.source-text');
  await expect(row.locator('.target-text')).toHaveText('Awaiting translation');
  // Establish the current status before the independently accepted revision arrives.
  await page.waitForResponse(response => /\/projects\/[^/]+\/status$/.test(new URL(response.url()).pathname));
  const retainedRow = await row.elementHandle(),
    retainedSource = await source.elementHandle();
  const edit = row.getByRole('button', {name: 'Edit passage', exact: true});
  await edit.evaluate(node => (node as HTMLElement).focus({preventScroll: true}));
  await source.evaluate(node => {
    const range = document.createRange();
    range.selectNodeContents(node);
    getSelection()!.removeAllRanges();
    getSelection()!.addRange(range);
  });
  const before = await source.evaluate(node => node.getBoundingClientRect().top);
  await acceptTranslation(page, edition, 15, 'Translated passage.');
  await expect(row.locator('.target-text')).toHaveText('Translated passage.', {timeout: 8000});
  expect(await retainedRow!.evaluate(node => node.isConnected)).toBe(true);
  expect(await retainedSource!.evaluate(node => node.isConnected)).toBe(true);
  await expect(edit).toBeFocused();
  expect(await page.evaluate(() => getSelection()?.toString())).toBe('ཆོས་ཀྱི་དབྱིངས།');
  expect(Math.abs((await source.evaluate(node => node.getBoundingClientRect().top)) - before)).toBeLessThan(
    12
  );
  // Text currently selected is deferred until it is released, even after the job becomes idle.
  const target = row.locator('.target-text');
  await target.evaluate(node => {
    const range = document.createRange();
    range.selectNodeContents(node);
    getSelection()!.removeAllRanges();
    getSelection()!.addRange(range);
  });
  await acceptTranslation(page, edition, 15, 'Revised passage.');
  let windows = 0;
  page.on('response', response => {
    if (response.url().includes('/reading-window')) windows++;
  });
  await expect.poll(() => windows, {timeout: 8000}).toBeGreaterThan(0);
  await expect(target).toHaveText('Translated passage.');
  expect(await page.evaluate(() => getSelection()?.toString())).toBe('Translated passage.');
  await page.evaluate(() => {
    getSelection()?.removeAllRanges();
    (document.activeElement as HTMLElement)?.blur();
  });
  await expect(target).toHaveText('Revised passage.', {timeout: 8000});
  await expect(row.locator('.reading-review')).not.toContainText('Not translated');
  expect(documentLoads).toBe(1);
  expect(errors).toEqual([]);
});

test('API acceptance does not replace a human draft being edited', async ({page}) => {
  const edition = await open(page);
  const target = page.getByRole('textbox', {name: 'Translation passage 1', exact: true});
  // Keep the human draft local while an independent API client accepts a revision of that same passage.
  await page.route(`**/editions/${edition}/segments/1/draft`, route => route.abort('failed'));
  await target.fill('My unfinished human draft.');
  await target.press('End');
  const caret = await target.evaluate(node => ({
    offset: getSelection()?.anchorOffset,
    node: getSelection()?.anchorNode === node.firstChild
  }));
  await acceptTranslation(page, edition, 1, 'Translated passage.');
  let windows = 0;
  page.on('response', response => {
    if (response.url().includes('/editing-window')) windows++;
  });
  await expect.poll(() => windows, {timeout: 8000}).toBeGreaterThan(0);
  await expect(target).toHaveText('My unfinished human draft.');
  await expect(target).toBeFocused();
  expect(
    await target.evaluate(node => ({
      offset: getSelection()?.anchorOffset,
      node: getSelection()?.anchorNode === node.firstChild
    }))
  ).toEqual(caret);
  const state = await (await page.request.get(`/api/editions/${edition}/segments/1`)).json();
  expect(state.head.target_text).toBe('Translated passage.');
});

test('returning to a previously visited Reader passage shows an API revision accepted while it was offscreen', async ({
  page
}) => {
  const edition = await open(page);
  await selectView(page, 'reader');
  await goToPassage(page, 1);
  const first = page.locator('.reading-unit[data-segment="1"]');
  await expect(first.locator('.target-text')).toHaveText('Awaiting translation');
  await goToPassage(page, 15);
  await expect(first).toHaveCount(0);
  // Establish the status baseline so the next reading window reflects the independent API save.
  await page.waitForResponse(response => /\/projects\/[^/]+\/status$/.test(new URL(response.url()).pathname));
  const refresh = page.waitForResponse(response =>
    response.url().includes(`/editions/${edition}/reading-window`)
  );
  await acceptTranslation(page, edition, 1, 'Translated passage.');
  await (await refresh).finished();
  // Let the status poll settle before returning: there is no running job to refresh cached text.
  const status = await page.waitForResponse(response =>
    /\/projects\/[^/]+\/status$/.test(new URL(response.url()).pathname)
  );
  expect((await status.json()).processing.state).not.toBe('running');
  await goToPassage(page, 1);
  await expect(first.locator('.target-text')).toHaveText('Translated passage.');
});
