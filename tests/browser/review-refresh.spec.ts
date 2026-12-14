import {chooseProject, menuCommand, newProject, openProjectSettings} from './navigation_helpers';
import {test, expect, type Page} from '@playwright/test';
const headers = {'X-Kanava-Client': 'review-refresh-fixture'};
async function open(page: Page) {
  const project = await (await page.request.post('/__test/alignment/project', {headers})).json();
  await page.goto('/');
  await chooseProject(page, new RegExp(project.project.title));
  const eid = await page.getByLabel('Translation edition', {exact: true}).inputValue();
  await page.locator('[data-segment="1"]').hover();
  await page.locator('[data-segment="1"]').getByRole('button', {name: 'Alignment', exact: true}).click();
  return {
    eid,
    other: project.editions.find((e: any) => e.translation_edition_id !== eid).translation_edition_id
  };
}
async function review(page: Page, eid: string) {
  expect((await page.request.post(`/__test/review/${eid}/1`, {headers})).ok()).toBeTruthy();
}

test('review completion refreshes suggestions without disturbing mapping controls or the editor caret', async ({
  page
}) => {
  const {eid} = await open(page);
  await page.locator('.token-bank .token').first().click();
  await page.getByLabel('Explanation', {exact: true}).fill('My relationship explanation');
  const target = page.getByRole('textbox', {name: 'Translation passage 1', exact: true});
  await target.focus();
  await target.press('End');
  const before = await target.evaluate(node => ({
    text: node.textContent,
    offset: getSelection()?.anchorOffset
  }));
  // A review arriving while Words is open leaves the mapping controls and the caret alone.
  await review(page, eid);
  await page.waitForTimeout(2500);
  await expect(page.getByLabel('Explanation', {exact: true})).toHaveValue('My relationship explanation');
  await expect(page.locator('.token-bank .token').first()).toHaveAttribute('aria-pressed', 'true');
  await expect(target).toBeFocused();
  expect(
    await target.evaluate(node => ({text: node.textContent, offset: getSelection()?.anchorOffset}))
  ).toEqual(before);
  // The Review tab shows it as a thread from the reviewer, and its count follows.
  await page.getByRole('tab', {name: /^Review/}).click();
  const finding = page
    .locator('#passage-inspector .conv-thread')
    .filter({hasText: 'Review the proposed wording in this retained fixture.'});
  await expect(finding.locator('.conv-message-head')).toContainText('Reviewer');
  await expect(finding.locator('.conv-message-head')).toContainText('asks for a change');
  await expect(finding.locator('.conv-proposal')).toContainText('Written Tibetan');
  await expect(page.getByRole('tab', {name: /^Review/})).toContainText(/\d/);
  await page.screenshot({path: 'test-results/review-refresh.png'});
  await finding.getByRole('button', {name: 'Use this wording', exact: true}).click();
  await expect(target).toHaveText('Written Tibetan text.');
  const state = await (await page.request.get(`/api/editions/${eid}/segments/1`)).json();
  expect(state.head.revision).toBe(1);
  expect(state.ready).toBe(false);
  expect(state.draft.origin).toBe('accepted_suggestion');
});

test('a late suggestion response cannot replace text in another edition', async ({page}) => {
  const {eid, other} = await open(page);
  await review(page, eid);
  await page.getByRole('tab', {name: /^Review/}).click();
  await expect(page.locator('#passage-inspector .conv-proposal')).toBeVisible();
  let release!: () => void;
  const held = new Promise<void>(resolve => {
    release = resolve;
  });
  let received!: () => void;
  const sent = new Promise<void>(resolve => {
    received = resolve;
  });
  await page.route('**/proposals/decide', async route => {
    const response = await route.fetch();
    received();
    await held;
    await route.fulfill({response});
  });
  await page
    .locator('#passage-inspector .conv-proposal')
    .getByRole('button', {name: 'Use this wording', exact: true})
    .click();
  await sent;
  await page.getByLabel('Translation edition', {exact: true}).selectOption(other);
  await expect(page.locator('#passage-inspector .conv-proposal')).toHaveCount(0);
  const target = page.getByRole('textbox', {name: 'Translation passage 1', exact: true});
  await target.fill('Independent edition text.');
  await expect(page.locator('[data-segment="1"] .save-status')).toHaveAttribute('data-activity', 'saved');
  release();
  await menuCommand(page, 'Processing');
  await expect(page.getByRole('region', {name: 'Processing', exact: true})).toBeVisible();
  await page.keyboard.press('Escape');
  await expect(target).toHaveText('Independent edition text.');
  const origin = await (await page.request.get(`/api/editions/${eid}/segments/1`)).json();
  expect(origin.draft.text).toBe('Written Tibetan text.');
});

