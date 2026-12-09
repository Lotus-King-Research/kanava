import {test, expect, type Page} from '@playwright/test';
import {chooseProject, menuCommand} from './navigation_helpers';

// Translation memory across a source correction (#47): a localized correction keeps unchanged English with its
// provenance and offers the earlier wording where the passage or its context changed. Fixture translations are
// synthetic; nothing calls a model.
const headers = {'X-Kanava-Client': 'carry-forward-tests'};
const row = (page: Page, id: number) => page.locator(`.pair-row[data-segment="${id}"]`);
const conversation = (page: Page) => page.locator('#passage-inspector .conversation');
async function show(page: Page, id: number) {
  await row(page, id).hover();
  await row(page, id).getByRole('button', {name: 'Review', exact: true}).click();
  await expect(conversation(page)).toBeVisible();
}
async function sources(page: Page) {
  await page.keyboard.press('ControlOrMeta+k');
  await page.keyboard.type('Sources');
  const option = page.getByRole('dialog', {name: 'Search', exact: true}).getByRole('option').first();
  await expect(option).toContainText('Sources');
  await page.keyboard.press('Enter');
  await expect(
    page
      .getByRole('region', {name: 'Settings', exact: true})
      .getByRole('region', {name: 'Sources', exact: true})
  ).toBeVisible();
}

test('a localized source correction keeps unchanged English with its provenance and offers the earlier wording', async ({
  page
}) => {
  const errors: string[] = [];
  page.on('pageerror', error => errors.push(error.message));
  const p = await (await page.request.post('/__test/carry/project', {headers})).json();
  await page.goto('/');
  await chooseProject(page, new RegExp(p.project.title));
  await expect(row(page, 1)).toContainText('Tibetan script.');
  // The earlier edition's passage 1 is Ready, so it is Ready that does not travel, not an approval never given.
  const parent = await page.getByLabel('Translation edition', {exact: true}).inputValue();
  expect(
    (
      await page.request.post(`/api/editions/${parent}/segments/1/ready`, {
        headers: {...headers, 'X-Operation-Id': crypto.randomUUID()},
        data: {revision: 1, acknowledge_findings: true}
      })
    ).ok()
  ).toBeTruthy();
  expect((await (await page.request.get(`/api/editions/${parent}/segments/1`)).json()).ready).toBe(true);

  await sources(page);
  await page.getByRole('button', {name: 'Edit source', exact: true}).click();
  const line = page.getByRole('textbox', {name: 'Source draft passage 3', exact: true});
  await line.fill('སེམས་ ཉིད་ཀྱི།');
  await page.getByLabel('Editorial reason', {exact: true}).fill('Correct the reading of line three.');
  await expect(page.locator('.source-edit-status')).toHaveText('Source draft saved');
  await page.getByRole('button', {name: 'Finish source edit', exact: true}).click();
  await expect(page.getByRole('dialog')).toContainText('Unchanged passages keep their English');
  await page.getByRole('button', {name: 'Finish and translate', exact: true}).click();
  await expect(page.getByRole('region', {name: 'Edit source', exact: true})).toHaveCount(0);
  // Both new editions are counted. Three passages in each could not keep their English; only one of them changed, so
  // none is called changed.
  await expect(
    page
      .locator('#notifications .notice')
      .filter({hasText: 'Kept the English of 4 passages across 2 editions; 6 passages left for translation.'})
  ).toBeVisible();

  // The new edition already holds the unchanged lines; the corrected line and its neighbours wait for translation.
  const eid = await page.getByLabel('Translation edition', {exact: true}).inputValue();
  const report = await (await page.request.get(`/api/editions/${eid}/carry-forward`)).json();
  expect(report.counts).toMatchObject({carried: 2, translate: 3, kept: 0});
  expect(
    report.entries.map((e: {segment_id: number; outcome: string; reason: string}) => [
      e.segment_id,
      e.outcome,
      e.reason
    ])
  ).toEqual([
    [1, 'carried', 'unchanged'],
    [2, 'translate', 'context_changed'],
    [3, 'translate', 'source_edited'],
    [4, 'translate', 'context_changed'],
    [5, 'carried', 'unchanged']
  ]);
  await expect(row(page, 1)).toContainText('Tibetan script.');
  await expect(row(page, 5)).toContainText('Primordial wisdom.');
  await expect(row(page, 3)).not.toContainText('Mind itself.');

  // Provenance: where the carried wording came from, what was checked, and that Ready did not travel.
  await show(page, 1);
  // Review says where the wording stands; History tells where it came from.
  await expect(conversation(page).locator('.conv-standing')).toContainText('Carried from');
  await expect(conversation(page).locator('.conv-standing')).toContainText(
    'Ready in the earlier edition does not carry over'
  );
  await page.getByRole('tab', {name: /^History/}).click();
  const carried = page
    .locator('#translation-versions .history-event')
    .filter({hasText: 'carried the accepted wording forward'});
  await expect(carried).toBeVisible();
  await expect(carried).toContainText('revision 1, passage 1 of the earlier source');
  await expect(carried).toContainText('Kept one alignment group');
  const state = await (await page.request.get(`/api/editions/${eid}/segments/1`)).json();
  expect(state.head.origin).toBe('memory_reuse');
  expect(state.ready).toBe(false);
  expect(state.memory.carried.revision.origin.translation_edition_id).toBe(parent);
  expect(state.memory.carried.revision.origin.human_ready_revision).toBe(1);
  await expect(carried).toContainText(
    'It was marked Ready in the earlier edition. Ready does not carry over'
  );
  await page.getByRole('tab', {name: /^Review/}).click();

  // The corrected line offers the earlier English explicitly; taking it makes a guarded working draft.
  await show(page, 3);
  const offered = conversation(page)
    .locator('.conv-thread')
    .filter({hasText: 'Earlier English for this passage'});
  await expect(offered).toContainText('The Tibetan of this passage was corrected');
  await expect(offered.locator('.conv-proposal')).toContainText('Mind itself.');
  await expect(offered).toContainText('It translated this earlier Tibetan:');
  await page.screenshot({path: 'test-results/carry-forward-suggestion.png'});
  // The first use fails and changes nothing: the wording is offered again, and the retry takes it.
  let refused = false;
  await page.route(`**/api/editions/${eid}/segments/3/memory-suggestions`, route => {
    if (refused) return route.continue();
    refused = true;
    return route.fulfill({
      status: 503,
      contentType: 'application/json',
      body: JSON.stringify({code: 'UNAVAILABLE', message: 'The library is busy; try again.'})
    });
  });
  const use = offered.getByRole('button', {name: 'Use this wording', exact: true});
  await use.click();
  await expect(page.locator('#notifications')).toContainText('The library is busy; try again.');
  await expect(use).toBeEnabled();
  await use.click();
  await expect(row(page, 3)).toContainText('Mind itself.');
  await expect
    .poll(
      async () => (await (await page.request.get(`/api/editions/${eid}/segments/3`)).json()).draft?.origin
    )
    .toBe('memory_reuse');
  expect(errors).toEqual([]);
});

