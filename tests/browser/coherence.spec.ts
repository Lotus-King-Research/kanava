import {test, expect, type Page} from '@playwright/test';
import {
  chooseProject,
  menuCommand,
  newProject,
  openSettings,
  settingsSection,
  showRail
} from './navigation_helpers';

// The coherence review of 5 December 2026 (docs/history/COHERENCE-20261205.md): each stage's "Done when", as checks.
const headers = {'X-Kanava-Client': 'coherence'};

/** A realistic text: a title, a stanza, a paragraph, a list, a colophon; passage 9 carries a translator's question. */
async function rhythm(page: Page) {
  const p = await (await page.request.post('/__test/rhythm/project', {headers})).json();
  await page.goto('/');
  await chooseProject(page, new RegExp(p.project.title));
  return p;
}

/** Opens a place from the menu and waits for its region. */
async function place(page: Page, name: string) {
  await menuCommand(page, name);
  const region = page.getByRole('region', {name, exact: true});
  await expect(region).toBeVisible();
  await page.waitForTimeout(300);
  return region;
}
const places = [
  'Library',
  'Glossary',
  'Guidelines',
  'References',
  'Notes',
  'Processing',
  'Project search',
  'Edit source',
  'Settings'
];

/** The page kit's measures for the place on screen: its title against its content, its headings, its primary actions. */
function frame() {
  const view =
    document.querySelector<HTMLElement>('.fullscreen-view:not([hidden])') ??
    document.querySelector<HTMLElement>('.library-home')!;
  const visible = (n: Element) => {
    const r = n.getBoundingClientRect();
    return r.width > 0 && r.height > 0 && !n.closest('[hidden], [inert], .pair-disclosure[aria-hidden=true]');
  };
  const title = view.querySelector<HTMLElement>('.place-header .pane-title')!,
    body = view.querySelector<HTMLElement>('.fullscreen-body, .place-body')!;
  const style = getComputedStyle(body),
    boxLeft = body.getBoundingClientRect().left + parseFloat(style.paddingLeft);
  const first = [...body.children].find(visible) as HTMLElement | undefined;
  const anchor = view.dataset.view === 'source' ? view.querySelector<HTMLElement>('.source-edit-bar')! : null;
  const content = anchor
    ? anchor.getBoundingClientRect().left + parseFloat(getComputedStyle(anchor).paddingLeft)
    : view.dataset.width === 'full'
      ? boxLeft
      : (first?.getBoundingClientRect().left ?? boxLeft);
  const headings = [
    ...view.querySelectorAll(
      'h1,h2,h3,h4,h5,h6,summary,legend,[role=heading],.eyebrow,.pane-section-label,.settings-group-title'
    )
  ]
    .filter(visible)
    .filter(n => !n.closest('.golden-text, .pair-row, .source-text'))
    .map(n => {
      const s = getComputedStyle(n);
      return `${s.fontFamily}|${s.fontSize}|${s.fontWeight}|${s.textTransform}`;
    });
  const primaries = [...view.querySelectorAll<HTMLElement>('button.primary')].filter(visible).map(b => {
    const bar = b.closest('.action-bar, .dialog-actions'),
      header = b.closest('.place-header');
    const last = bar
      ? [...bar.querySelectorAll(':scope > button, :scope > a')].filter(visible).at(-1) === b
      : false;
    return {
      text: b.textContent?.trim(),
      ruled: !!header || last,
      disclosed: !!b.closest('details, .pair-disclosure')
    };
  });
  return {
    title: Math.round(title.getBoundingClientRect().left),
    content: Math.round(content),
    headings,
    primaries
  };
}