test('asking the translator to revise queues one correction for the displayed accepted review', async ({
  page
}) => {
  const {eid} = await open(page);
  await review(page, eid);
  await page.getByRole('tab', {name: /^Review/}).click();
  const fix = page
    .locator('#passage-inspector .inspector-footer')
    .getByRole('button', {name: 'Ask the translator to revise', exact: true});
  await fix.focus();
  // An undo in another client returns to the same accepted text but advances the draft sequence.
  const path = `/api/editions/${eid}/segments/1`,
    before = await (await page.request.get(path)).json();
  const save = await page.request.put(path + '/draft', {
    headers,
    data: {
      action: 'undo',
      client_id: 'other-client',
      operation_id: 'same-content-undo-' + eid,
      expected_sequence: before.draft?.sequence ?? 0,
      expected_parent_revision: before.head.revision,
      text: before.head.target_text,
      source_token_snapshot_id: before.head.source_token_snapshot_id,
      alignment: before.head.alignment,
      marks: before.marks
    }
  });
  expect(save.ok()).toBe(true);
  const queued = page.waitForRequest(
    request => request.url().endsWith(path + '/fix') && request.method() === 'POST'
  );
  await fix.press('Enter');
  expect((await queued).postDataJSON().expected_draft_sequence).toBe((await save.json()).sequence);
  await expect(page.locator('#passage-inspector .inspector-standing')).toHaveText(
    'The translator is revising'
  );
  await expect(page.getByRole('button', {name: 'Ask the translator to revise', exact: true})).toHaveCount(0);
  const state = await (await page.request.get(`/api/editions/${eid}/segments/1`)).json();
  expect(state.fix.state).toBe('queued');
  expect(state.ready).toBe(false);
});

test('the foot follows the passage after a manual save, and its correction controls still act', async ({
  page
}) => {
  const {eid} = await open(page);
  await review(page, eid);
  await page.getByRole('tab', {name: /^Review/}).click();
  const foot = page.locator('#passage-inspector .inspector-footer');
  await foot.getByRole('button', {name: 'Ask the translator to revise', exact: true}).click();
  await expect(foot.locator('.inspector-standing')).toHaveText('The translator is revising');
  // A manual save sets the cached passage state aside to be read again; the foot keeps following the passage.
  const target = page.getByRole('textbox', {name: 'Translation passage 1', exact: true});
  const saved = page.waitForResponse(
    response =>
      response.url().endsWith(`/api/editions/${eid}/segments/1/draft`) &&
      response.request().method() === 'PUT'
  );
  await target.click();
  await target.press('End');
  await page.keyboard.type(' More.');
  await saved;
  await expect(page.locator('[data-segment="1"] .save-status')).toHaveAttribute('data-activity', 'saved');
  const control = page.waitForRequest(
    request => request.url().includes('/control') && request.method() === 'POST'
  );
  await foot.getByRole('button', {name: 'Pause', exact: true}).click();
  expect((await control).postDataJSON().action).toBe('pause');
  await expect(foot.locator('.inspector-standing')).toHaveText('Revision paused');
  await expect(foot.getByRole('button', {name: 'Resume', exact: true})).toBeVisible();
  // With an open draft there is nothing for one more round to work from, and the foot says so by not offering it.
  await expect(foot.getByRole('button', {name: 'Ask the translator to revise', exact: true})).toHaveCount(0);
});

