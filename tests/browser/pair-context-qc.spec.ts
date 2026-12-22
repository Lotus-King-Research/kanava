import {test, expect, type Page} from '@playwright/test';
import {chooseProject, menuCommand} from './navigation_helpers';
const headers = {'X-Kanava-Client': 'pair-context-qc'};
async function setup(page: Page) {
  const project = await (await page.request.post('/__test/pairs/project', {headers})).json();
  await page.goto('/');
  await chooseProject(page, new RegExp(project.project.title));
  return project;
}
const row = (page: Page, id = 1) => page.locator(`.pair-row[data-segment="${id}"]`);

test('QC an uncertain pair autosave replays exactly once and preserves later typing', async ({page}) => {
  await setup(page);
  const eid = await page.getByLabel('Translation edition', {exact: true}).inputValue(),
    text = page.getByRole('textbox', {name: 'Translation passage 1', exact: true});
  let arrived!: () => void,
    release!: () => void,
    first = true;
  const sent = new Promise<void>(r => (arrived = r)),
    held = new Promise<void>(r => (release = r)),
    operations: string[] = [];
  await page.route(`**/editions/${eid}/segments/1/draft`, async route => {
    if (route.request().method() !== 'PUT') return route.continue();
    operations.push(route.request().postDataJSON().operation_id);
    const response = await route.fetch();
    if (first) {
      first = false;
      arrived();
      await held;
      await route.abort();
    } else await route.fulfill({response});
  });
  await text.fill('First durable checkpoint.');
  await sent;
  await text.fill('Later exact é བོད་ wording.');
  release();
  await expect(row(page).locator('.save-status')).toContainText('Not saved');
  await row(page).getByRole('button', {name: 'Retry save', exact: true}).click();
  await expect(row(page).locator('.save-status')).toHaveAttribute('data-activity', 'saved');
  await expect(text).toHaveText('Later exact é བོད་ wording.');
  const versions = await (await page.request.get(`/api/editions/${eid}/segments/1/versions`)).json();
  expect(versions.total).toBe(3);
  expect(versions.items.map((v: any) => v.text)).toEqual([
    'Later exact é བོད་ wording.',
    'First durable checkpoint.',
    'Tibetan text.'
  ]);
  expect(operations).toHaveLength(3);
  expect(operations[0]).toBe(operations[1]);
  expect(operations[2]).not.toBe(operations[0]);
});

test('QC switching projects dismisses the old context panes without losing note drafts', async ({page}) => {
  const first = await setup(page),
    second = await (await page.request.post('/__test/pairs/project', {headers})).json();
  // Project notes are a dialog, closed before moving on; its unfinished note is kept per project.
  await menuCommand(page, 'Notes');
  const composer = page
    .getByRole('region', {name: 'Notes', exact: true})
    .getByRole('textbox', {name: 'New note', exact: true});
  await composer.fill('Draft belonging only to the first project.');
  await page.keyboard.press('Escape');
  await row(page).hover();
  await row(page).getByRole('button', {name: 'History', exact: true}).click();
  await expect(page.locator('.version-inspector')).toBeVisible();
  await chooseProject(page, new RegExp(second.project.title));
  await expect(page.locator('.inspector')).toBeHidden();
  await expect(page.locator('.version-inspector')).toHaveCount(0);
  await menuCommand(page, 'Notes');
  await expect(composer).toHaveValue('');
  await page.keyboard.press('Escape');
  await chooseProject(page, new RegExp(first.project.title));
  await menuCommand(page, 'Notes');
  await expect(composer).toHaveValue('Draft belonging only to the first project.');
});

test('QC replaying a recovered pair save after reload does not create a duplicate version', async ({
  page
}) => {
  await setup(page);
  const eid = await page.getByLabel('Translation edition', {exact: true}).inputValue();
  let first = true;
  const ops: string[] = [];
  await page.route(`**/editions/${eid}/segments/1/draft`, async route => {
    if (route.request().method() !== 'PUT') return route.continue();
    ops.push(route.request().postDataJSON().operation_id);
    const response = await route.fetch();
    if (first) {
      first = false;
      await route.abort();
    } else await route.fulfill({response});
  });
  await page
    .getByRole('textbox', {name: 'Translation passage 1', exact: true})
    .fill('Saved despite a missing acknowledgement.');
  await expect(row(page).locator('.save-status')).toContainText('Not saved');
  await page.reload();
  await row(page).getByRole('button', {name: 'Review recovered local draft', exact: true}).click();
  await page.getByRole('button', {name: 'Restore as a new draft', exact: true}).click();
  await expect(page.getByRole('dialog', {name: 'Recover local draft', exact: true})).toHaveCount(0);
  expect(ops.length).toBeGreaterThanOrEqual(2);
  expect(new Set(ops).size).toBe(1);
  expect((await (await page.request.get(`/api/editions/${eid}/segments/1/versions`)).json()).total).toBe(2);
});