test.describe('Stage 1 · one page kit', () => {
  for (const width of [1440, 1920])
    test(`A1: every place header lines up with its content at ${width} px`, async ({page}) => {
      test.setTimeout(90000);
      await page.setViewportSize({width, height: 900});
      await rhythm(page);
      for (const name of places) {
        await place(page, name);
        const measured = await page.evaluate(frame);
        expect
          .soft(measured.title, `${name}: title ${measured.title} against content ${measured.content}`)
          .toBe(measured.content);
        await page.keyboard.press('Escape');
        await page.waitForTimeout(200);
      }
    });

  test('A2: headings across every place resolve to four roles', async ({page}) => {
    test.setTimeout(120000);
    await rhythm(page);
    const styles = new Set<string>();
    for (const name of places.filter(name => name !== 'Settings')) {
      await place(page, name);
      for (const style of (await page.evaluate(frame)).headings) styles.add(style);
      await page.keyboard.press('Escape');
      await page.waitForTimeout(200);
    }
    const settings = await openSettings(page, 'General');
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
      await page.waitForTimeout(200);
      for (const style of (await page.evaluate(frame)).headings) styles.add(style);
    }
    expect([...styles].sort(), [...styles].join('\n')).toHaveLength(4);
    // The title is the display face; the other three are the interface's.
    expect([...styles].filter(style => style.includes('Lora'))).toHaveLength(1);
  });

  test('A3: every primary action stands where the rule puts it', async ({page}) => {
    test.setTimeout(120000);
    await rhythm(page);
    const misplaced: string[] = [];
    const check = async (where: string) => {
      for (const p of (await page.evaluate(frame)).primaries)
        if (!p.ruled) misplaced.push(`${where}: ${p.text}`);
      const open = (await page.evaluate(frame)).primaries.filter(p => !p.disclosed);
      if (open.length > 1) misplaced.push(`${where}: ${open.length} primaries`);
    };
    for (const name of places.filter(name => name !== 'Settings')) {
      await place(page, name);
      await check(name);
      await page.keyboard.press('Escape');
      await page.waitForTimeout(200);
    }
    const settings = await openSettings(page, 'General');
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
      'Workspace'
    ]) {
      await settingsSection(settings, section);
      await page.waitForTimeout(200);
      await check(`Settings › ${section}`);
    }
    await page.keyboard.press('Escape');
    for (const way of ['Tibetan text', 'Golden Edition', 'Completed work'] as const) {
      const modal = await newProject(page, way);
      const last = await modal.evaluate(node => {
        const bar = [...node.querySelectorAll('.dialog-actions')].find(
          b => b.getBoundingClientRect().width > 0
        );
        const buttons = bar
          ? [...bar.querySelectorAll('button')].filter(b => b.getBoundingClientRect().width > 0)
          : [];
        return buttons.at(-1)?.classList.contains('primary') ?? false;
      });
      if (!last) misplaced.push(`New project · ${way}`);
      await page.keyboard.press('Escape');
      await expect(modal).toBeHidden();
    }
    expect(misplaced).toEqual([]);
  });

  test('A4: Glossary and Guidelines share one frame', async ({page}) => {
    await rhythm(page);
    const shape = async (name: string) => {
      const region = await place(page, name);
      // A collection not applied yet opens Guidelines' Advanced by itself, once it is drawn.
      if (name === 'Guidelines')
        await expect(region.getByRole('textbox', {name: 'Style and voice', exact: true})).toBeVisible();
      const advanced = region.getByRole('button', {name: 'Advanced', exact: true});
      if ((await advanced.getAttribute('aria-expanded')) !== 'true') await advanced.click();
      await expect(advanced).toHaveAttribute('aria-expanded', 'true');
      await page.waitForTimeout(400);
      const result = await region.evaluate(node => ({
        first: node.querySelector('.pane-section-label')?.textContent,
        groups: [
          ...node.querySelectorAll(
            '.glossary-advanced .pane-section-label, .glossary-advanced .glossary-settings > summary, .glossary-advanced .shared-collections > summary, .collection-advanced .pane-section-label, .collection-advanced .shared-collections > summary'
          )
        ].map(n => n.textContent?.trim())
      }));
      await page.keyboard.press('Escape');
      return result;
    };
    const glossary = await shape('Glossary'),
      guidelines = await shape('Guidelines');
    expect(glossary.first).toBe('Collection');
    expect(guidelines.first).toBe('Collection');
    expect(guidelines.groups).toEqual(glossary.groups);
    expect(glossary.groups).toEqual([
      'Collection management',
      'History and recovery',
      'Collection settings',
      'Shared collections for this project'
    ]);
  });

  test('A5: an empty list says what will appear and offers the action that starts it', async ({page}) => {
    await rhythm(page);
    for (const [name, action] of [
      ['References', 'Add the first reference'],
      ['Notes', 'Write a note'],
      ['Glossary', 'New collection']
    ]) {
      const region = await place(page, name);
      await expect(
        region.locator('.empty-state').getByRole('button', {name: action, exact: true})
      ).toBeVisible();
      await page.keyboard.press('Escape');
    }
    // A passage with no external review shows no section for it.
    await page
      .locator('article[aria-label="Passage 9"]')
      .getByRole('button', {name: /finding to review/})
      .click();
    await expect(page.locator('.conv-standing')).toBeVisible();
    await expect(page.locator('#passage-inspector .external-reviews')).toBeHidden();
  });

  test('A6: places that save on their own terms say where their work stands in the header', async ({
    page
  }) => {
    await rhythm(page);
    const guidelines = await place(page, 'Guidelines');
    await expect(guidelines.locator('.place-header .policy-save-status')).toBeVisible();
    await page.keyboard.press('Escape');
    const settings = await openSettings(page, 'Models'),
      header = settings.locator('.place-header .place-save');
    await expect(header).toBeHidden();
    const slot = settings.getByLabel('Tertiary', {exact: true}),
      before = await slot.inputValue();
    const other = await slot.evaluate(
      (node, value) => [...(node as HTMLSelectElement).options].map(o => o.value).find(v => v !== value),
      before
    );
    await slot.selectOption(other!);
    await expect(header).toHaveText('Unsaved changes');
    await settings.getByRole('button', {name: 'Discard changes', exact: true}).click();
    await expect(header).toBeHidden();
    await page.keyboard.press('Escape');
    const p = await (await page.request.post('/__test/source/project', {headers})).json();
    await chooseProject(page, new RegExp(p.project.title));
    await menuCommand(page, 'Edit source');
    await expect(
      page
        .getByRole('region', {name: 'Edit source', exact: true})
        .locator('.place-header .source-edit-status')
    ).toBeVisible();
  });

  test('A7: the serif sets the work and the place title; the app speaks in its interface face', async ({
    page
  }) => {
    await rhythm(page);
    await page
      .locator('article[aria-label="Passage 9"]')
      .getByRole('button', {name: /finding to review/})
      .click();
    const family = (selector: string) =>
      page
        .locator(selector)
        .first()
        .evaluate(node => getComputedStyle(node).fontFamily);
    expect(await family('.conv-standing')).not.toContain('Lora');
    expect(await family('.inspector-sentence')).not.toContain('Lora');
    expect(await family('article[aria-label="Passage 9"] [role=textbox]')).toContain('Lora');
    await page.keyboard.press('Escape');
    await page.keyboard.press('Escape');
    const region = await place(page, 'Notes');
    expect(
      await region.locator('.place-header .pane-title').evaluate(node => getComputedStyle(node).fontFamily)
    ).toContain('Lora');
  });
});