test('an offered earlier wording never overwrites a newer draft the editor has not seen', async ({page}) => {
  const p = await (await page.request.post('/__test/carry/project', {headers})).json();
  const source = p.source_edition;
  const opened = await (
    await page.request.post(`/api/source-editions/${source.source_edition_id}/drafts/open`, {
      headers,
      data: {operation_id: crypto.randomUUID(), base_text_version_id: source.active_text_version_id}
    })
  ).json();
  const saved = await (
    await page.request.put(`/api/source-drafts/${opened.source_draft_id}`, {
      headers,
      data: {
        operation_id: crypto.randomUUID(),
        expected_revision: opened.entity_version,
        client_id: 'carry-forward-tests',
        reason: 'Correct the reading of line three.',
        passages: [{segment_id: 3, text: 'སེམས་ ཉིད་ཀྱི།'}]
      }
    })
  ).json();
  const finished = await page.request.post(`/api/source-drafts/${opened.source_draft_id}/finish`, {
    headers,
    data: {operation_id: crypto.randomUUID(), expected_revision: saved.entity_version}
  });
  expect(finished.ok(), await finished.text()).toBeTruthy();
  await page.goto('/');
  await chooseProject(page, new RegExp(p.project.title));
  const eid = await page.getByLabel('Translation edition', {exact: true}).inputValue();
  await show(page, 3);
  const offered = conversation(page)
    .locator('.conv-thread')
    .filter({hasText: 'Earlier English for this passage'});
  await expect(offered.getByRole('button', {name: 'Use this wording', exact: true})).toBeVisible();
  // Another window saves its own wording after the suggestion was shown here.
  const other = await page.request.put(`/api/editions/${eid}/segments/3/draft`, {
    headers,
    data: {
      client_id: 'another-window',
      operation_id: crypto.randomUUID(),
      expected_sequence: 0,
      expected_parent_revision: 0,
      text: 'Wording from another window.'
    }
  });
  expect(other.ok(), await other.text()).toBeTruthy();
  await offered.getByRole('button', {name: 'Use this wording', exact: true}).click();
  await expect(page.locator('#notifications .notice.error')).toBeVisible();
  const state = await (await page.request.get(`/api/editions/${eid}/segments/3`)).json();
  expect(state.draft.text).toBe('Wording from another window.');
  expect(state.draft.sequence).toBe(1);
});