test('A new project can opt into a bounded automatically repeated correction', async ({page}) => {
  await page.goto('/');
  const dialog = await newProject(page);
  // Word matching keeps its own switch after the pipeline's; Fully automatic never touches it.
  const form = dialog.getByRole('region', {name: 'Pipeline', exact: true});
  const names = ['Auto-translate', 'Auto-review', 'Auto-fix', 'Final edit', 'Prepare for sign-off'];
  await expect(form.getByRole('switch')).toHaveText(names);
  await expect(dialog.getByRole('switch', {name: 'Word matching', exact: true})).toHaveAttribute(
    'aria-checked',
    'false'
  );
  const automatic = form.getByRole('checkbox', {name: 'Fully automatic', exact: true});
  const limit = form.getByLabel('Auto-fix rounds', {exact: true});
  await expect(automatic).not.toBeChecked();
  await expect(limit).toBeHidden();
  await automatic.check();
  await expect(form.getByRole('switch', {checked: true})).toHaveText(names);
  await automatic.uncheck();
  await expect(form.getByRole('switch', {checked: false})).toHaveText(names);
  await expect(limit).toBeHidden();
  await automatic.check();
  const finalEdit = form.getByRole('switch', {name: 'Final edit', exact: true});
  await finalEdit.click();
  await expect(automatic).not.toBeChecked();
  await expect(form.getByRole('switch', {checked: true})).toHaveText(
    names.filter(name => name !== 'Final edit')
  );
  await finalEdit.click();
  await expect(automatic).toBeChecked();
  await finalEdit.click();
  await expect(limit).toHaveValue('3');
  await limit.selectOption('5');
  await expect(dialog.getByRole('switch', {name: 'Word matching', exact: true})).toHaveAttribute(
    'aria-checked',
    'false'
  );
  await dialog.getByRole('textbox', {name: 'Tibetan source', exact: true}).fill('བོད་ཡིག།');
  const created = page.waitForResponse(
    response => response.url().endsWith('/api/projects') && response.request().method() === 'POST'
  );
  await dialog.getByRole('button', {name: 'Create project', exact: true}).click();
  const {project} = await (await created).json();
  expect(project.auto_fix).toEqual({enabled: true, rounds: 5});
  expect(project.final_edit_cycle).toBeUndefined();
  expect(project.signoff_cycle).toBeTruthy();
  // The bar's popover shows the pipeline and links to the project's Processing settings, which change it.
  const chip = page.getByRole('button', {name: 'Processing off', exact: true});
  await chip.click();
  const menu = page.getByRole('dialog', {name: 'Processing', exact: true});
  await expect(menu.getByRole('switch')).toHaveCount(0);
  await expect(menu.locator('.processing-pipeline')).toHaveText(
    'PipelineAuto-translate · Auto-review · Auto-fix · Prepare for sign-off'
  );
  await menu.getByRole('button', {name: 'Processing settings', exact: true}).click();
  const settings = page.getByRole('region', {name: 'Settings', exact: true});
  const processing = settings.getByRole('region', {name: 'Processing', exact: true});
  await expect(processing.getByRole('heading', {name: 'Processing', exact: true})).toBeVisible();
  // Word matching is the project's own switch, after the pipeline stages.
  await expect(processing.getByRole('switch')).toHaveText([...names, 'Word matching']);
  // Auto-fix is one control, with its rounds beside it.
  await expect(settings.getByText(/Auto-fix AI review findings|Maximum correction repeats/)).toHaveCount(0);
  const rounds = processing.getByLabel('Auto-fix rounds', {exact: true});
  await expect(rounds).toHaveValue('5');
  await processing.getByRole('switch', {name: 'Auto-fix', exact: true}).click();
  await expect(processing.getByRole('switch', {name: 'Auto-fix', exact: true})).toHaveAttribute(
    'aria-checked',
    'false'
  );
  await expect(rounds).toBeHidden();
  await page.keyboard.press('Escape');
  await expect(settings).toHaveCount(0);
  await chip.click();
  await expect(menu.locator('.processing-pipeline')).toHaveText(
    'PipelineAuto-translate · Auto-review · Prepare for sign-off'
  );
  await page.keyboard.press('Escape');
  await page.getByRole('button', {name: 'Search', exact: true}).click();
  const palette = page.getByRole('combobox', {name: 'Search', exact: true});
  await palette.fill('pipeline');
  await expect(page.getByRole('group', {name: 'Project pipeline'}).getByRole('option')).toHaveText(names);
  await palette.fill('auto-fix');
  await expect(page.getByRole('option', {name: 'Auto-fix, off', exact: true})).toBeVisible();
  await palette.press('Enter');
  await expect(page.getByRole('option', {name: 'Auto-fix, on', exact: true})).toBeVisible();
  await page.reload();
  await chip.click();
  await expect(menu.locator('.processing-pipeline')).toHaveText(
    'PipelineAuto-translate · Auto-review · Auto-fix · Prepare for sign-off'
  );
  await page.keyboard.press('Escape');
  const stored = await (await page.request.get(`/api/projects/${project.project_id}`)).json();
  expect(stored.project.auto_fix).toEqual({enabled: true, rounds: 5});
  // The rounds save as they change, and keep Auto-fix on.
  await openProjectSettings(page, 'Processing');
  const saved = page.waitForResponse(
    r => r.url().endsWith(`/projects/${project.project_id}/management`) && r.request().method() === 'PATCH'
  );
  await processing.getByLabel('Auto-fix rounds', {exact: true}).selectOption('2');
  expect((await (await saved).json()).auto_fix).toEqual({enabled: true, rounds: 2});
  await expect(processing.getByRole('switch', {name: 'Auto-fix', exact: true})).toHaveAttribute(
    'aria-checked',
    'true'
  );
});
