import {test, expect, type Page} from '@playwright/test';
import {chooseProject, settingsSection} from './navigation_helpers';

// Stage 4 (#8, and #3): the command layer. Every check here drives Kanava from the keyboard unless it
// is about the pointer (tooltips, the selection bubble), and uses the synthetic rhythm fixture:
// 22 passages; 9 has an AI finding, 13 is "Celestial palaces are present.", 21 is "Virtue!", 22 is untranslated.
const headers = {'X-Kanava-Client': 'kanava-local-v1'};
async function rhythm(page: Page) {
  const p = await (await page.request.post('/__test/rhythm/project', {headers})).json();
  await page.goto('/');
  await chooseProject(page, new RegExp(p.project.title));
  await expect(row(page, 1)).toBeVisible();
  const eid = await page.getByLabel('Translation edition', {exact: true}).inputValue();
  return {p, eid};
}
const row = (page: Page, id: number) => page.locator(`.pair-row[data-segment="${id}"]`);
const text = (page: Page, id: number) =>
  page.getByRole('textbox', {name: `Translation passage ${id}`, exact: true});
const state = async (page: Page, eid: string, id: number) =>
  await (await page.request.get(`/api/editions/${eid}/segments/${id}`)).json();
const tab = (page: Page, name: string) => page.getByRole('tab', {name: new RegExp(`^${name}`)});
async function palette(page: Page, command: string) {
  await page.keyboard.press('ControlOrMeta+k');
  const dialog = page.getByRole('dialog', {name: 'Search', exact: true});
  await expect(dialog).toBeVisible();
  await page.keyboard.type(command);
  await expect(dialog.getByRole('option').first()).toContainText(command);
  await page.keyboard.press('Enter');
  await expect(dialog).toBeHidden();
}