test.describe('Stage 2 · one language', () => {
  test('V1–V2: what people read uses one name for each thing', async ({page}) => {
    test.setTimeout(150000);
    // PRODUCT.md's naming table, executable: alignment (link for one pair), passage, note, glossary and guidelines.
    const retired =
      /\b(mappings?|relationships?|segments?|segmentation|threads?|polic(?:y|ies)|annotations?)\b|unresolved checks/i;
    const found: string[] = [];
    const scan = async (where: string) => {
      const text = await page.evaluate(() => document.body.innerText);
      for (const line of text.split('\n'))
        if (retired.test(line)) found.push(`${where}: ${line.trim().slice(0, 90)}`);
    };
    await rhythm(page);
    await scan('Translate');
    await page
      .locator('article[aria-label="Passage 9"]')
      .getByRole('button', {name: /finding/})
      .click();
    for (const tab of ['Review', 'Words', 'History']) {
      await page
        .getByRole('tab', {name: new RegExp(`^${tab}`)})
        .first()
        .click();
      await page.waitForTimeout(500);
      await scan(`Inspector · ${tab}`);
    }
    const second = page.locator('article[aria-label="Passage 2"]');
    await second.hover();
    await second.getByRole('button', {name: 'Alignment', exact: true}).click();
    await page.waitForTimeout(600);
    await scan('Inspector · Alignment');
    await page.keyboard.press('Escape');
    await page.keyboard.press('Escape');
    for (const name of places.filter(name => name !== 'Settings')) {
      await place(page, name);
      await scan(name);
      await page.keyboard.press('Escape');
      await page.waitForTimeout(200);
    }
    const settings = await openSettings(page, 'General');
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
      await page.waitForTimeout(200);
      await scan(`Settings › ${section}`);
    }
    await page.keyboard.press('Escape');
    await page.keyboard.press('ControlOrMeta+k');
    await page.waitForTimeout(400);
    await scan('Search');
    await page.keyboard.press('Escape');
    expect(found).toEqual([]);
  });

  test('V3: a passage has one name, and History names who made each revision', async ({page}) => {
    await rhythm(page);
    await page
      .locator('article[aria-label="Passage 9"]')
      .getByRole('button', {name: /finding/})
      .click();
    await expect(page.locator('.inspector-header .pane-title')).toHaveText('Passage 9');
    await page
      .getByRole('tab', {name: /^History/})
      .first()
      .click();
    await expect(page.locator('.version-entry .version-author').first()).toContainText('Translator · AI');
  });

  test('V4: a count says what it counts', async ({page}) => {
    await rhythm(page);
    const rail = await showRail(page);
    await expect(rail.locator('.rail-findings')).toContainText('1 passage with findings');
    await expect(
      page.locator('article[aria-label="Passage 9"]').getByRole('button', {name: /finding/})
    ).toHaveAccessibleName('1 finding to review');
  });
});

