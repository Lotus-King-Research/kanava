import {glossaryTerms, menuCommand, openGuidelines} from './navigation_helpers';
import {chooseProject} from './navigation_helpers';
import {test, expect, type Page} from '@playwright/test';
const headers = {'X-Kanava-Client': 'policy-draft-fixture', 'X-Operation-Id': 'unused'};
async function open(page: Page, project?: any) {
  const p = project ?? (await (await page.request.post('/__test/alignment/project', {headers})).json());
  await page.goto('/');
  await chooseProject(page, new RegExp(p.project.title));
  await openGuidelines(page);
  await expect(page.getByRole('textbox', {name: 'Style and voice', exact: true})).toBeVisible();
  return p;
}
async function draftSaved(page: Page) {
  await expect(page.locator('.policy-save-status')).toHaveText(
    'Changes saved · apply them to use them in translation.'
  );
}
async function apply(page: Page, revision: number) {
  await page.getByRole('button', {name: 'Apply changes', exact: true}).click();
  await expect(page.locator('.policy-save-status')).toHaveText(`Saved revision ${revision}`);
}

test('unfinished glossary and guidelines recover in a fresh browser with no local storage and no implicit policy application', async ({
  page,
  browser
}) => {
  // The Glossary edits a collection once it exists: Guidelines creates it, empty, and the rest stays a draft.
  const p = await open(page);
  await apply(page, 1);
  await page.getByLabel('Collection name', {exact: true}).fill('Portable unfinished policy');
  await page.getByRole('textbox', {name: 'Style and voice', exact: true}).fill('Exact unpublished style.');
  await menuCommand(page, 'Glossary');
  await glossaryTerms(page);
  await page.getByRole('button', {name: '+ Add term', exact: true}).click();
  await page.getByLabel('Tibetan term', {exact: true}).fill('བོད་');
  await draftSaved(page);
  const eid = await page.getByLabel('Translation edition', {exact: true}).inputValue();
  const original = (await (await page.request.get(`/api/editions/${eid}/policy-drafts`)).json()).items[0];
  expect(
    (await (await page.request.get('/api/policies')).json())
      .filter((c: any) => c.scope_id === p.project.project_id)
      .map((c: any) => [c.revision, c.name, c.entries.length, c.guidelines.style])
  ).toEqual([[1, 'Glossary and guidelines', 0, '']]);
  await page.close();
  const context = await browser.newContext();
  const next = await context.newPage();
  try {
    await open(next, p);
    await next.getByRole('button', {name: 'Recover unsaved changes', exact: true}).click();
    const modal = next.getByRole('dialog', {name: 'Recover unsaved changes', exact: true});
    await modal.getByRole('button', {name: /^Portable unfinished policy · library draft/}).click();
    await expect(modal).toContainText('Exact unpublished style.');
    await expect(modal).toContainText('བོད་');
    await modal.getByRole('button', {name: 'Copy draft into this window', exact: true}).click();
    await expect(modal).toHaveCount(0);
    await draftSaved(next);
    await expect(next.getByRole('textbox', {name: 'Style and voice', exact: true})).toHaveText(
      'Exact unpublished style.'
    );
    await menuCommand(next, 'Glossary');
    await glossaryTerms(next);
    await next.locator('.glossary-entry summary').click();
    await expect(next.getByLabel('Preferred translation', {exact: true})).toHaveValue('');
    await next.getByLabel('Preferred translation', {exact: true}).fill('Tibetan');
    await apply(next, 2);
    const retained = await (await next.request.get(`/api/policy-drafts/${original.id}`)).json();
    expect(retained.state).toBe('active');
    expect(retained.policy.entries[0].preferred).toBe('');
  } finally {
    await context.close();
  }
});

