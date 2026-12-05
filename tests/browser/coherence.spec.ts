import {test, expect, type Page} from '@playwright/test';
import {chooseProject, menuCommand, newProject, openSettings, settingsSection, showRail} from './navigation_helpers';

// The coherence review of 5 December 2026 (docs/history/COHERENCE-20261205.md): each stage's "Done when", as checks.
const headers = {'X-Kanava-Client': 'coherence'};

/** A realistic text: a title, a stanza, a paragraph, a list, a colophon; passage 9 carries a translator's question. */
async function rhythm(page: Page) {
  const p = await (await page.request.post('/__test/rhythm/project', {headers})).json();
  await page.goto('/'); await chooseProject(page, new RegExp(p.project.title));
  return p;
}

/** Opens a place from the menu and waits for its region. */
async function place(page: Page, name: string) {
  await menuCommand(page, name);
  const region = page.getByRole('region', {name, exact: true});
  await expect(region).toBeVisible(); await page.waitForTimeout(300);
  return region;
}
const places = ['Library', 'Glossary', 'Guidelines', 'References', 'Notes', 'Processing', 'Project search', 'Edit source', 'Settings'];

/** The page kit's measures for the place on screen: its title against its content, its headings, its primary actions. */
function frame() {
  const view = document.querySelector<HTMLElement>('.fullscreen-view:not([hidden])') ?? document.querySelector<HTMLElement>('.library-home')!;
  const visible = (n: Element) => {const r = n.getBoundingClientRect(); return r.width > 0 && r.height > 0 && !n.closest('[hidden], [inert], .pair-disclosure[aria-hidden=true]');};
  const title = view.querySelector<HTMLElement>('.place-header .pane-title')!, body = view.querySelector<HTMLElement>('.fullscreen-body, .place-body')!;
  const style = getComputedStyle(body), boxLeft = body.getBoundingClientRect().left + parseFloat(style.paddingLeft);
  const first = [...body.children].find(visible) as HTMLElement | undefined;
  const anchor = view.dataset.view === 'source' ? view.querySelector<HTMLElement>('.source-edit-bar')! : null;
  const content = anchor ? anchor.getBoundingClientRect().left + parseFloat(getComputedStyle(anchor).paddingLeft) : view.dataset.width === 'full' ? boxLeft : first?.getBoundingClientRect().left ?? boxLeft;
  const headings = [...view.querySelectorAll('h1,h2,h3,h4,h5,h6,summary,legend,[role=heading],.eyebrow,.pane-section-label,.settings-group-title')]
    .filter(visible).filter(n => !n.closest('.golden-text, .pair-row, .source-text'))
    .map(n => {const s = getComputedStyle(n); return `${s.fontFamily}|${s.fontSize}|${s.fontWeight}|${s.textTransform}`;});
  const primaries = [...view.querySelectorAll<HTMLElement>('button.primary')].filter(visible).map(b => {
    const bar = b.closest('.action-bar, .dialog-actions'), header = b.closest('.place-header');
    const last = bar ? [...bar.querySelectorAll(':scope > button, :scope > a')].filter(visible).at(-1) === b : false;
    return {text: b.textContent?.trim(), ruled: !!header || last, disclosed: !!b.closest('details, .pair-disclosure')};
  });
  return {title: Math.round(title.getBoundingClientRect().left), content: Math.round(content), headings, primaries};
}