test.describe('Stage 3 · the working loop', () => {
  for (const [width, height] of [
    [1280, 800],
    [1024, 768]
  ])
    test(`W1: at ${width}×${height} the open inspector covers no translation`, async ({page}) => {
      await page.setViewportSize({width, height});
      await rhythm(page);
      const covered = () =>
        page.evaluate(() => {
          const shell = document.querySelector('.inspector-shell[data-open=true]');
          if (!shell) return null;
          const pane = shell.getBoundingClientRect();
          return [...document.querySelectorAll('.text-scroll [data-side="target"]')]
            .map(node => node.getBoundingClientRect())
            .filter(
              box => box.width && box.bottom > pane.top && box.top < pane.bottom && box.right > pane.left + 1
            ).length;
        });
      await page
        .locator('article[aria-label="Passage 9"]')
        .getByRole('button', {name: /finding to review/})
        .click();
      await expect(page.locator('.inspector-shell[data-open=true]')).toBeVisible();
      await page.waitForTimeout(700);
      expect(await covered()).toBe(0);
      // The passage worked on stays in view, and closing gives the text its room back.
      await expect(page.locator('article[aria-label="Passage 9"] [role=textbox]')).toBeInViewport();
      // The text block, not one column of it: at 1024 px the open text stacks a passage's two sides and the closed text
      // sets them side by side.
      const canvas = page.locator('.reading-canvas'),
        narrow = await canvas.evaluate(node => node.getBoundingClientRect().width);
      await page.getByRole('button', {name: 'Close inspector', exact: true}).click();
      await page.waitForTimeout(700);
      expect(await canvas.evaluate(node => node.getBoundingClientRect().width)).toBeGreaterThan(narrow);
    });

  test('W2: Find marks every occurrence in both scripts and steps through them', async ({page}) => {
    await rhythm(page);
    await page.locator('article[aria-label="Passage 4"] [role=textbox]').click();
    await page.keyboard.press('ControlOrMeta+f');
    const field = page.getByRole('searchbox', {name: 'Find in text', exact: true});
    await field.fill('mind');
    const count = page.locator('.find-count');
    await expect(count).toHaveText('2 matches');
    expect(await page.evaluate(() => CSS.highlights.get('kanava-find')?.size ?? 0)).toBe(2);
    await field.press('Enter');
    await expect(count).toHaveText('1 of 2');
    await field.press('Enter');
    await expect(count).toHaveText('2 of 2');
    await field.press('Enter');
    await expect(count).toHaveText('1 of 2');
    await field.press('Shift+Enter');
    await expect(count).toHaveText('2 of 2');
    expect(await page.evaluate(() => CSS.highlights.get('kanava-find-current')?.size ?? 0)).toBe(1);
    // The Tibetan is found and marked the same way.
    await field.fill('སེམས');
    await expect(count).toHaveText(/^\d+ match(es)?$/);
    expect(await page.evaluate(() => CSS.highlights.get('kanava-find')?.size ?? 0)).toBeGreaterThan(0);
  });

  test('W3: Search with no words never changes a switch; a named switch offers Undo; Go to opens on passages', async ({
    page
  }) => {
    const p = await rhythm(page),
      pipeline = async () =>
        (await (await page.request.get(`/api/projects/${p.project.project_id}`)).json()).pipeline;
    const before = await pipeline();
    await page.locator('article[aria-label="Passage 2"] [role=textbox]').click();
    await page.keyboard.press('Escape');
    await page.keyboard.press('ControlOrMeta+k');
    const field = page.getByRole('combobox', {name: 'Search', exact: true});
    await expect(field).toBeFocused();
    await expect(page.locator('.quick-open .pipeline-row')).toHaveCount(0);
    await field.press('Enter');
    await page.waitForTimeout(800);
    expect(await pipeline()).toEqual(before);
    await page.keyboard.press('Escape');
    await page.keyboard.press('ControlOrMeta+k');
    await field.fill('Auto-review');
    await expect(page.locator('.quick-open .pipeline-row')).toHaveCount(1);
    await field.press('Enter');
    await expect.poll(async () => (await pipeline()).auto_review).toBe(!before.auto_review);
    await page.keyboard.press('Escape');
    await page
      .locator('#notifications .notice-undo')
      .getByRole('button', {name: 'Undo', exact: true})
      .click();
    await expect.poll(async () => (await pipeline()).auto_review).toBe(before.auto_review);
    await page.keyboard.press('ControlOrMeta+p');
    await expect(page.getByRole('combobox', {name: 'Search', exact: true})).toHaveAttribute(
      'placeholder',
      /Go to a passage/
    );
    await expect(page.locator('.quick-open-option').first()).toContainText('Passage');
  });

  test('W8: Read’s options are in the bar, and the menu fits a laptop window', async ({page}) => {
    await page.setViewportSize({width: 1280, height: 800});
    await rhythm(page);
    await page
      .getByRole('navigation', {name: 'Mode'})
      .getByRole('button', {name: 'Read', exact: true})
      .click();
    const reading = page.getByRole('button', {name: 'Reading layout', exact: true});
    await expect(reading).toBeVisible();
    await reading.click();
    await page.getByRole('menuitemradio', {name: 'Translation', exact: true}).click();
    await expect(reading).toHaveText('Translation');
    await page.getByRole('button', {name: 'Application menu', exact: true}).click();
    const menu = page.getByRole('menu', {name: 'Application menu', exact: true});
    await expect(menu).toBeVisible();
    await expect(menu.getByRole('menuitemradio', {name: 'Translation + Tibetan', exact: true})).toHaveCount(
      0
    );
    expect(
      await menu.evaluate(
        node =>
          node.scrollHeight <= node.clientHeight + 1 && node.getBoundingClientRect().bottom <= innerHeight
      )
    ).toBe(true);
  });
});