test('explicit conflict choices combine independent fields and remain a draft until revision save', async ({
  page
}) => {
  await open(page);
  const style = page.getByRole('textbox', {name: 'Style and voice', exact: true});
  await style.fill('Original style.');
  await apply(page, 1);
  const policyId = await page.getByLabel('Collection', {exact: true}).inputValue();
  const policy = (await (await page.request.get(`/api/policies/${policyId}/revisions/1`)).json()).policy;
  await style.fill('My style.');
  await page.getByRole('textbox', {name: 'Project context', exact: true}).fill('My independent context.');
  await draftSaved(page);
  await page.request.put(`/api/policies/${policyId}`, {
    headers: {...headers, 'X-Operation-Id': crypto.randomUUID()},
    data: {
      name: policy.name,
      scope: policy.scope,
      scope_id: policy.scope_id,
      expected_revision: 1,
      entries: policy.entries,
      guidelines: {...policy.guidelines, style: 'Saved style.', translation: 'Saved instructions.'},
      active: true
    }
  });
  await page.getByRole('button', {name: 'Apply changes', exact: true}).click();
  await expect(page.locator('.policy-save-status')).toContainText('Changed elsewhere');
  await page.getByRole('button', {name: 'Compare with saved version', exact: true}).click();
  const modal = page.getByRole('dialog', {name: 'Compare changes', exact: true});
  await expect(modal).toContainText('My style.');
  await expect(modal).toContainText('Saved style.');
  await modal.getByRole('button', {name: 'Use merged draft', exact: true}).click();
  await expect(
    page.getByText('Choose the draft or saved value for every conflicting field.', {exact: true})
  ).toBeVisible();
  await page.getByLabel('Resolve Style and voice', {exact: true}).selectOption('local');
  await page.screenshot({path: 'test-results/policy-draft-conflict.png'});
  await modal.getByRole('button', {name: 'Use merged draft', exact: true}).click();
  await draftSaved(page);
  await expect(style).toHaveText('My style.');
  await expect(page.getByRole('textbox', {name: 'Translation instructions', exact: true})).toHaveText(
    'Saved instructions.'
  );
  await expect(page.getByRole('textbox', {name: 'Project context', exact: true})).toHaveText(
    'My independent context.'
  );
  expect((await (await page.request.get(`/api/policies/${policyId}/history`)).json()).items).toHaveLength(2);
  await apply(page, 3);
});

test('a lost draft acknowledgement replays its exact checkpoint after reload', async ({page}) => {
  await open(page);
  let draftId = '';
  await page.route('**/api/policy-drafts/*', async route => {
    if (route.request().method() !== 'PUT') return route.continue();
    draftId = route.request().url().split('/').at(-1)!;
    await route.fetch();
    await route.abort('failed');
  });
  await page.getByRole('textbox', {name: 'Style and voice', exact: true}).fill('Retain this exact draft.');
  await expect(page.locator('.policy-save-status')).toContainText('Draft save failed');
  await page.unroute('**/api/policy-drafts/*');
  await page.reload();
  await openGuidelines(page);
  await page.getByRole('button', {name: 'Retry draft save', exact: true}).click();
  await draftSaved(page);
  const saved = await (await page.request.get(`/api/policy-drafts/${draftId}`)).json();
  expect(saved.sequence).toBe(1);
  expect(saved.policy.guidelines.style).toBe('Retain this exact draft.');
});

test('typing after an uncertain revision acknowledgement survives reconciliation as a later draft', async ({
  page
}) => {
  await open(page);
  const style = page.getByRole('textbox', {name: 'Style and voice', exact: true});
  await style.fill('First applied style.');
  let policyId = '';
  await page.route('**/api/policy-drafts/*/apply', async route => {
    const response = await route.fetch();
    policyId = (await response.json()).policy.policy_id;
    await route.abort('failed');
  });
  await page.getByRole('button', {name: 'Apply changes', exact: true}).click();
  await expect(page.getByText('Failed to fetch', {exact: true})).toBeVisible();
  await page.unroute('**/api/policy-drafts/*/apply');
  await style.fill('Later unpublished edits.');
  await draftSaved(page);
  await expect(style).toHaveText('Later unpublished edits.');
  expect((await (await page.request.get(`/api/policies/${policyId}/history`)).json()).items).toHaveLength(1);
  await apply(page, 2);
  expect(
    (await (await page.request.get(`/api/policies/${policyId}/revisions/2`)).json()).policy.guidelines.style
  ).toBe('Later unpublished edits.');
});

