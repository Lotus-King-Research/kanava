import {test, expect, type Page} from '@playwright/test';
import {chooseProject} from './navigation_helpers';

const headers = {'X-Kanava-Client': 'external-review-display-fixture'};
const four = {
  question: 'Does the source identify the actor?',
  alternatives: 'No competing actor is supported.',
  evidence: 'The supplied source names the actor explicitly.',
  decision: 'Keep the wording because the source supports it.'
};
const retained = {
  record_id: 'external-record-1',
  run_id: 'external-run',
  segment_id: 1,
  reviewer_id: 'external-lead',
  context_id: 'review-context',
  ...four,
  outcome: 'keep',
  confidence: 0.8,
  severity: 'none',
  created_at: '2026-10-06T06:00:00Z',
  updated_at: '2026-10-06T06:00:00Z',
  currentness: {input_stale: false, output_stale: false, current_binding: 'binding', reasons: []},
  cited_reference_ids: ['reference-1'],
  exact_edit: null,
  correction: null,
  correction_history: [
    {
      proposal_id: 'earlier-proposal',
      editor_id: 'external-lead',
      session_id: 'editor-session',
      draft_sequence: 2,
      input_binding_ref: 'input-binding',
      output_binding_ref: 'output-binding',
      output_context_ref: 'output-context',
      applied_at: '2026-10-06T05:59:00Z'
    }
  ],
  reading: {
    initial_analysis: 'The source identifies the actor.',
    prior_exposure: 'current_translation',
    blindness: 'Prior exposure was declared.'
  },
  independently_verified: true,
  unresolved_verification_ids: [],
  verifications: [
    {
      verification_id: 'verification-1',
      reviewer_id: 'separate-checker',
      context_id: 'checker-context',
      cited_reference_ids: ['checker-only-1'],
      ...four,
      outcome: 'verified',
      confidence: 0.7,
      severity: 'none',
      independence: 'independent_declared_identity',
      stale: false,
      effective: true,
      resolved: false
    }
  ]
};

async function open(page: Page) {
  const project = await (await page.request.post('/__test/alignment/project', {headers})).json();
  await page.goto('/');
  await chooseProject(page, new RegExp(project.project.title));
  await page.locator('.text-scroll [data-segment="1"]').hover();
  await page
    .locator('.text-scroll [data-segment="1"]')
    .getByRole('button', {name: 'Alignment', exact: true})
    .click();
  await page.getByRole('tab', {name: /^Review/}).click();
}