test.describe('Stage 4 · completeness', () => {
  test('W4: the Library opens with what waits for you, and one click opens that passage’s Review', async ({
    page
  }) => {
    const p = await (await page.request.post('/__test/rhythm/project', {headers})).json();
    // The band and agents read one list; this text's count is its passages whose foot says Waiting for you.
    const waiting = await (await page.request.get('/api/library/waiting', {headers})).json();
    const ours = waiting.texts.filter(
      (text: {project_id: string}) => text.project_id === p.project.project_id
    );
    expect(
      ours
        .map((text: {edition_name: string; count: number; segment_id: number}) => [
          text.edition_name,
          text.count,
          text.segment_id
        ])
        .sort()
    ).toEqual([
      ['Readable translation', 1, 9],
      ['Word translation', 1, 9]
    ]);
    await page.goto('/');
    // The Library's strip says how much waits; its list names each text and edition.
    const band = page.getByRole('region', {name: 'Waiting for you', exact: true});
    await band.getByRole('button', {name: /^Waiting for you: \d+ translations? in \d+ projects?/}).click();
    const text = band.getByRole('button', {
      name: `${p.project.title}, Readable: 1 passage waits for you`,
      exact: true
    });
    await expect(text).toBeVisible();
    await text.click();
    await expect(page.locator('#app')).toHaveAttribute('data-project', p.project.project_id);
    await expect(page.locator('.pair-row.active[data-segment="9"]')).toBeVisible();
    await expect(page.locator('.inspector-header .pane-title')).toHaveText('Passage 9');
    await expect(page.locator('#inspector-standing')).toHaveText('Waiting for you');
  });

  test('W5: a Processing line says which editions, how it ended and how long it took', async ({page}) => {
    await rhythm(page);
    // The fixture's run is queued; told as finished twelve minutes after it started, its line says how long it took.
    await page.route('**/api/jobs/*/summary', async route => {
      const response = await route.fetch(),
        detail = await response.json();
      detail.job = {
        ...detail.job,
        state: 'completed',
        created_at: new Date(Date.parse(detail.job.updated_at) - 12 * 60000).toISOString()
      };
      await route.fulfill({response, json: detail});
    });
    const region = await place(page, 'Processing'),
      line = region.locator('.run-line').first();
    await expect(line.locator('.run-edition')).toHaveText('Word translation · Readable translation');
    await expect(line.locator('.run-duration')).toHaveText('12 min');
    // One passage is untranslated, so the place's main action has work to do.
    await expect(
      region.getByRole('button', {name: 'Translate untranslated passages', exact: true})
    ).toBeVisible();
  });

  test('W6: Words offers to install the chosen dictionaries that are missing, with their size', async ({
    page
  }) => {
    const overview = await (await page.request.get('/api/dictionaries', {headers})).json();
    const missing = overview.sources.find((source: {state: string}) => source.state !== 'installed');
    test.skip(!missing, 'Every catalogue source is installed on this server.');
    const size = (value: number) =>
      value >= 1048576 ? `${(value / 1048576).toFixed(1)} MiB` : `${Math.round(value / 1024)} KiB`;
    await page.route('**/api/dictionaries/lookup?*', route =>
      route.fulfill({
        json: {
          query: 'chos',
          normalized_query: 'ཆོས་',
          mode: 'exact',
          catalog_id: overview.catalog.catalog_id,
          state: 'resources_missing',
          entries: [],
          source_counts: {},
          matched: 0,
          next_offset: null,
          unavailable: [
            {
              source_label: missing.label,
              state: 'missing',
              message: 'This dictionary has not been installed.'
            }
          ]
        }
      })
    );
    await rhythm(page);
    await page.getByRole('textbox', {name: 'Translation passage 2', exact: true}).click();
    await page.keyboard.press('ControlOrMeta+Alt+r');
    const query = page.getByLabel('Dictionary query', {exact: true});
    await query.fill('chos');
    await query.press('Enter');
    await expect(page.locator('.dictionary-status')).toHaveText(
      'The selected dictionaries are not installed.'
    );
    await expect(
      page.locator('.words-dictionary').getByRole('button', {
        name: `Install selected dictionaries (${size(missing.download_bytes)})`,
        exact: true
      })
    ).toBeVisible();
  });

  test('W7: translation memory shows other passages first, labels another edition’s same passage, and cuts long matches', async ({
    page
  }) => {
    const p = await rhythm(page);
    const eid = await page.getByLabel('Translation edition', {exact: true}).inputValue();
    type Edition = {
      translation_edition_id: string;
      name: string;
      text_version_id: string;
      source_edition_id: string;
    };
    const current = p.editions.find((e: Edition) => e.translation_edition_id === eid) as Edition,
      other = p.editions.find((e: Edition) => e.translation_edition_id !== eid) as Edition;
    const colophon = 'ཀ་ཁ་ག་ང་'.repeat(30) + 'ཡེ་ཤེས་' + 'ཅ་ཆ་ཇ་ཉ་'.repeat(30);
    const entry = (edition: Edition, segment: number, source: string, target: string) => ({
      record_id: crypto.randomUUID(),
      record_ref: 'fixture',
      project_id: p.project.project_id,
      project_title: p.project.title,
      source_edition_id: current.source_edition_id,
      text_version_id: current.text_version_id,
      segment_id: segment,
      translation_edition_id: edition.translation_edition_id,
      edition_name: edition.name,
      target_language: 'en',
      source_text: source,
      target_text: target,
      kind: 'pair_revision',
      origin: 'ai',
      revision: 1,
      draft_sequence: null,
      current: true,
      ready: false,
      was_ready: false,
      match: 'literal',
      score: 0.95
    });
    await page.route('**/api/memory?*', route =>
      route.fulfill({
        json: {
          matched: 4,
          next_offset: null,
          entries: [
            entry(other, 9, 'ཡེ་ཤེས་ཡོད་དོ། །', 'Primordial wisdom is present.'),
            entry(current, 9, 'ཡེ་ཤེས་ཡོད་དོ། །', 'This passage.'),
            entry(current, 20, colophon, 'A long colophon.'),
            entry(current, 20, colophon, 'An earlier version of the colophon.')
          ]
        }
      })
    );
    await page.getByRole('textbox', {name: 'Translation passage 9', exact: true}).click();
    await page.locator('article[aria-label="Passage 9"] .source-text').evaluate(node => {
      const text = document.createTreeWalker(node, NodeFilter.SHOW_TEXT).nextNode()!,
        range = document.createRange();
      range.setStart(text, 0);
      range.setEnd(text, 7);
      const selection = getSelection()!;
      selection.removeAllRanges();
      selection.addRange(range);
      document.dispatchEvent(new Event('selectionchange'));
    });
    await page.keyboard.press('ControlOrMeta+Alt+r');
    const cards = page.locator('.words-memory-entry');
    await expect(cards).toHaveCount(2);
    await expect(cards.nth(0).locator('.words-memory-origin')).toHaveText(
      `${p.project.title} · ${current.name} · Passage 20`
    );
    const shown = await cards.nth(0).locator('.words-memory-source').textContent();
    expect(
      shown!.startsWith('…') &&
        shown!.endsWith('…') &&
        shown!.includes('ཡེ་ཤེས་') &&
        shown!.length < colophon.length / 2
    ).toBe(true);
    await expect(cards.nth(1).locator('.words-memory-origin')).toHaveText(
      `Other edition · ${other.name} · Passage 9`
    );
  });

  test('W10: a Golden Edition started from a text closes back to it, and its base is chosen from the witnesses', async ({
    page
  }) => {
    const p = await rhythm(page);
    await page
      .locator('article[aria-label="Passage 9"]')
      .getByRole('button', {name: /finding to review/})
      .click();
    const modal = await newProject(page, 'Golden Edition');
    await modal.getByRole('button', {name: 'Continue to Golden Edition', exact: true}).click();
    const golden = page.getByRole('region', {name: 'Golden Edition', exact: true});
    await expect(golden).toBeVisible();
    await expect(golden.getByRole('button', {name: `Back to ${p.project.title}`, exact: true})).toBeVisible();
    const base = golden.getByLabel('Base witness', {exact: true});
    await expect(base.locator('option')).toHaveText(['The first witness']);
    await golden.getByRole('button', {name: 'Add witness', exact: true}).click();
    await golden.getByLabel('Edition', {exact: true}).fill('Derge');
    await expect(base.locator('option')).toHaveText(['The first witness', 'Derge']);
    await golden.getByRole('button', {name: 'Close Golden Edition', exact: true}).click();
    await expect(page.locator('#app')).toHaveAttribute('data-project', p.project.project_id);
    await expect(page.locator('.pair-row.active[data-segment="9"]')).toBeVisible();
  });

  test('W10: a Golden Edition started in the Library names no text open under it', async ({page}) => {
    const p = await rhythm(page);
    await place(page, 'Library');
    const modal = await newProject(page, 'Golden Edition');
    await modal.getByRole('button', {name: 'Continue to Golden Edition', exact: true}).click();
    const golden = page.getByRole('region', {name: 'Golden Edition', exact: true});
    await expect(golden).toBeVisible();
    await expect(golden.locator('.place-parent')).toHaveCount(0);
    await expect(golden.getByRole('button', {name: `Back to ${p.project.title}`, exact: true})).toHaveCount(
      0
    );
  });
});