test('policy composition retains the final text before allowing a panel switch', async ({page}) => {
  const p = await open(page);
  const style = page.getByRole('textbox', {name: 'Style and voice', exact: true});
  const writes: string[] = [];
  page.on('request', request => {
    if (request.method() === 'PUT' && request.url().includes('/api/policy-drafts/'))
      writes.push(request.postDataJSON().policy.guidelines.style);
  });
  await style.evaluate(node => {
    node.dispatchEvent(new CompositionEvent('compositionstart', {bubbles: true}));
    node.textContent = 'བོ';
    node.dispatchEvent(new InputEvent('input', {bubbles: true, isComposing: true}));
  });
  await menuCommand(page, 'Glossary');
  await expect(style).toBeVisible();
  expect(writes).toEqual([]);
  await style.evaluate(node => {
    node.textContent = 'བོད་';
    node.dispatchEvent(new CompositionEvent('compositionend', {bubbles: true}));
  });
  await expect(page.locator('.fullscreen-view[data-view=glossary] .glossary-pane')).toBeVisible();
  expect(writes).toEqual(['བོད་']);
  expect(
    (await (await page.request.get('/api/policies')).json()).filter(
      (c: any) => c.scope_id === p.project.project_id
    )
  ).toHaveLength(0);
});

// Two open windows never share an identity (#120); a window opened after another closed takes up its identity and drafts.
test("a window that takes up a closed window's drafts can retain its conflicting checkpoint as a separate draft", async ({
  page,
  context
}) => {
  const p = await open(page);
  const style = page.getByRole('textbox', {name: 'Style and voice', exact: true});
  await style.fill('Initial saved style.');
  await apply(page, 1);
  await style.fill('First unfinished draft.');
  await draftSaved(page);
  const client = await page.evaluate(() => sessionStorage.getItem('kanava-client'));
  const eid = await page.getByLabel('Translation edition', {exact: true}).inputValue();
  await page.close();
  const second = await context.newPage();
  await open(second, p);
  await expect(second.getByRole('textbox', {name: 'Style and voice', exact: true})).toHaveText(
    'First unfinished draft.'
  );
  expect(await second.evaluate(() => sessionStorage.getItem('kanava-client'))).toBe(client);
  // The same draft moves on under that identity elsewhere, as an earlier answer replayed would.
  const id = (await (await second.request.get(`/api/editions/${eid}/policy-drafts`)).json()).items[0].id,
    draft = await (await second.request.get(`/api/policy-drafts/${id}`)).json();
  expect(
    (
      await second.request.put(`/api/policy-drafts/${id}`, {
        headers: {'X-Kanava-Client': client!, 'X-Operation-Id': crypto.randomUUID()},
        data: {
          client_id: client,
          project_id: p.project.project_id,
          translation_edition_id: eid,
          expected_sequence: draft.sequence,
          policy: {
            ...draft.policy,
            guidelines: {...draft.policy.guidelines, style: 'Newer first-window draft.'}
          }
        }
      })
    ).ok()
  ).toBeTruthy();
  await second
    .getByRole('textbox', {name: 'Style and voice', exact: true})
    .fill('Conflicting second-window draft.');
  await expect(second.locator('.policy-save-status')).toContainText('Changed elsewhere');
  await second.getByRole('button', {name: 'Keep as a separate draft', exact: true}).click();
  await draftSaved(second);
  await second.reload();
  await openGuidelines(second);
  await expect(second.getByRole('textbox', {name: 'Style and voice', exact: true})).toHaveText(
    'Conflicting second-window draft.'
  );
  const drafts = (await (await second.request.get(`/api/editions/${eid}/policy-drafts`)).json()).items;
  const bodies = await Promise.all(
    drafts.map(
      async (d: any) =>
        (await (await second.request.get(`/api/policy-drafts/${d.id}`)).json()).policy.guidelines.style
    )
  );
  expect(bodies).toContain('Newer first-window draft.');
  expect(bodies).toContain('Conflicting second-window draft.');
});