test('QC two windows retain independent unsaved recovery for the same translation pair', async ({
  page,
  context
}) => {
  const p = await setup(page),
    other = await context.newPage();
  await other.goto('/');
  await chooseProject(other, new RegExp(p.project.title));
  const fail = async (p: Page) =>
    p.route('**/api/editions/*/segments/1/draft', route =>
      route.request().method() === 'PUT' ? route.abort() : route.continue()
    );
  await fail(page);
  await fail(other);
  await page.getByRole('textbox', {name: 'Translation passage 1', exact: true}).fill('Window one recovery.');
  await expect(row(page).locator('.save-status')).toContainText('Not saved');
  await other.getByRole('textbox', {name: 'Translation passage 1', exact: true}).fill('Window two recovery.');
  await expect(row(other).locator('.save-status')).toContainText('Not saved');
  const copies = await page.evaluate(
    () =>
      new Promise<any[]>((resolve, reject) => {
        const request = indexedDB.open('kanava-drafts', 1);
        request.onsuccess = () => {
          const db = request.result,
            read = db.transaction('pending').objectStore('pending').getAll();
          read.onsuccess = () => {
            resolve(read.result);
            db.close();
          };
          read.onerror = () => reject(read.error);
        };
      })
  );
  expect(copies.map(c => c.text).sort()).toEqual(['Window one recovery.', 'Window two recovery.']);
  expect(new Set(copies.map(c => c.client)).size).toBe(2);
  await page.reload();
  await expect(row(page).getByRole('button', {name: /Review recovered local draft/})).toHaveCount(2);
  await other.close();
});

test('QC selecting read-only version text cannot format an earlier live translation selection', async ({
  page
}) => {
  await setup(page);
  const text = page.getByRole('textbox', {name: 'Translation passage 1', exact: true});
  await text.focus();
  const selectText = async (selector: string) =>
    page.locator(selector).evaluate(node => {
      const range = document.createRange();
      range.selectNodeContents(node);
      getSelection()!.removeAllRanges();
      getSelection()!.addRange(range);
    });
  await selectText('.pair-row[data-segment="1"] .target-text');
  await expect(page.getByRole('button', {name: 'Bold', exact: true})).toBeVisible();
  await row(page).hover();
  await row(page).getByRole('button', {name: 'History', exact: true}).click();
  await selectText('.version-entry:first-child .version-text');
  // Formatting is offered only over a live translation selection.
  await expect(page.getByRole('toolbar', {name: 'Selection', exact: true})).toBeHidden();
  await page.keyboard.press('ControlOrMeta+k');
  await page.keyboard.type('Bold');
  await expect(page.locator('[role=option][data-entry="edit.bold"]')).toHaveCount(0);
  await page.keyboard.press('Escape');
  await expect(text).toHaveText('Tibetan text.');
});

test('QC a new comment does not destroy the original post selection', async ({page}) => {
  const p = await setup(page),
    eid = await page.getByLabel('Translation edition', {exact: true}).inputValue(),
    pid = p.project.project_id;
  const create = async (body: string, parent_id: string | null) => {
    const response = await page.request.post(`/api/projects/${pid}/threads`, {
      headers,
      data: {
        operation_id: crypto.randomUUID(),
        note_id: crypto.randomUUID(),
        edition_id: eid,
        segment_id: 1,
        body,
        parent_id,
        assigned_to: 'reviewer'
      }
    });
    expect(response.ok()).toBe(true);
    return response.json();
  };
  const note = await create('Selected words stay readable.', null);
  await row(page).hover();
  await row(page).getByRole('button', {name: 'Review', exact: true}).click();
  const card = page.locator(`[data-thread="note:${note.annotation_id}"]`);
  await card
    .locator('.conv-message')
    .first()
    .locator('[data-note-field="body"]')
    .evaluate(node => {
      const range = document.createRange();
      range.selectNodeContents(node);
      getSelection()!.removeAllRanges();
      getSelection()!.addRange(range);
    });
  await create('Incoming comment.', note.annotation_id);
  await expect(card.locator('.conv-message')).toHaveCount(2, {timeout: 15000});
  expect(await page.evaluate(() => getSelection()?.toString())).toBe('Selected words stay readable.');
});