test.describe('Stage 0 · defects', () => {
  test('B1: another Settings section opens at its top', async ({page}) => {
    await page.setViewportSize({width: 1280, height: 600});
    await rhythm(page);
    const settings = await openSettings(page, 'Dictionaries'),
      body = settings.locator('.fullscreen-body');
    await body.evaluate(node => {
      node.scrollTop = node.scrollHeight;
    });
    await expect.poll(() => body.evaluate(node => node.scrollTop)).toBeGreaterThan(0);
    await settingsSection(settings, 'Appearance');
    await expect.poll(() => body.evaluate(node => node.scrollTop)).toBe(0);
  });

  test('B2: the Review summary wraps plainly in the narrow inspector', async ({page}) => {
    await rhythm(page);
    await page
      .locator('article[aria-label="Passage 9"]')
      .getByRole('button', {name: /finding to review/})
      .click();
    const overview = page.locator('.conv-standing');
    await expect(overview).toBeVisible();
    expect(
      await overview.evaluate(node => getComputedStyle(node).getPropertyValue('text-wrap-style'))
    ).not.toBe('pretty');
    expect(
      await page
        .locator('.inspector-sentence')
        .first()
        .evaluate(node => getComputedStyle(node).getPropertyValue('text-wrap-style'))
    ).not.toBe('pretty');
  });

  test('B3: a selection left in another passage clears when a passage is chosen', async ({page}) => {
    await rhythm(page);
    const word = page.locator('article[aria-label="Passage 2"] .source-text');
    await word.dblclick({position: {x: 12, y: 12}});
    await expect.poll(() => page.evaluate(() => getSelection()?.toString() ?? '')).not.toBe('');
    await page
      .locator('article[aria-label="Passage 9"]')
      .getByRole('button', {name: /finding to review/})
      .click();
    await expect.poll(() => page.evaluate(() => getSelection()?.toString() ?? '')).toBe('');
  });

  test('B4: a menu opened with the pointer shows no focus ring; one opened from the keyboard does', async ({
    page
  }) => {
    await rhythm(page);
    const toggle = page.getByRole('button', {name: 'Application menu', exact: true}),
      menu = page.getByRole('menu', {name: 'Application menu', exact: true});
    // Focus last moved by the keyboard (as after typing in a field); then the menu is clicked.
    await page.getByRole('button', {name: 'Search', exact: true}).focus();
    await page.keyboard.press('Tab');
    await toggle.click();
    const first = menu.getByRole('menuitem').first();
    await expect(first).toBeFocused();
    expect(await first.evaluate(node => node.matches(':focus-visible'))).toBe(false);
    await page.keyboard.press('Escape');
    await expect(menu).toBeHidden();
    await expect(toggle).toBeFocused();
    await page.keyboard.press('Enter');
    await expect(first).toBeFocused();
    expect(await first.evaluate(node => node.matches(':focus-visible'))).toBe(true);
  });

  test('B5: Edit source offers Retry only after a save has failed', async ({page}) => {
    const p = await (await page.request.post('/__test/source/project', {headers})).json();
    await page.goto('/');
    await chooseProject(page, new RegExp(p.project.title));
    await menuCommand(page, 'Edit source');
    const place = page.getByRole('region', {name: 'Edit source', exact: true});
    await expect(place.getByRole('textbox', {name: 'Source draft passage 1', exact: true})).toBeVisible();
    const retry = place.getByRole('button', {name: 'Retry source save', exact: true});
    await expect(retry).toBeHidden();
    await page.route('**/api/source-drafts/*', route =>
      route.request().method() === 'PUT' ? route.fulfill({status: 503, body: '{}'}) : route.continue()
    );
    const text = place.getByRole('textbox', {name: 'Source draft passage 1', exact: true});
    await text.click();
    await page.keyboard.press('End');
    await page.keyboard.type('ཀ');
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
    const file = modal.getByLabel('Completed-work file', {exact: true});
    const picker = await file.evaluate(node => {
      const s = getComputedStyle(node, '::file-selector-button');
      return {background: s.backgroundColor, radius: s.borderTopLeftRadius};
    });
    const inspect = await modal.getByRole('button', {name: 'Inspect file', exact: true}).evaluate(node => {
      const s = getComputedStyle(node);
      return {background: s.backgroundColor, radius: s.borderTopLeftRadius};
    });
    expect(picker).toEqual(inspect);
  });
});