test('⌘K Search lists every command with its keys, and every control in the bar, the rail and the menu', async ({
  page
}) => {
  await rhythm(page);
  await page.getByRole('button', {name: 'Application menu', exact: true}).click();
  await expect(page.getByRole('menu', {name: 'Application menu', exact: true})).toBeVisible();
  const controls = await page.evaluate(() =>
    [
      ...document.querySelectorAll<HTMLButtonElement>(
        '.app-bar button, .outline-rail button:not(.rail-heading), .app-menu button'
      )
    ]
      .filter(node => node.checkVisibility() && !node.disabled)
      .map(node => ({
        command: node.dataset.command ?? '',
        name: node.getAttribute('aria-label') || node.textContent!.trim()
      }))
  );
  // Nothing in the chrome is outside the registry; the rail's headings are the text's own contents.
  expect(controls.filter(control => !control.command)).toEqual([]);
  expect(controls.length).toBeGreaterThanOrEqual(20);
  await page.keyboard.press('Escape');
  await page.keyboard.press('ControlOrMeta+k');
  const dialog = page.getByRole('dialog', {name: 'Search', exact: true});
  await expect(dialog.getByRole('combobox', {name: 'Search'})).toBeFocused();
  const listed = await dialog
    .getByRole('option')
    .evaluateAll(nodes => nodes.map(node => (node as HTMLElement).dataset.entry));
  // The bar's Search field is this list itself.
  for (const control of controls.filter(control => control.command !== 'palette'))
    expect(listed, control.name).toContain(control.command);
  // Every command with a shortcut shows it, in the same words the tooltips use.
  const keys = await dialog
    .getByRole('option')
    .evaluateAll(nodes =>
      Object.fromEntries(
        nodes.map(node => [(node as HTMLElement).dataset.entry, node.querySelector('kbd')?.textContent ?? ''])
      )
    );
  expect(keys['find']).toMatch(/^(⌘F|Ctrl\+F) · \/$/);
  expect(keys['switcher']).toMatch(/^(⌘P|Ctrl\+P)$/);
  expect(keys['history.back']).toMatch(/^(⌘\[|Ctrl\+\[)$/);
  expect(keys['region.next']).toMatch(/^F6 · /);
  expect(keys['text.larger']).toMatch(/^(⌘⌥=|Ctrl\+Alt\+=)$/);
  expect(keys['settings']).toMatch(/^(⌘⌥,|Ctrl\+Alt\+,)$/);
  // Words find commands by what they do; Enter runs the first.
  await page.keyboard.type('translation guidelines');
  await expect(dialog.getByRole('option').first()).toHaveAttribute('data-entry', 'guidelines');
  await page.keyboard.press('Enter');
  await expect(page.getByRole('region', {name: 'Guidelines', exact: true})).toBeVisible();
  await page.keyboard.press('Escape');
  await expect(page.getByRole('region', {name: 'Guidelines', exact: true})).toHaveCount(0);
  // The Keyboard shortcuts section of Settings is generated from the same registry.
  await page.keyboard.press('ControlOrMeta+Slash');
  const help = page
    .getByRole('region', {name: 'Settings', exact: true})
    .getByRole('region', {name: 'Keyboard shortcuts', exact: true});
  await expect(help).toContainText('Larger text');
  // Search is one of its groups, in the names the bar, the menu and the places use.
  const model = help.getByRole('region', {name: 'Search', exact: true});
  for (const words of ['Search', 'Search for a passage or project', 'Find in text', 'Project search'])
    await expect(model).toContainText(words);
  await page.keyboard.press('Escape');
});

test('rapid pipeline changes both persist while the first request is pending', async ({page}) => {
  const {p} = await rhythm(page),
    project = p.project.project_id;
  let release!: () => void,
    started!: () => void,
    completed!: () => void,
    observed = false;
  const held = new Promise<void>(resolve => {
    release = resolve;
  });
  const requested = new Promise<void>(resolve => {
    started = resolve;
  });
  const done = new Promise<void>(resolve => {
    completed = resolve;
  });
  await page.route(`**/projects/${project}/pipeline`, async route => {
    if (observed) {
      await route.continue();
      return;
    }
    observed = true;
    started();
    await held;
    try {
      await route.continue();
    } finally {
      completed();
    }
  });
  try {
    await page.keyboard.press('ControlOrMeta+k');
    await page.getByRole('combobox', {name: 'Search', exact: true}).fill('pipeline');
    await page.locator('[data-entry="pipeline:auto_translate"]').click();
    await requested;
    await page.locator('[data-entry="pipeline:auto_review"]').click();
    release();
    await done;
    await expect
      .poll(async () => {
        const detail = await (await page.request.get(`/api/projects/${project}`)).json();
        return [detail.pipeline.auto_translate, detail.pipeline.auto_review];
      })
      .toEqual([false, false]);
  } finally {
    release();
    if (observed) await done;
    await page.unroute(`**/projects/${project}/pipeline`);
  }
});

test('two rapid changes to the same pipeline stage toggle it twice', async ({page}) => {
  const {p} = await rhythm(page),
    project = p.project.project_id;
  let release!: () => void,
    started!: () => void,
    completed!: () => void,
    requests = 0;
  const held = new Promise<void>(resolve => {
    release = resolve;
  });
  const requested = new Promise<void>(resolve => {
    started = resolve;
  });
  const done = new Promise<void>(resolve => {
    completed = resolve;
  });
  await page.route(`**/projects/${project}/pipeline`, async route => {
    if (++requests > 1) {
      await route.continue();
      return;
    }
    started();
    await held;
    try {
      await route.continue();
    } finally {
      completed();
    }
  });
  try {
    await page.keyboard.press('ControlOrMeta+k');
    await page.getByRole('combobox', {name: 'Search', exact: true}).fill('pipeline');
    const option = page.locator('[data-entry="pipeline:auto_translate"]');
    await option.click();
    await requested;
    await option.click();
    release();
    await done;
    await expect.poll(() => requests).toBe(2);
    await expect
      .poll(
        async () =>
          (await (await page.request.get(`/api/projects/${project}`)).json()).pipeline.auto_translate
      )
      .toBe(true);
  } finally {
    release();
    if (requests) await done;
    await page.unroute(`**/projects/${project}/pipeline`);
  }
});

test('a failed pipeline change does not discard the next queued change', async ({page}) => {
  const {p} = await rhythm(page),
    project = p.project.project_id;
  let release!: () => void,
    started!: () => void,
    completed!: () => void,
    requests = 0;
  const held = new Promise<void>(resolve => {
    release = resolve;
  });
  const requested = new Promise<void>(resolve => {
    started = resolve;
  });
  const done = new Promise<void>(resolve => {
    completed = resolve;
  });
  await page.route(`**/projects/${project}/pipeline`, async route => {
    if (++requests > 1) {
      await route.continue();
      return;
    }
    started();
    await held;
    try {
      await route.fulfill({status: 503, json: {detail: 'unavailable'}});
    } finally {
      completed();
    }
  });
  try {
    await page.keyboard.press('ControlOrMeta+k');
    await page.getByRole('combobox', {name: 'Search', exact: true}).fill('pipeline');
    await page.locator('[data-entry="pipeline:auto_translate"]').click();
    await requested;
    await page.locator('[data-entry="pipeline:auto_review"]').click();
    release();
    await done;
    await expect
      .poll(async () => {
        const detail = await (await page.request.get(`/api/projects/${project}`)).json();
        return [detail.pipeline.auto_translate, detail.pipeline.auto_review];
      })
      .toEqual([true, false]);
  } finally {
    release();
    if (requests) await done;
    await page.unroute(`**/projects/${project}/pipeline`);
  }
});

test('⌘P cannot run a pipeline command while projects are still loading', async ({page}) => {
  const {p} = await rhythm(page);
  const pipeline = async () =>
    (await (await page.request.get(`/api/projects/${p.project.project_id}/status`, {headers})).json())
      .pipeline;
  const before = await pipeline();
  let release!: () => void, started!: () => void, completed!: () => void;
  const held = new Promise<void>(resolve => {
    release = resolve;
  });
  const requested = new Promise<void>(resolve => {
    started = resolve;
  });
  const done = new Promise<void>(resolve => {
    completed = resolve;
  });
  await page.route('**/api/library?*', async route => {
    started();
    await held;
    try {
      await route.continue();
    } finally {
      completed();
    }
  });
  try {
    await page.keyboard.press('ControlOrMeta+p');
    await requested;
    const dialog = page.getByRole('dialog', {name: 'Search', exact: true});
    // Go to opens on the passages near where you are (coherence review Q9) and lists no switch: Enter goes to a passage.
    await expect(dialog.getByRole('group').first()).toHaveAccessibleName('Passages');
    await expect(dialog.locator('.pipeline-row')).toHaveCount(0);
    await page.keyboard.press('Enter');
    await expect(dialog).toBeHidden();
    release();
    expect(await pipeline()).toEqual(before);
  } finally {
    release();
    await done;
    await page.unroute('**/api/library?*');
  }
});

test('⌘P still offers commands when the library lookup fails', async ({page}) => {
  await rhythm(page);
  await page.route('**/api/library?*', route =>
    route.fulfill({status: 503, json: {detail: 'library unavailable'}})
  );
  await page.keyboard.press('ControlOrMeta+p');
  const dialog = page.getByRole('dialog', {name: 'Search', exact: true});
  await expect(dialog.getByRole('option').first()).toBeVisible();
  await page.keyboard.type('translation guidelines');
  await expect(dialog.getByRole('option').first()).toHaveAttribute('data-entry', 'guidelines');
  await page.keyboard.press('Enter');
  await expect(page.getByRole('region', {name: 'Guidelines', exact: true})).toBeVisible();
});

test('project search retains edits and clearing when closed before the debounce', async ({page}) => {
  await rhythm(page);
  const search = page.getByRole('region', {name: 'Project search', exact: true});
  const query = search.getByRole('searchbox', {name: 'Search the whole project', exact: true});
  await page.keyboard.press('ControlOrMeta+Shift+f');
  await query.fill('recent words');
  await page.keyboard.press('Escape');
  await page.keyboard.press('ControlOrMeta+Shift+f');
  await expect(query).toHaveValue('recent words');
  await query.fill('');
  await page.keyboard.press('Escape');
  await page.keyboard.press('ControlOrMeta+Shift+f');
  await expect(query).toHaveValue('');
});

test('⌘P opens the same Search with places first: a passage by number or by its words, a glossary term, and another project', async ({
  page
}) => {
  const {p} = await rhythm(page);
  const term = 'Switcher term ' + crypto.randomUUID().slice(0, 8);
  const created = await page.request.put(`/api/policies/glossary-${crypto.randomUUID()}`, {
    headers: {...headers, 'X-Operation-Id': crypto.randomUUID()},
    data: {
      name: 'Switcher words',
      scope: 'project',
      scope_id: p.project.project_id,
      expected_revision: 0,
      guidelines: {},
      active: true,
      entries: [{entry_id: 'term-' + crypto.randomUUID(), headword: 'གཞལ་ཡས་ཁང་', preferred: term}]
    }
  });
  expect(created.ok()).toBeTruthy();
  const go = page.getByRole('dialog', {name: 'Search', exact: true});
  await page.keyboard.press('ControlOrMeta+p');
  await expect(go).toBeVisible();
  // Before anything is typed, the passages near where you are come first (coherence review Q9), then projects.
  await expect(go.getByRole('group').first()).toHaveAccessibleName('Passages');
  await expect(go.getByRole('group', {name: 'Projects', exact: true})).toBeVisible();
  await page.keyboard.type('12');
  await expect(go.getByRole('option').first()).toContainText('Passage 12');
  await page.keyboard.press('Enter');
  await expect(go).toBeHidden();
  await expect(row(page, 12)).toBeFocused();
  await expect(row(page, 12)).toHaveClass(/active/);
  await page.keyboard.press('ControlOrMeta+p');
  await page.keyboard.type('Celestial palaces');
  await expect(go.getByRole('group', {name: 'Passages'}).getByRole('option').first()).toContainText(
    'Passage 13'
  );
  await page.keyboard.press('Enter');
  await expect(row(page, 13)).toBeFocused();
  await expect(row(page, 13)).toHaveClass(/active/);
  await page.keyboard.press('ControlOrMeta+p');
  await page.keyboard.type(term);
  const found = go.getByRole('group', {name: 'Glossary terms'}).getByRole('option');
  await expect(found).toHaveCount(1);
  await expect(found).toContainText(term);
  await page.keyboard.press('Enter');
  await expect(page.locator('.glossary-table-workspace')).toBeVisible();
  // Esc leaves the cell, then closes the table.
  for (let step = 0; step < 3 && (await page.locator('.glossary-table-workspace').count()); step++) {
    await page.keyboard.press('Escape');
    await page.waitForTimeout(300);
  }
  await expect(page.locator('.glossary-table-workspace')).toHaveCount(0);
  await page.keyboard.press('ControlOrMeta+p');
  await page.keyboard.type('Typography and editing');
  const text = go
    .getByRole('group', {name: 'Projects'})
    .getByRole('option', {name: /Typography and editing fixture/});
  await expect(text).toBeVisible();
  const other = await page.evaluate(() => document.querySelector('#app')!.getAttribute('data-project'));
  await page.keyboard.press('Enter');
  await expect(page.locator('#app')).not.toHaveAttribute('data-project', other!);
  await expect(page).toHaveTitle(/Typography and editing fixture/);
});

test('Go to still offers the passage when more than a page of notes match the same words (#329)', async ({
  page
}) => {
  const {p} = await rhythm(page);
  for (let index = 0; index < 32; index++) {
    const note = await page.request.put(
      `/api/projects/${p.project.project_id}/annotations/${crypto.randomUUID()}`,
      {
        headers,
        data: {
          operation_id: crypto.randomUUID(),
          expected_revision: 0,
          annotation: {type: 'research', body: `Celestial palaces note ${index}`}
        }
      }
    );
    expect(note.ok()).toBeTruthy();
  }
  const go = page.getByRole('dialog', {name: 'Search', exact: true});
  await page.keyboard.press('ControlOrMeta+p');
  await page.keyboard.type('Celestial palaces');
  await expect(go.getByRole('group', {name: 'Passages'}).getByRole('option').first()).toContainText(
    'Passage 13'
  );
  await expect(go.getByRole('group', {name: 'Notes'}).getByRole('option').first()).toContainText(
    'Celestial palaces note'
  );
});

test('⌘K Search finds passages, notes, glossary terms, projects and commands in one field, and goes on to the whole project', async ({
  page
}) => {
  const {p} = await rhythm(page);
  const marker = 'Searchable ' + crypto.randomUUID().slice(0, 8);
  const created = await page.request.put(`/api/policies/glossary-${crypto.randomUUID()}`, {
    headers: {...headers, 'X-Operation-Id': crypto.randomUUID()},
    data: {
      name: 'Search words',
      scope: 'project',
      scope_id: p.project.project_id,
      expected_revision: 0,
      guidelines: {},
      active: true,
      entries: [
        {entry_id: 'term-' + crypto.randomUUID(), headword: 'གཞལ་ཡས་ཁང་', preferred: marker + ' term'}
      ]
    }
  });
  expect(created.ok()).toBeTruthy();
  const note = await page.request.put(
    `/api/projects/${p.project.project_id}/annotations/${crypto.randomUUID()}`,
    {
      headers,
      data: {
        operation_id: crypto.randomUUID(),
        expected_revision: 0,
        annotation: {type: 'research', body: marker + ' note'}
      }
    }
  );
  expect(note.ok()).toBeTruthy();
  // The bar's field is Search.
  await page.getByRole('button', {name: 'Search', exact: true}).click();
  const search = page.getByRole('dialog', {name: 'Search', exact: true}),
    group = (name: string) => search.getByRole('group', {name, exact: true}).getByRole('option');
  await expect(search.getByRole('combobox', {name: 'Search'})).toHaveAttribute(
    'placeholder',
    'Search passages, projects, terms, notes and commands'
  );
  await page.keyboard.type(marker);
  await expect(group('Notes')).toHaveCount(1);
  await expect(group('Notes')).toContainText(marker + ' note');
  await expect(group('Glossary terms')).toContainText(marker + ' term');
  await expect(group('Project search')).toHaveText(new RegExp(`Project search for “${marker}”`));
  // The text's passages by their words, and commands by what they do, come first.
  await search.getByRole('combobox').fill('Celestial palaces');
  await expect(group('Passages').first()).toContainText('Passage 13');
  await search.getByRole('combobox').fill('Typography and editing');
  await expect(group('Projects').filter({hasText: 'Typography and editing fixture'})).toHaveCount(1);
  await search.getByRole('combobox').fill('larger text');
  await expect(search.getByRole('option').first()).toHaveAttribute('data-entry', 'text.larger');
  // The whole project is one more row: it opens the Project search place with the words.
  await search.getByRole('combobox').fill('Virtue');
  await group('Project search').click();
  const place = page.getByRole('region', {name: 'Project search', exact: true});
  await expect(place.getByRole('searchbox', {name: 'Search the whole project', exact: true})).toHaveValue(
    'Virtue'
  );
  await expect(place.getByRole('listitem')).toHaveCount(2);
  await expect(place.getByRole('button', {name: 'Search entire project'})).toHaveCount(0);
  // Esc returns to the text.
  await page.keyboard.press('Escape');
  await expect(place).toHaveCount(0);
});

test('back and forward return across jumps: a passage number, a search result and the next unresolved passage', async ({
  page
}) => {
  await rhythm(page);
  await text(page, 3).click();
  await page.keyboard.press('Escape');
  await expect(row(page, 3)).toBeFocused();
  await page.keyboard.press('ControlOrMeta+p');
  await page.keyboard.type('18');
  await page.keyboard.press('Enter');
  await expect(row(page, 18)).toBeFocused();
  await page.keyboard.press('ControlOrMeta+BracketLeft');
  await expect(row(page, 3)).toHaveClass(/active/);
  await expect(row(page, 3)).toBeFocused();
  await page.keyboard.press('ControlOrMeta+BracketRight');
  await expect(row(page, 18)).toHaveClass(/active/);
  await expect(row(page, 18)).toBeFocused();
  // A result of searching the whole project.
  await page.keyboard.press('ControlOrMeta+Shift+f');
  const search = page.getByRole('region', {name: 'Project search', exact: true});
  await expect(search.getByRole('searchbox', {name: 'Search the whole project'})).toBeFocused();
  await page.keyboard.type('Virtue');
  await expect(search.getByRole('listitem').first()).toBeVisible();
  await page.keyboard.press('ArrowDown');
  await page.keyboard.press('Enter');
  await expect(search).toBeHidden();
  await expect(row(page, 21)).toHaveClass(/active/);
  // Back returns to where the jump left: the results, over passage 18. Esc closes them.
  await page.keyboard.press('ControlOrMeta+BracketLeft');
  await expect(row(page, 18)).toHaveClass(/active/);
  await expect(search).toBeVisible();
  await expect(search.getByRole('listitem').first()).toBeVisible();
  await page.keyboard.press('Escape');
  await expect(search).toBeHidden();
  // The next unresolved passage, from passage level.
  await text(page, 18).click();
  await page.keyboard.press('Escape');
  await expect(row(page, 18)).toBeFocused();
  await page.keyboard.press(']');
  await expect(row(page, 19)).toBeFocused();
  await expect(row(page, 19)).toHaveClass(/active/);
  await page.keyboard.press('ControlOrMeta+BracketLeft');
  await expect(row(page, 18)).toBeFocused();
  await page.keyboard.press('ControlOrMeta+BracketRight');
  await expect(row(page, 19)).toBeFocused();
});

test('a passage is reviewed from start to finish without the pointer: read, check findings, mark Ready, next passage', async ({
  page
}) => {
  const {eid} = await rhythm(page);
  // F6 reaches the text, which opens at passage level on the passage in view.
  for (
    let step = 0;
    step < 4 && !(await row(page, 1).evaluate(node => node === document.activeElement));
    step++
  )
    await page.keyboard.press('F6');
  await expect(row(page, 1)).toBeFocused();
  await page.keyboard.press('ControlOrMeta+p');
  await page.keyboard.type('9');
  await page.keyboard.press('Enter');
  await expect(row(page, 9)).toBeFocused();
  // F opens its findings; focus stays on the passage.
  await page.keyboard.press('f');
  await expect(tab(page, 'Review')).toHaveAttribute('aria-selected', 'true');
  await expect(page.locator('#inspector-tabpanel')).toContainText('gnosis');
  await expect(row(page, 9)).toBeFocused();
  // R marks it Ready: it keeps the wording on its point and says so, with Undo; nothing asks first.
  await page.keyboard.press('r');
  await expect.poll(async () => (await state(page, eid, 9)).ready).toBe(true);
  await expect(
    page.getByText('Passage 9 marked Ready. One point recorded as kept.', {exact: true})
  ).toBeVisible();
  await expect(page.getByRole('dialog')).toHaveCount(0);
  await expect(row(page, 10)).toBeFocused();
  // R on the next passage does the same.
  await page.keyboard.press('r');
  await expect.poll(async () => (await state(page, eid, 10)).ready).toBe(true);
  await expect(row(page, 11)).toBeFocused();
  await expect(row(page, 11)).toHaveClass(/active/);
  await page.keyboard.press('k');
  await expect(row(page, 10)).toBeFocused();
  // Enter drops into the text; Esc lifts back to the passage.
  await page.keyboard.press('Enter');
  await expect(text(page, 10)).toBeFocused();
  await page.keyboard.press('Escape');
  await expect(row(page, 10)).toBeFocused();
  // Passage keys wait for composition, like every shortcut.
  await row(page, 10).evaluate(node =>
    node.dispatchEvent(
      new KeyboardEvent('keydown', {
        key: 'r',
        code: 'KeyR',
        isComposing: true,
        bubbles: true,
        cancelable: true
      })
    )
  );
  expect((await state(page, eid, 10)).ready).toBe(true);
  expect((await state(page, eid, 11)).ready).toBe(false);
});

test('opening a pane from the keyboard moves focus into it, and one keystroke moves between regions', async ({
  page
}) => {
  await rhythm(page);
  await text(page, 4).click();
  await page.keyboard.press('ControlOrMeta+Alt+r');
  await expect(tab(page, 'Words')).toBeFocused();
  await page.keyboard.press('Escape');
  await expect(text(page, 4)).toBeFocused();
  await page.keyboard.press('Escape');
  await expect(row(page, 4)).toBeFocused();
  // Passage keys open a tab and leave focus on the passage; F6 is the one keystroke into it.
  await page.keyboard.press('h');
  await expect(tab(page, 'History')).toHaveAttribute('aria-selected', 'true');
  await expect(row(page, 4)).toBeFocused();
  await page.keyboard.press('F6');
  await expect(tab(page, 'History')).toBeFocused();
  await page.keyboard.press('Shift+F6');
  await expect(row(page, 4)).toBeFocused();
  // Where F6 is taken, ⌘⌥. (Ctrl+Alt+. elsewhere) does the same.
  await page.keyboard.press('ControlOrMeta+Alt+Period');
  await expect(tab(page, 'History')).toBeFocused();
  await page.keyboard.press('ControlOrMeta+Alt+Shift+Period');
  await expect(row(page, 4)).toBeFocused();
  // Regions in order: the bar, the outline rail, the text, the inspector.
  await page.keyboard.press('F6');
  await page.keyboard.press('F6');
  await expect(page.locator('.bar-title')).toBeFocused();
  await page.keyboard.press('F6');
  await expect(page.locator('.outline-rail :focus')).toHaveCount(1);
  await page.keyboard.press('F6');
  await expect(row(page, 4)).toBeFocused();
  // A tab opened from the palette takes focus.
  await palette(page, 'History tab');
  await expect(tab(page, 'History')).toBeFocused();
  // N starts a new thread: the Review tab opens with its new-thread field focused.
  await row(page, 4).focus();
  await page.keyboard.press('n');
  await expect(tab(page, 'Review')).toHaveAttribute('aria-selected', 'true');
  await expect(page.getByRole('textbox', {name: 'New note', exact: true})).toBeFocused();
});

test('tooltips name the control and its shortcut after half a second, and at once while one is showing', async ({
  page
}) => {
  await rhythm(page);
  const tip = page.locator('#kanava-icon-tooltip'),
    next = page.getByRole('button', {name: 'Next unresolved', exact: true});
  // Timed in the page, from the pointer arriving to the tooltip opening.
  await page.evaluate(() => {
    const times: {over?: number; open?: number} = ((window as any).__tip = {});
    document.addEventListener(
      'pointerover',
      event => {
        if ((event.target as Element).closest?.('[aria-label="Next unresolved"]'))
          times.over ??= performance.now();
      },
      true
    );
    document.querySelector('#kanava-icon-tooltip')!.addEventListener('toggle', event => {
      if ((event as ToggleEvent).newState === 'open') times.open ??= performance.now();
    });
  });
  await next.hover();
  await page.waitForTimeout(300);
  await expect(tip).toBeHidden();
  await expect(tip).toBeVisible();
  const delay = await page.evaluate(() => (window as any).__tip.open - (window as any).__tip.over);
  expect(delay).toBeGreaterThanOrEqual(495);
  expect(delay).toBeLessThan(800);
  await expect(tip).toContainText('Next unresolved');
  await expect(tip.locator('kbd')).toHaveText((await next.getAttribute('data-shortcut'))!);
  await page.getByRole('button', {name: 'Previous unresolved', exact: true}).hover();
  await expect(tip).toContainText('Previous unresolved', {timeout: 200});
  // A text button with a shortcut teaches it too: the bar's save state saves now with ⌘S.
  const save = page.locator('.bar-save');
  await save.hover();
  await expect(tip.locator('kbd')).toHaveText(/^(⌘S|Ctrl\+S)$/, {timeout: 200});
  await expect(save).toHaveAttribute('aria-keyshortcuts', /(Meta|Control)\+S/);
});

test('every form dialog opens with focus on its first field, and Close comes last (#3)', async ({page}) => {
  await rhythm(page);
  const first = async (title: string) => {
    const modal = page.getByRole('dialog', {name: title, exact: true});
    await expect(modal).toBeVisible();
    // [autofocus] where a dialog names its field (New project starts from the Tibetan), otherwise the first field.
    await expect
      .poll(
        () =>
          modal.evaluate(node => {
            const fields = [
              ...node.querySelectorAll<HTMLElement>(
                'input:not([type=hidden]):not([type=file]):not([disabled]), select:not([disabled]), textarea:not([disabled]), [contenteditable="true"]'
              )
            ].filter(field => field.checkVisibility());
            const named = [...node.querySelectorAll<HTMLElement>('[autofocus]')].find(field =>
              field.checkVisibility()
            );
            return !!fields.length && (named ?? fields[0]) === document.activeElement;
          }),
        title
      )
      .toBe(true);
    const last = await modal.evaluate(node =>
      [
        ...node.querySelectorAll<HTMLElement>(
          'button, input, select, textarea, [tabindex], [contenteditable="true"]'
        )
      ]
        .filter(item => item.checkVisibility() && item.tabIndex >= 0 && !(item as HTMLButtonElement).disabled)
        .at(-1)
        ?.getAttribute('aria-label')
    );
    expect(last, title).toBe('Close');
    return modal;
  };
  await palette(page, 'New project');
  await first('New project');
  await page.keyboard.press('Escape');
  await expect(page.getByRole('dialog', {name: 'New project', exact: true})).toHaveCount(0);
  // Publish is a mode, not a dialog: from the palette it takes the text area with focus, Esc keeps it, and Translate returns.
  const publish = page.getByRole('region', {name: 'Publish', exact: true});
  await palette(page, 'Publish');
  await expect(publish).toBeVisible();
  await expect(publish).toBeFocused();
  await page.keyboard.press('Escape');
  await expect(publish).toBeVisible();
  await palette(page, 'Translate');
  await expect(publish).toBeHidden();
  await expect(page.locator('.text-scroll.continuous-editor[data-mounted="true"]')).toBeVisible();
  // Project settings are Settings' Project group; their own dialogs still take focus and close back to it. The palette's
  // project commands are shortcuts into it.
  const manage = page.getByRole('region', {name: 'Settings', exact: true});
  for (const [command, title] of [
    ['Add edition', 'Add edition'],
    ['Add language', 'Add language']
  ] as const) {
    await palette(page, command);
    await expect(manage).toBeVisible();
    await first(title);
    await page.keyboard.press('Escape');
    await expect(page.getByRole('dialog', {name: title, exact: true})).toHaveCount(0);
    await expect(manage).toBeVisible();
    await page.keyboard.press('Escape');
    await expect(manage).toHaveCount(0);
  }
  await palette(page, 'Sources');
  await expect(manage.getByRole('region', {name: 'Sources', exact: true})).toBeVisible();
  await page.keyboard.press('Escape');
  await expect(manage).toHaveCount(0);
  await palette(page, 'Project settings');
  await expect(manage.getByLabel('Title', {exact: true}).first()).toBeVisible();
  await settingsSection(manage, 'Editions');
  await manage.getByRole('button', {name: 'Add language…', exact: true}).click();
  await first('Add language');
  await page.keyboard.press('Escape');
  await expect(manage).toBeVisible();
  await manage.getByRole('button', {name: 'Add edition…', exact: true}).click();
  await first('Add edition');
  await page.keyboard.press('Escape');
  await expect(manage).toBeVisible();
  await page.keyboard.press('Escape');
  await expect(manage).toHaveCount(0);
  // Link, from a selection with ⌘K.
  // Select the first word ("Celestial"): the translation is shorter than its column, so a click at its centre lands after the text.
  await text(page, 13).click();
  await text(page, 13).evaluate(node => {
    const range = document.createRange();
    range.setStart(node.firstChild!, 0);
    range.setEnd(node.firstChild!, 9);
    getSelection()!.removeAllRanges();
    getSelection()!.addRange(range);
  });
  await page.keyboard.press('ControlOrMeta+k');
  await first('Edit text link');
  await page.keyboard.press('Escape');
});

test('⌘F finds in the text with scopes and counts; empty filters confirm the good news and offer the way back', async ({
  page
}) => {
  await rhythm(page);
  await text(page, 2).click();
  await page.keyboard.press('ControlOrMeta+f');
  const find = page.getByRole('region', {name: 'Find in text', exact: true}),
    field = find.getByRole('searchbox', {name: 'Find in text', exact: true});
  await expect(field).toBeFocused();
  const filter = (name: string) =>
    find
      .getByRole('radiogroup', {name: 'Show', exact: true})
      .getByRole('radio', {name: new RegExp(`^${name}, \\d+$`)});
  await expect(filter('All passages')).toHaveAttribute('aria-label', 'All passages, 22');
  await expect(filter('Findings')).toHaveAttribute('aria-label', 'Findings, 1');
  await expect(filter('Awaiting translation')).toHaveAttribute('aria-label', 'Awaiting translation, 1');
  await page.keyboard.type('present');
  await expect(filter('All passages')).toHaveAttribute('aria-label', 'All passages, 8');
  await expect(page.locator('.pair-row')).toHaveCount(8);
  // Scopes are chips: the Tibetan has no "present".
  await find.getByRole('radio', {name: 'Tibetan', exact: true}).click();
  await expect(page.locator('.empty-state')).toContainText('No passage contains “present”.');
  await expect(
    page.locator('.empty-state').getByRole('button', {name: 'Project search', exact: true})
  ).toBeVisible();
  await find.getByRole('radio', {name: 'All', exact: true}).click();
  await expect(page.locator('.pair-row')).toHaveCount(8);
  // A filter with nothing in it says so, and offers the way back.
  await filter('Ready').click();
  await expect(page.locator('.empty-state')).toContainText('No passage is Ready yet.');
  await expect(page.locator('.empty-state')).toContainText('Among the 8 passages that contain “present”.');
  await page
    .locator('.empty-state')
    .getByRole('button', {name: 'Show the 8 with “present”', exact: true})
    .click();
  await expect(page.locator('.pair-row')).toHaveCount(8);
  await field.fill('');
  await field.press('Enter');
  await filter('Awaiting translation').click();
  await expect(page.locator('.pair-row')).toHaveCount(1);
  await page.keyboard.press('Escape');
  // Closing the bar shows every passage again (the text reloads, so wait for it).
  await expect(find).toHaveCount(0);
  await expect.poll(() => page.locator('.pair-row').count()).toBeGreaterThan(1);
  // The alignment filter's empty state, as the review describes it.
  await palette(page, 'Show only: Alignment needs attention');
  await expect(page.locator('.empty-state')).toContainText('No passages need alignment.');
  await expect(page.locator('.empty-state')).toContainText('All 22 are aligned.');
  await page.locator('.empty-state').getByRole('button', {name: 'Show all passages', exact: true}).click();
  await expect(row(page, 1)).toBeVisible();
  await expect(page.getByRole('region', {name: 'Find in text', exact: true})).toHaveCount(0);
  // ⌘⇧F takes the words and scope into the whole project.
  await page.keyboard.press('ControlOrMeta+f');
  await page.keyboard.type('Virtue');
  await page.keyboard.press('Enter');
  await page.keyboard.press('ControlOrMeta+Shift+f');
  const search = page.getByRole('region', {name: 'Project search', exact: true});
  await expect(search.getByRole('searchbox', {name: 'Search the whole project'})).toHaveValue('Virtue');
  await expect(
    search.getByRole('radiogroup', {name: 'Search in'}).getByRole('radio', {name: 'All', exact: true})
  ).toHaveAttribute('aria-checked', 'true');
  // Both editions of the fixture translate passage 21 as "Virtue!".
  await expect(search.getByRole('listitem')).toHaveCount(2);
  await expect(search.getByRole('listitem').first().getByRole('button')).toHaveAccessibleName(
    / · Passage 21: Virtue!$/
  );
});

test('formatting is offered over a selection, and the toolbar no longer carries it', async ({page}) => {
  await rhythm(page);
  const toolbar = page.getByRole('group', {name: 'Editor controls', exact: true});
  for (const name of ['Bold', 'Italic', 'Link'])
    await expect(toolbar.getByRole('button', {name, exact: true})).toHaveCount(0);
  const bubble = page.getByRole('toolbar', {name: 'Selection', exact: true});
  await expect(bubble).toBeHidden();
  // Double-click the first word ("Celestial").
  await text(page, 13).dblclick({position: {x: 24, y: 12}});
  await expect(bubble).toBeVisible();
  await expect(bubble.getByRole('button', {name: 'Bold', exact: true})).toHaveAttribute(
    'data-shortcut',
    /^(⌘B|Ctrl\+B)$/
  );
  await expect(bubble.getByRole('button', {name: 'Link', exact: true})).toHaveAttribute(
    'data-shortcut',
    /^(⌘K|Ctrl\+K)$/
  );
  const box = await bubble.boundingBox(),
    line = await text(page, 13).boundingBox();
  expect(box!.y + box!.height).toBeLessThanOrEqual(line!.y + 1);
  await bubble.getByRole('button', {name: 'Bold', exact: true}).click();
  await expect(text(page, 13).locator('strong, b')).toHaveCount(1);
  await expect(text(page, 13)).toBeFocused();
  await expect(bubble.getByRole('button', {name: 'Bold', exact: true})).toHaveAttribute(
    'aria-pressed',
    'true'
  );
  // Collapsing the selection or leaving the text puts it away.
  await page.keyboard.press('ArrowRight');
  await expect(bubble).toBeHidden();
});

test('text size keys change the Tibetan and translation together and say so', async ({page}) => {
  await rhythm(page);
  const size = (name: string) =>
    page.evaluate(
      key => parseFloat(getComputedStyle(document.querySelector('.text-scroll')!).getPropertyValue(key)),
      name
    );
  // Appearance is shared by every test's library view, so the sizes go back to their defaults whatever happens.
  try {
    await palette(page, 'Default text size');
    const [bo, target] = [await size('--bo-size'), await size('--target-size')];
    await text(page, 2).click();
    await page.keyboard.press('ControlOrMeta+Alt+Equal');
    await expect.poll(() => size('--bo-size')).toBe(bo + 2);
    expect(await size('--target-size')).toBe(target + 1);
    await expect(page.locator('.hud')).toHaveAttribute('data-shown', 'true');
    await expect(page.locator('.hud')).toContainText(`Tibetan ${bo + 2} px`);
    await page.keyboard.press('ControlOrMeta+Alt+Minus');
    await page.keyboard.press('ControlOrMeta+Alt+Minus');
    await expect.poll(() => size('--bo-size')).toBe(bo - 2);
    await page.keyboard.press('ControlOrMeta+Alt+Digit0');
    await expect.poll(() => size('--bo-size')).toBe(bo);
    expect(await size('--target-size')).toBe(target);
    // Typing continues where it was.
    await expect(text(page, 2)).toBeFocused();
    // Line spacing and the translation measure are commands too.
    await palette(page, 'Default line spacing');
    const leading = await size('--target-leading');
    await palette(page, 'Looser line spacing');
    await expect.poll(() => size('--target-leading')).toBeCloseTo(leading + 0.05, 5);
    await palette(page, 'Default line spacing');
    await expect.poll(() => size('--target-leading')).toBeCloseTo(leading, 5);
  } finally {
    await page.keyboard.press('Escape');
    await page.keyboard.press('ControlOrMeta+Alt+Digit0');
    await palette(page, 'Default line spacing').catch(() => {});
  }
});