test('legacy browser drafts and their uncertain save identities migrate without a duplicate revision', async ({
  page
}) => {
  const p = await open(page);
  const eid = await page.getByLabel('Translation edition', {exact: true}).inputValue();
  const library = (await (await page.request.get('/api/appearance/context')).json()).library_id;
  const policyId = 'legacy-' + crypto.randomUUID(),
    saveId = crypto.randomUUID();
  const payload = {
    name: 'Legacy collection',
    scope: 'project',
    scope_id: p.project.project_id,
    expected_revision: 0,
    entries: [],
    guidelines: {translation: '', terminology: '', context: '', style: 'Exact legacy style.'},
    active: true
  };
  expect(
    (
      await page.request.put(`/api/policies/${policyId}`, {
        headers: {...headers, 'X-Operation-Id': saveId},
        data: payload
      })
    ).ok()
  ).toBeTruthy();
  await page.evaluate(
    ({library, p, eid, policyId, saveId, payload}) => {
      const client = sessionStorage.getItem('kanava-client');
      const key = `kanava-policy-draft:${library}:${client}:${policyId}`;
      localStorage.setItem(
        key,
        JSON.stringify({...payload, expected_revision: undefined, policy_id: policyId, revision: 0})
      );
      localStorage.setItem(
        key + ':operation',
        JSON.stringify({identity: saveId, payload: JSON.stringify(payload)})
      );
      const choice = `kanava-policy-choice:${library}:${client}:${p.project.project_id}:${eid}`;
      localStorage.setItem(choice, policyId);
      localStorage.removeItem(choice + ':draft');
    },
    {library, p, eid, policyId, saveId, payload}
  );
  await page.reload();
  await openGuidelines(page);
  await expect(page.getByRole('textbox', {name: 'Style and voice', exact: true})).toHaveText(
    'Exact legacy style.'
  );
  await apply(page, 1);
  expect((await (await page.request.get(`/api/policies/${policyId}/history`)).json()).items).toHaveLength(1);
});

test('a delayed revision acknowledgement cannot replace a newer recovered draft of the same collection', async ({
  page
}) => {
  await open(page);
  const style = page.getByRole('textbox', {name: 'Style and voice', exact: true});
  await page.getByLabel('Collection name', {exact: true}).fill('Same collection race');
  await style.fill('Original applied text.');
  let release!: () => void, received!: () => void;
  const held = new Promise<void>(resolve => {
      release = resolve;
    }),
    sent = new Promise<void>(resolve => {
      received = resolve;
    });
  let first = true;
  await page.route('**/api/policy-drafts/*/apply', async route => {
    if (!first) return route.continue();
    first = false;
    const response = await route.fetch();
    received();
    await held;
    await route.fulfill({response});
  });
  await page.getByRole('button', {name: 'Apply changes', exact: true}).click();
  await sent;
  await page.getByRole('button', {name: 'Recover unsaved changes', exact: true}).click();
  const modal = page.getByRole('dialog', {name: 'Recover unsaved changes', exact: true});
  await modal.getByRole('button', {name: /^Same collection race ·/}).click();
  await modal.getByRole('button', {name: 'Copy draft into this window', exact: true}).click();
  await expect(modal).toHaveCount(0);
  await style.fill('Newly recovered unfinished text.');
  await draftSaved(page);
  release();
  await expect(page.getByText('Changes applied.', {exact: true})).toBeVisible();
  await draftSaved(page);
  await expect(style).toHaveText('Newly recovered unfinished text.');
  await page.reload();
  await openGuidelines(page);
  await expect(style).toHaveText('Newly recovered unfinished text.');
});