test.describe('Stage 1 · one page kit', () => {
  for (const width of [1440, 1920]) test(`A1: every place header lines up with its content at ${width} px`, async ({page}) => {
    test.setTimeout(90000);
    await page.setViewportSize({width, height: 900}); await rhythm(page);
    for (const name of places) {
      await place(page, name);
      const measured = await page.evaluate(frame);
      expect.soft(measured.title, `${name}: title ${measured.title} against content ${measured.content}`).toBe(measured.content);
      if (name === 'Library') {
        await page.getByRole('button', {name: 'Table', exact: true}).click(); await page.waitForTimeout(400);
        const table = await page.evaluate(frame); expect.soft(table.title, `Library table`).toBe(table.content);
        await page.getByRole('button', {name: 'List', exact: true}).click();
      }
      await page.keyboard.press('Escape'); await page.waitForTimeout(200);
    }
  });

  test('A2: headings across every place resolve to four roles', async ({page}) => {
    test.setTimeout(120000);
    await rhythm(page); const styles = new Set<string>();
    for (const name of places.filter(name => name !== 'Settings')) {
      await place(page, name); for (const style of (await page.evaluate(frame)).headings) styles.add(style);
      await page.keyboard.press('Escape'); await page.waitForTimeout(200);
    }
    const settings = await openSettings(page, 'General');
    for (const section of ['General', 'Processing', 'Sources', 'Editions', 'Models', 'AI review', 'Dictionaries', 'Backups', 'Appearance', 'Workspace', 'Keyboard shortcuts']) {
      await settingsSection(settings, section); await page.waitForTimeout(200);
      for (const style of (await page.evaluate(frame)).headings) styles.add(style);
    }
    expect([...styles].sort(), [...styles].join('\n')).toHaveLength(4);
    // The title is the display face; the other three are the interface's.
    expect([...styles].filter(style => style.includes('Lora'))).toHaveLength(1);
  });

  test('A3: every primary action stands where the rule puts it', async ({page}) => {
    test.setTimeout(120000);
    await rhythm(page); const misplaced: string[] = [];
    const check = async (where: string) => {for (const p of (await page.evaluate(frame)).primaries) if (!p.ruled) misplaced.push(`${where}: ${p.text}`);
      const open = (await page.evaluate(frame)).primaries.filter(p => !p.disclosed); if (open.length > 1) misplaced.push(`${where}: ${open.length} primaries`);};
    for (const name of places.filter(name => name !== 'Settings')) {await place(page, name); await check(name); await page.keyboard.press('Escape'); await page.waitForTimeout(200);}
    const settings = await openSettings(page, 'General');
    for (const section of ['General', 'Processing', 'Sources', 'Editions', 'Models', 'AI review', 'Dictionaries', 'Backups', 'Appearance', 'Workspace']) {await settingsSection(settings, section); await page.waitForTimeout(200); await check(`Settings › ${section}`);}
    await page.keyboard.press('Escape');
    for (const way of ['Tibetan text', 'Golden Edition', 'Completed work'] as const) {
      const modal = await newProject(page, way);
      const last = await modal.evaluate(node => {const bar = [...node.querySelectorAll('.dialog-actions')].find(b => b.getBoundingClientRect().width > 0); const buttons = bar ? [...bar.querySelectorAll('button')].filter(b => b.getBoundingClientRect().width > 0) : []; return buttons.at(-1)?.classList.contains('primary') ?? false;});
      if (!last) misplaced.push(`New project · ${way}`);
      await page.keyboard.press('Escape'); await expect(modal).toBeHidden();
    }
    expect(misplaced).toEqual([]);
  });

  test('A4: Glossary and Guidelines share one frame', async ({page}) => {
    await rhythm(page);
    const shape = async (name: string) => {
      const region = await place(page, name);
      const advanced = region.getByRole('button', {name: 'Advanced', exact: true}); await advanced.click(); await expect(advanced).toHaveAttribute('aria-expanded', 'true');
      await page.waitForTimeout(400);
      const result = await region.evaluate(node => ({
        first: node.querySelector('.pane-section-label')?.textContent,
        groups: [...node.querySelectorAll('.glossary-advanced .pane-section-label, .glossary-advanced .glossary-settings > summary, .glossary-advanced .shared-collections > summary, .collection-advanced .pane-section-label, .collection-advanced .shared-collections > summary')]
          .map(n => n.textContent?.trim())}));
      await page.keyboard.press('Escape'); return result;
    };
    const glossary = await shape('Glossary'), guidelines = await shape('Guidelines');
    expect(glossary.first).toBe('Collection'); expect(guidelines.first).toBe('Collection');
    expect(guidelines.groups).toEqual(glossary.groups);
    expect(glossary.groups).toEqual(['Collection management', 'History and recovery', 'Collection settings', 'Shared collections for this project']);
  });

  test('A5: an empty list says what will appear and offers the action that starts it', async ({page}) => {
    await rhythm(page);
    for (const [name, action] of [['References', 'Add the first reference'], ['Notes', 'Write a note'], ['Glossary', 'Create a collection']]) {
      const region = await place(page, name);
      await expect(region.locator('.empty-state').getByRole('button', {name: action, exact: true})).toBeVisible();
      await page.keyboard.press('Escape');
    }
    // A passage with no external review shows no section for it.
    await page.locator('article[aria-label="Passage 9"]').getByRole('button', {name: /finding to review/}).click();
    await expect(page.locator('.conv-overview')).toBeVisible();
    await expect(page.locator('#passage-inspector .external-reviews')).toBeHidden();
  });

  test('A6: places that save on their own terms say where their work stands in the header', async ({page}) => {
    await rhythm(page);
    const guidelines = await place(page, 'Guidelines');
    await expect(guidelines.locator('.place-header .policy-save-status')).toBeVisible();
    await page.keyboard.press('Escape');
    const settings = await openSettings(page, 'Models'), header = settings.locator('.place-header .place-save');
    await expect(header).toBeHidden();
    const slot = settings.getByLabel('Tertiary', {exact: true}), before = await slot.inputValue();
    const other = await slot.evaluate((node, value) => [...(node as HTMLSelectElement).options].map(o => o.value).find(v => v !== value), before);
    await slot.selectOption(other!);
    await expect(header).toHaveText('Unsaved changes');
    await settings.getByRole('button', {name: 'Discard changes', exact: true}).click();
    await expect(header).toBeHidden();
    await page.keyboard.press('Escape');
    const p = await (await page.request.post('/__test/source/project', {headers})).json();
    await chooseProject(page, new RegExp(p.project.title)); await menuCommand(page, 'Edit source');
    await expect(page.getByRole('region', {name: 'Edit source', exact: true}).locator('.place-header .source-edit-status')).toBeVisible();
  });

  test('A7: the serif sets the work and the place title; the app speaks in its interface face', async ({page}) => {
    await rhythm(page);
    await page.locator('article[aria-label="Passage 9"]').getByRole('button', {name: /finding to review/}).click();
    const family = (selector: string) => page.locator(selector).first().evaluate(node => getComputedStyle(node).fontFamily);
    expect(await family('.conv-overview')).not.toContain('Lora');
    expect(await family('.inspector-sentence')).not.toContain('Lora');
    expect(await family('article[aria-label="Passage 9"] [role=textbox]')).toContain('Lora');
    await page.keyboard.press('Escape'); await page.keyboard.press('Escape');
    const region = await place(page, 'Notes');
    expect(await region.locator('.place-header .pane-title').evaluate(node => getComputedStyle(node).fontFamily)).toContain('Lora');
  });
});