test('a carried working draft whose word links travelled is only waiting to be accepted', async ({page}) => {
  const p = await (await page.request.post('/__test/carry/project', {headers})).json();
  const source = p.source_edition,
    parent = p.editions[0].translation_edition_id;
  // Another edition holds a working draft of passage 1 with the earlier edition's word links, and no accepted revision.
  const created = await page.request.post(`/api/projects/${p.project.project_id}/editions`, {
    headers: {...headers, 'X-Operation-Id': crypto.randomUUID()},
    data: {
      name: 'Draft edition',
      language: 'en',
      purpose: 'custom',
      source_edition_id: source.source_edition_id,
      text_version_id: source.active_text_version_id
    }
  });
  expect(created.ok(), await created.text()).toBeTruthy();
  const drafted = (await created.json()).edition.translation_edition_id;
  const head = (await (await page.request.get(`/api/editions/${parent}/segments/1`)).json()).head;
  const saved = await page.request.put(`/api/editions/${drafted}/segments/1/draft`, {
    headers,
    data: {
      client_id: 'carry-forward-tests',
      operation_id: crypto.randomUUID(),
      expected_sequence: 0,
      expected_parent_revision: 0,
      text: head.target_text,
      source_token_snapshot_id: head.source_token_snapshot_id,
      alignment: head.alignment
    }
  });
  expect(saved.ok(), await saved.text()).toBeTruthy();
  expect((await saved.json()).alignment_valid).toBe(true);
  const opened = await (
    await page.request.post(`/api/source-editions/${source.source_edition_id}/drafts/open`, {
      headers,
      data: {operation_id: crypto.randomUUID(), base_text_version_id: source.active_text_version_id}
    })
  ).json();
  const edited = await (
    await page.request.put(`/api/source-drafts/${opened.source_draft_id}`, {
      headers,
      data: {
        operation_id: crypto.randomUUID(),
        expected_revision: opened.entity_version,
        client_id: 'carry-forward-tests',
        reason: 'Correct the reading of line three.',
        passages: [{segment_id: 3, text: 'སེམས་ ཉིད་ཀྱི།'}]
      }
    })
  ).json();
  const finished = await page.request.post(`/api/source-drafts/${opened.source_draft_id}/finish`, {
    headers,
    data: {operation_id: crypto.randomUUID(), expected_revision: edited.entity_version}
  });
  expect(finished.ok(), await finished.text()).toBeTruthy();
  const child = (await finished.json()).editions.find(
    (e: {parent_edition_id: string}) => e.parent_edition_id === drafted
  ).translation_edition_id;
  const memory = (await (await page.request.get(`/api/editions/${child}/segments/1`)).json()).memory;
  expect(memory.carried.draft.carried.alignment_groups).toBeGreaterThan(0);
  expect(memory.carried.draft.checks).toContain('mapping_revalidated');
  await page.goto('/');
  await chooseProject(page, new RegExp(p.project.title));
  await page.getByLabel('Translation edition', {exact: true}).selectOption(child);
  await show(page, 1);
  await expect(conversation(page).locator('.conv-standing')).toContainText('Working draft carried from');
  await expect(conversation(page).locator('.conv-standing')).toContainText('waiting to be accepted');
  await expect(conversation(page).locator('.conv-standing')).not.toContainText('aligned');
});