test('Review shows the retained decision and bounded evidence without disturbing focus', async ({page}) => {
  let record = structuredClone(retained),
    reads = 0;
  const evidence = Array.from({length: 21}, (_, index) =>
    index === 0 || index === 20
      ? {
          reference_id: 'reference-1',
          kind: 'project_note',
          record_ref: 'hash-long',
          part: index === 0 ? 1 : 2,
          parts: 2,
          content_fragment: index === 0 ? '{"body":"Bounded ' : 'editorial evidence"}'
        }
      : {
          reference_id: `reference-${index + 1}`,
          kind: 'project_note',
          record_ref: `hash-${index + 1}`,
          part: 1,
          parts: 1,
          content: {
            body: `Retained editorial evidence ${index + 1}`,
            state: 'open',
            anchor_status: 'current',
            additional_segments: [1, 2]
          }
        }
  );
  const evidenceReads: number[] = [];
  let checkerReads = 0;
  await page.route(/\/api\/editions\/[^/]+\/segments\/1\/external-reviews\?/, route => {
    reads++;
    return route.fulfill({json: {items: [record], total: 1, next_offset: null}});
  });
  await page.route('**/api/review-records/external-record-1', route =>
    route.fulfill({json: {...record, history: []}})
  );
  await page.route(/\/api\/review-contexts\/review-context\/evidence\?/, route => {
    const offset = Number(new URL(route.request().url()).searchParams.get('offset'));
    evidenceReads.push(offset);
    return route.fulfill({
      json: {
        items: evidence.slice(offset, offset + 20),
        total: evidence.length,
        next_offset: offset === 0 ? 20 : null,
        page_bytes: 1000,
        byte_limit: 64000,
        execution_delivery_receipt: false
      }
    });
  });
  await page.route(/\/api\/review-contexts\/checker-context\/evidence\?/, route => {
    checkerReads++;
    expect(route.request().method()).toBe('GET');
    return route.fulfill({
      json: {
        items: [
          {
            reference_id: 'checker-only-1',
            kind: 'source_segment',
            record_ref: 'checker-only-hash',
            part: 1,
            parts: 1,
            content: {source_text: 'Retained checker-only wider neighboring evidence'}
          }
        ],
        total: 1,
        next_offset: null,
        page_bytes: 300,
        byte_limit: 64000,
        execution_delivery_receipt: false
      }
    });
  });
  await open(page);
  const card = page.locator('.external-review-card');
  for (const [heading, body] of Object.entries(four)) {
    const section = card.locator(`.external-review-part[data-review-anchor="${heading}"]`).first();
    await expect(section.getByRole('heading')).toHaveText(heading[0].toUpperCase() + heading.slice(1));
    await expect(section.locator('p')).toHaveText(body);
  }
  await card.locator('.external-review-verifications > summary').click();
  await expect(card.locator('.external-verification')).toContainText('Separate verification · verified');
  await card.getByText('Verification attribution and evidence', {exact: true}).click();
  const checkerEvidence = card.locator('.external-verification .external-review-evidence');
  await checkerEvidence.locator(':scope > summary').click();
  await expect(checkerEvidence).toContainText('Retained checker-only wider neighboring evidence');
  await expect(checkerEvidence).toContainText('source segment · cited');
  expect(checkerReads).toBe(1);
  await card.locator('.external-review-correction > summary').click();
  await card.getByText('Earlier correction · draft 2 · external-lead', {exact: true}).click();
  await expect(card.getByRole('link', {name: 'Applied output binding', exact: true})).toHaveAttribute(
    'href',
    '/api/artifacts/output-binding'
  );
  const leadEvidence = card.locator(':scope > .external-review-evidence'),
    summary = leadEvidence.locator(':scope > summary');
  await summary.click();
  await expect(leadEvidence).toContainText('20 of 21 evidence parts loaded');
  await card.getByRole('button', {name: 'More evidence', exact: true}).click();
  await expect(leadEvidence).toContainText('21 of 21 evidence parts loaded');
  await expect(card.locator('[data-reference-id="reference-1"]')).toHaveCount(2);
  expect(evidenceReads).toEqual([0, 20]);
  await summary.focus();
  const before = await page.locator('#inspector-tabpanel').evaluate(node => node.scrollTop),
    started = reads;
  await expect.poll(() => reads).toBeGreaterThan(started);
  await expect(summary).toBeFocused();
  expect(await page.locator('#inspector-tabpanel').evaluate(node => node.scrollTop)).toBe(before);
  // A new server decision updates after focus returns to the editor; retained disclosures stay open.
  const target = page.getByRole('textbox', {name: 'Translation passage 1', exact: true});
  await target.focus();
  await target.press('End');
  const caret = await target.evaluate(node => ({
    text: node.textContent,
    offset: getSelection()?.anchorOffset
  }));
  record = {
    ...record,
    decision: 'Keep the wording; the second source check supports it.',
    updated_at: '2026-10-06T06:01:00Z'
  };
  await expect(card.locator('.external-review-parts').first()).toContainText(record.decision);
  await expect(target).toBeFocused();
  expect(
    await target.evaluate(node => ({text: node.textContent, offset: getSelection()?.anchorOffset}))
  ).toEqual(caret);
  await expect(leadEvidence).toHaveAttribute('open', '');
  await expect(leadEvidence).toContainText('21 of 21 evidence parts loaded');
  // The passage conversation carries the decision once, under its threads, with the new-thread field above.
  await expect(page.locator('#passage-inspector .conversation .external-review-card')).toContainText(
    record.question
  );
  await expect(page.locator('#passage-inspector .conversation .external-review-card')).toContainText(
    record.decision
  );
  await expect(page.getByRole('textbox', {name: 'New note', exact: true})).toBeVisible();
});

test('review record pagination is explicit and complete', async ({page}) => {
  const records = Array.from({length: 21}, (_, index) => ({
    ...retained,
    record_id: `record-${index + 1}`,
    reviewer_id: `reviewer-${index + 1}`
  }));
  const offsets: number[] = [];
  await page.route(/\/api\/editions\/[^/]+\/segments\/1\/external-reviews\?/, route => {
    const offset = Number(new URL(route.request().url()).searchParams.get('offset'));
    offsets.push(offset);
    return route.fulfill({
      json: {
        items: records.slice(offset, offset + 20),
        total: records.length,
        next_offset: offset === 0 ? 20 : null
      }
    });
  });
  await open(page);
  await expect(page.locator('.external-review-status')).toHaveText(
    '1–20 of 21 review records · one page loaded'
  );
  await expect(page.locator('.external-review-card')).toHaveCount(20);
  await page.getByRole('button', {name: 'More reviews', exact: true}).click();
  await expect(page.locator('.external-review-status')).toHaveText(
    '21–21 of 21 review records · one page loaded'
  );
  await expect(page.locator('.external-review-card')).toHaveCount(1);
  await expect(page.locator('.external-review-card')).toContainText('reviewer-21');
  await page.getByRole('button', {name: 'Previous reviews', exact: true}).click();
  await expect(page.locator('.external-review-card')).toHaveCount(20);
  expect(offsets).toContain(20);
});