test.describe('Stage 2 · one language', () => {
  test('V1–V2: what people read uses one name for each thing', async ({page}) => {
    test.setTimeout(150000);
    // PRODUCT.md's naming table, executable: alignment (link for one pair), passage, note, glossary and guidelines.
    const retired = /\b(mappings?|relationships?|segments?|segmentation|threads?|polic(?:y|ies)|annotations?)\b|unresolved checks/i;
    const found: string[] = [];
    const scan = async (where: string) => {
      const text = await page.evaluate(() => document.body.innerText);
      for (const line of text.split('\n')) if (retired.test(line)) found.push(`${where}: ${line.trim().slice(0, 90)}`);
    };
    await rhythm(page); await scan('Translate');
    await page.locator('article[aria-label="Passage 9"]').getByRole('button', {name: /finding/}).click();
    for (const tab of ['Review', 'Words', 'History']) {await page.getByRole('tab', {name: new RegExp(`^${tab}`)}).first().click(); await page.waitForTimeout(500); await scan(`Inspector · ${tab}`);}
    const second = page.locator('article[aria-label="Passage 2"]'); await second.hover();
    await second.getByRole('button', {name: 'Alignment', exact: true}).click(); await page.waitForTimeout(600); await scan('Inspector · Alignment');
    await page.keyboard.press('Escape'); await page.keyboard.press('Escape');
    for (const name of places.filter(name => name !== 'Settings')) {await place(page, name); await scan(name); await page.keyboard.press('Escape'); await page.waitForTimeout(200);}
    const settings = await openSettings(page, 'General');
    for (const section of ['General', 'Processing', 'Sources', 'Editions', 'Models', 'AI review', 'Dictionaries', 'Backups', 'Appearance', 'Workspace', 'Keyboard shortcuts']) {
      await settingsSection(settings, section); await page.waitForTimeout(200); await scan(`Settings › ${section}`);
    }
    await page.keyboard.press('Escape');
    await page.keyboard.press('ControlOrMeta+k'); await page.waitForTimeout(400); await scan('Search'); await page.keyboard.press('Escape');
    expect(found).toEqual([]);
  });

  test('V3: a passage has one name, and History names who made each revision', async ({page}) => {
    await rhythm(page);
    await page.locator('article[aria-label="Passage 9"]').getByRole('button', {name: /finding/}).click();
    await expect(page.locator('.inspector-header .pane-title')).toHaveText('Passage 9');
    await page.getByRole('tab', {name: /^History/}).first().click();
    await expect(page.locator('.history-entry small').first()).toContainText('Translator · AI');
  });

  test('V4: a count says what it counts', async ({page}) => {
    await rhythm(page);
    const rail = await showRail(page);
    await expect(rail.locator('.rail-findings')).toContainText('1 passage with findings');
    await expect(page.locator('article[aria-label="Passage 9"]').getByRole('button', {name: /finding/})).toHaveAccessibleName('1 finding to review');
  });
});