test('Finish names what every new edition kept and left for translation, never one edition’s counts alone', async ({
  page
}) => {
  const p = await (await page.request.post('/__test/carry/project', {headers})).json();
  await page.goto('/');
  await chooseProject(page, new RegExp(p.project.title));
  await expect(row(page, 1)).toContainText('Tibetan script.');
  // A third edition's counts are added to the real answer for both editions: the notice sums them, it never picks one.
  await page.route('**/source-drafts/**/finish', async route => {
    const response = await route.fetch();
    const body = await response.json();
    body.carry_forward = [
      ...body.carry_forward,
      {...body.carry_forward[0], translation_edition_id: 'third', carried: 1, translate: 4}
    ];
    await route.fulfill({response, json: body});
  });
  await sources(page);
  await page.getByRole('button', {name: 'Edit source', exact: true}).click();
  await page.getByRole('textbox', {name: 'Source draft passage 3', exact: true}).fill('སེམས་ ཉིད་ཀྱི།');
  await page.getByLabel('Editorial reason', {exact: true}).fill('Correct the reading of line three.');
  await expect(page.locator('.source-edit-status')).toHaveText('Source draft saved');
  await page.getByRole('button', {name: 'Finish source edit', exact: true}).click();
  await page.getByRole('button', {name: 'Finish and translate', exact: true}).click();
  await expect(
    page.locator('#notifications .notice').filter({
      hasText: 'Kept the English of 5 passages across 3 editions; 10 passages left for translation.'
    })
  ).toBeVisible();
});

test('after Finish advances a derived source, Processing translates its current editions only (#343)', async ({
  page
}) => {
  test.setTimeout(90000);
  const p = await (await page.request.post('/__test/carry/project', {headers})).json(),
    pid = p.project.project_id;
  await page.goto('/');
  await chooseProject(page, new RegExp(p.project.title));
  await expect(row(page, 1)).toContainText('Tibetan script.');
  const detail = async () => (await page.request.get(`/api/projects/${pid}`)).json();
  type Ed = {translation_edition_id: string; source_edition_id: string; text_version_id: string};
  // Settings lists the sources in the project's order, each with its own Edit source.
  const correct = async (text: string, source = 0) => {
    await sources(page);
    await page.getByRole('button', {name: 'Edit source', exact: true}).nth(source).click();
    await page.getByRole('textbox', {name: 'Source draft passage 3', exact: true}).fill(text);
    await page.getByLabel('Editorial reason', {exact: true}).fill('Correct the reading of line three.');
    await expect(page.locator('.source-edit-status')).toHaveText('Source draft saved');
    await page.getByRole('button', {name: 'Finish source edit', exact: true}).click();
    await page.getByRole('button', {name: 'Finish and translate', exact: true}).click();
    await expect(page.getByRole('region', {name: 'Edit source', exact: true})).toHaveCount(0);
  };
  // The first correction derives a source; the second advances that derived source to a new version.
  await correct('སེམས་ ཉིད་ཀྱི།');
  const first = await detail(),
    derived = first.source_editions.find((s: {is_original: boolean}) => !s.is_original);
  const earlier: Ed[] = first.editions.filter((e: Ed) => e.source_edition_id === derived.source_edition_id);
  expect(earlier).toHaveLength(2);
  const kept = await Promise.all(
    earlier.map(
      async e =>
        (await (await page.request.get(`/api/editions/${e.translation_edition_id}/segments/1`)).json()).head
          .target_text
    )
  );
  await correct('སེམས་ ཉིད་ཀྱིས།', first.source_editions.indexOf(derived));
  const second = await detail(),
    advanced = second.source_editions.find(
      (s: {source_edition_id: string}) => s.source_edition_id === derived.source_edition_id
    );
  expect(advanced.active_text_version_id).not.toBe(derived.active_text_version_id);
  const current = second.editions
    .filter(
      (e: Ed) =>
        e.source_edition_id === derived.source_edition_id &&
        e.text_version_id === advanced.active_text_version_id
    )
    .map((e: Ed) => e.translation_edition_id);
  expect(current).toHaveLength(2);

  await menuCommand(page, 'Processing');
  const sent = page.waitForResponse(
    r => r.url().endsWith(`/api/projects/${pid}/process`) && r.request().method() === 'POST'
  );
  await page
    .getByRole('region', {name: 'Processing', exact: true})
    .getByRole('button', {name: 'Translate untranslated passages', exact: true})
    .click();
  const response = await sent;
  expect(response.ok(), await response.text()).toBeTruthy();
  expect([...response.request().postDataJSON().edition_ids].sort()).toEqual([...current].sort());
  // The earlier version's editions keep their translations as they were.
  for (const [index, e] of earlier.entries())
    expect(
      (await (await page.request.get(`/api/editions/${e.translation_edition_id}/segments/1`)).json()).head
        .target_text
    ).toBe(kept[index]);
});