test('QC an older same-pair response cannot replace a newer passage context', async ({page}) => {
  await setup(page);
  const eid = await page.getByLabel('Translation edition', {exact: true}).inputValue();
  let first = true,
    arrived!: () => void,
    release!: () => void;
  const sent = new Promise<void>(r => (arrived = r)),
    held = new Promise<void>(r => (release = r));
  await page.route(`**/editions/${eid}/segments/1`, async route => {
    const response = await route.fetch();
    if (first) {
      first = false;
      arrived();
      await held;
    }
    await route.fulfill({response});
  });
  await row(page).getByRole('button', {name: 'Select passage 1', exact: true}).click();
  await sent;
  const response = await page.request.put(`/api/editions/${eid}/segments/1/draft`, {
    headers,
    data: {
      client_id: 'fixture',
      operation_id: crypto.randomUUID(),
      expected_sequence: 0,
      expected_parent_revision: 1,
      text: 'Current wording.'
    }
  });
  expect(response.ok()).toBe(true);
  await page.getByRole('button', {name: 'Read', exact: true}).click();
  await page.getByRole('button', {name: 'Translate', exact: true}).click();
  await row(page).hover();
  await row(page).getByRole('button', {name: 'Words', exact: true}).click();
  const context = page.locator('#passage-inspector .inspector-context'),
    wording = page.getByRole('textbox', {name: 'Translation passage 1', exact: true});
  await expect(context).toHaveText('Current wording.');
  const delayed = page.waitForResponse(r => r.url().endsWith(`/segments/1`));
  release();
  await delayed;
  await page.waitForTimeout(250);
  await expect(context).toHaveText('Current wording.');
  await expect(wording).toHaveText('Current wording.');
});

test('QC simultaneous boundary and Words loads retain both exact pair contexts', async ({page}) => {
  await setup(page);
  const eid = await page.getByLabel('Translation edition', {exact: true}).inputValue();
  let firstArrived!: () => void,
    secondArrived!: () => void,
    releaseFirst!: () => void,
    releaseSecond!: () => void,
    calls = 0;
  const first = new Promise<void>(r => (firstArrived = r)),
    second = new Promise<void>(r => (secondArrived = r)),
    one = new Promise<void>(r => (releaseFirst = r)),
    two = new Promise<void>(r => (releaseSecond = r));
  await page.route(`**/editions/${eid}/segments/1`, async route => {
    const n = ++calls,
      response = await route.fetch();
    if (n === 1) {
      firstArrived();
      await one;
    }
    if (n === 2) {
      secondArrived();
      await two;
    }
    await route.fulfill({response});
  });
  try {
    await row(page).hover();
    await row(page).getByRole('button', {name: 'Word boundaries', exact: true}).click();
    await first;
    await row(page).hover();
    await row(page).getByRole('button', {name: 'Words', exact: true}).click();
    await second;
    const old = page.waitForResponse(r => r.url().endsWith(`/editions/${eid}/segments/1`));
    releaseFirst();
    await old;
    await page.waitForTimeout(120);
    releaseSecond();
    await expect(row(page).locator('.word-boundary-editor')).toBeVisible();
    await expect(page.locator('#passage-inspector .inspector-context')).toHaveText('Tibetan text.');
    await expect
      .poll(() =>
        row(page)
          .locator('.pair-disclosure')
          .evaluate(n =>
            Math.abs(n.getBoundingClientRect().height - n.firstElementChild!.getBoundingClientRect().height)
          )
      )
      .toBeLessThan(1);
    await expect(row(page).getByRole('button', {name: 'Word boundaries', exact: true})).toHaveAttribute(
      'aria-expanded',
      'true'
    );
    await expect(row(page).getByRole('button', {name: 'Words', exact: true})).toHaveAttribute(
      'aria-expanded',
      'true'
    );
  } finally {
    releaseFirst();
    releaseSecond();
  }
});

test('QC annotation presence is visibly indicated without an early or duplicate tooltip', async ({page}) => {
  const p = await setup(page),
    eid = await page.getByLabel('Translation edition', {exact: true}).inputValue();
  const response = await page.request.post(`/api/projects/${p.project.project_id}/threads`, {
    headers,
    data: {
      operation_id: crypto.randomUUID(),
      note_id: crypto.randomUUID(),
      edition_id: eid,
      segment_id: 1,
      body: 'Visible unresolved annotation.',
      assigned_to: 'reviewer'
    }
  });
  expect(response.ok()).toBe(true);
  const icon = row(page).getByRole('button', {name: 'Review', exact: true});
  await row(page).hover();
  await icon.click();
  await expect(icon).toHaveAttribute('data-has-notes', 'true');
  await row(page).hover();
  await icon.click();
  await expect
    .poll(() =>
      icon.evaluate(n =>
        ['::before', '::after'].some(pseudo => {
          const s = getComputedStyle(n, pseudo);
          return (
            s.content === '""' &&
            s.display !== 'none' &&
            Number(s.opacity) > 0 &&
            parseFloat(s.width) >= 3 &&
            parseFloat(s.height) >= 3
          );
        })
      )
    )
    .toBe(true);
  // Tooltips wait half a second (stage 4), so none shows early.
  await row(page).hover();
  await icon.hover();
  await page.waitForTimeout(300);
  await expect(page.getByRole('tooltip')).not.toBeVisible();
  await expect(page.getByRole('tooltip')).toContainText('1 note, 1 open', {timeout: 3000});
});