test.describe('Stage 0 · defects', () => {
  test('B1: another Settings section opens at its top', async ({page}) => {
    await page.setViewportSize({width: 1280, height: 600});
    await rhythm(page);
    const settings = await openSettings(page, 'Dictionaries'), body = settings.locator('.fullscreen-body');
    await body.evaluate(node => {node.scrollTop = node.scrollHeight;});
    await expect.poll(() => body.evaluate(node => node.scrollTop)).toBeGreaterThan(0);
    await settingsSection(settings, 'Appearance');
    await expect.poll(() => body.evaluate(node => node.scrollTop)).toBe(0);
  });

  test('B2: the Review summary wraps plainly in the narrow inspector', async ({page}) => {
    await rhythm(page);
    await page.locator('article[aria-label="Passage 9"]').getByRole('button', {name: /finding to review/}).click();
    const overview = page.locator('.conv-overview');
    await expect(overview).toBeVisible();
    expect(await overview.evaluate(node => getComputedStyle(node).getPropertyValue('text-wrap-style'))).not.toBe('pretty');
    expect(await page.locator('.inspector-sentence').first().evaluate(node => getComputedStyle(node).getPropertyValue('text-wrap-style'))).not.toBe('pretty');
  });

  test('B3: a selection left in another passage clears when a passage is chosen', async ({page}) => {
    await rhythm(page);
    const word = page.locator('article[aria-label="Passage 2"] .source-text');
    await word.dblclick({position: {x: 12, y: 12}});
    await expect.poll(() => page.evaluate(() => getSelection()?.toString() ?? '')).not.toBe('');
    await page.locator('article[aria-label="Passage 9"]').getByRole('button', {name: /finding to review/}).click();
    await expect.poll(() => page.evaluate(() => getSelection()?.toString() ?? '')).toBe('');
  });

  test('B4: a menu opened with the pointer shows no focus ring; one opened from the keyboard does', async ({page}) => {
    await rhythm(page);
    const toggle = page.getByRole('button', {name: 'Application menu', exact: true}), menu = page.getByRole('menu', {name: 'Application menu', exact: true});
    // Focus last moved by the keyboard (as after typing in a field); then the menu is clicked.
    await page.getByRole('button', {name: 'Search', exact: true}).focus(); await page.keyboard.press('Tab');
    await toggle.click();
    const first = menu.getByRole('menuitem').first();
    await expect(first).toBeFocused();
    expect(await first.evaluate(node => node.matches(':focus-visible'))).toBe(false);
    await page.keyboard.press('Escape'); await expect(menu).toBeHidden(); await expect(toggle).toBeFocused();
    await page.keyboard.press('Enter');
    await expect(first).toBeFocused();
    expect(await first.evaluate(node => node.matches(':focus-visible'))).toBe(true);
  });

  test('B5: Edit source offers Retry only after a save has failed', async ({page}) => {
    const p = await (await page.request.post('/__test/source/project', {headers})).json();
    await page.goto('/'); await chooseProject(page, new RegExp(p.project.title));
    await menuCommand(page, 'Edit source');
    const place = page.getByRole('region', {name: 'Edit source', exact: true});
    await expect(place.getByRole('textbox', {name: 'Source draft passage 1', exact: true})).toBeVisible();
    const retry = place.getByRole('button', {name: 'Retry source save', exact: true});
    await expect(retry).toBeHidden();
    await page.route('**/api/source-drafts/*', route => route.request().method() === 'PUT' ? route.fulfill({status: 503, body: '{}'}) : route.continue());
    const text = place.getByRole('textbox', {name: 'Source draft passage 1', exact: true});
    await text.click(); await page.keyboard.press('End'); await page.keyboard.type('ཀ');
    await expect(retry).toBeVisible({timeout: 5000});
    await page.unroute('**/api/source-drafts/*');
    await retry.click();
    await expect(retry).toBeHidden({timeout: 5000});
  });

  test('W9: saving from the bar says Saved once, in the bar', async ({page}) => {
    await rhythm(page);
    await page.locator('.bar-save').click();
    await expect(page.locator('.bar-save')).toHaveAttribute('data-state', 'saved');
    // Read once, without retrying: a toast removes itself after five seconds, which a retried check would wait out.
    await page.waitForTimeout(600);
    expect(await page.locator('#notifications').textContent()).not.toContain('Saved to the library.');
  });

  test('A8: the file picker draws its button as the interface does', async ({page}) => {
    await page.goto('/');
    const modal = await newProject(page, 'Completed work');
    const file = modal.getByLabel('Completed package JSON', {exact: true});
    const picker = await file.evaluate(node => {const s = getComputedStyle(node, '::file-selector-button'); return {background: s.backgroundColor, radius: s.borderTopLeftRadius};});
    const inspect = await modal.getByRole('button', {name: 'Inspect file', exact: true}).evaluate(node => {const s = getComputedStyle(node); return {background: s.backgroundColor, radius: s.borderTopLeftRadius};});
    expect(picker).toEqual(inspect);
  });
});
