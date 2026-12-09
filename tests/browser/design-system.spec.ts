import {test, expect, type Page} from '@playwright/test';
import {readFileSync, readdirSync} from 'node:fs';
import stylelint from 'stylelint';
import {chooseProject, menuCommand, openSettings} from './navigation_helpers';

// Stage 1 of the interface roadmap: one design system. These checks keep the system from
// drifting back: text sizes on one scale, spacing on the 4 px grid, chrome rules that meet,
// and appearance parameters that reach every control.
const headers = {'X-Kanava-Client': 'design-system-tests'};
async function open(page: Page) {
  const p = await (await page.request.post('/__test/search/uncertain', {headers})).json();
  await page.goto('/');
  await chooseProject(page, new RegExp(p.project.title));
  await expect(page.getByRole('textbox', {name: 'Translation passage 1', exact: true})).toBeVisible();
  return p;
}
const settle = (page: Page) =>
  page.waitForFunction(() => document.getAnimations().every(a => a.playState !== 'running'));
/** A tab of the passage inspector, the one side surface. */
async function tab(page: Page, name: string, show: () => Promise<void>) {
  await show();
  await expect(page.locator(`.inspector[data-tab="${name}"]`)).toBeVisible();
  await expect(page.locator('.inspector-shell:has(> #passage-inspector)')).toHaveAttribute(
    'data-open',
    'true'
  );
  await settle(page);
}
/** Places take the whole text area. */
async function view(page: Page, name: string, show: () => Promise<void>) {
  await show();
  await expect(page.locator(`.fullscreen-view[data-view="${name}"]`)).toBeVisible();
  await settle(page);
}
async function dialogOf(page: Page, show: () => Promise<void>) {
  await show();
  await expect(page.locator('dialog[open]')).toBeVisible();
  await settle(page);
}
async function dismiss(page: Page) {
  await page.keyboard.press('Escape');
  await expect(page.locator('dialog[open]')).toHaveCount(0);
  await settle(page);
}

/** Every rendered font size is one of the six interface steps or a registry text size, in whole pixels. Tibetan inside
 * the interface (stage 6) stands at about 1.3× the step it sits beside, in whole pixels. */
function typeAudit() {
  const probe = (value: string) => {
    const node = document.createElement('span');
    node.style.fontSize = value;
    document.body.append(node);
    const size = parseFloat(getComputedStyle(node).fontSize);
    node.remove();
    return size;
  };
  const ui = ['--text-xs', '--text-sm', '--text-md', '--text-lg', '--display-sm', '--display-lg'].map(name =>
    probe(`var(${name})`)
  );
  const content = ['--bo-size', '--target-size', '--phonetic-size', '--research-size', '--note-size'].map(
    name => probe(`var(${name})`)
  );
  const tibetan = [...ui, ...content].map(size => Math.round(size * 1.3));
  // A rubric is small letters: the passage sizes times the registry's rubric ratio, as Appearance previews it.
  content.push(
    ...['--bo-size', '--target-size'].map(name => probe(`round(var(${name}) * var(--rubric-scale), 1px)`))
  );
  const found = new Set<number>(),
    problems: string[] = [];
  for (const node of document.querySelectorAll<HTMLElement>('body *')) {
    if (node.closest('svg') || node.closest('[hidden]')) continue;
    const control = node.matches('input,select,textarea,button');
    if (
      !control &&
      ![...node.childNodes].some(child => child.nodeType === Node.TEXT_NODE && child.textContent!.trim())
    )
      continue;
    const box = node.getBoundingClientRect(),
      style = getComputedStyle(node);
    if (!box.width || !box.height || style.visibility !== 'visible') continue;
    const size = parseFloat(style.fontSize),
      passage = !!node.closest('.source-text,.target-text,.phonetics');
    if (!Number.isInteger(size)) problems.push(`${size}px fractional: ${node.className || node.tagName}`);
    else if (
      !passage &&
      !ui.includes(size) &&
      !content.includes(size) &&
      !(node.closest('[lang=bo]:not(.tibetan)') && tibetan.includes(size))
    )
      problems.push(
        `${size}px off the scale: ${node.className || node.tagName} “${(node.textContent ?? '').trim().slice(0, 30)}”`
      );
    if (!passage && ui.includes(size)) found.add(size);
  }
  return {problems: [...new Set(problems)], ui: [...found].sort((a, b) => a - b), scale: ui};
}

/** Every interface padding, margin and gap is a multiple of the 4 px base. Passage text keeps the Layout registry's rhythm.
 * A place header's end padding adds the width of a classic scrollbar, so the header lines up with the scrolling content
 * under it (places.css); the rest of that padding is on the grid. */
function spacingAudit() {
  const problems = new Set<string>();
  const scrollbar =
    parseFloat(getComputedStyle(document.documentElement).getPropertyValue('--scrollbar')) || 0;
  const props = [
    'padding-top',
    'padding-right',
    'padding-bottom',
    'padding-left',
    'margin-top',
    'margin-right',
    'margin-bottom',
    'margin-left',
    'row-gap',
    'column-gap'
  ];
  for (const node of document.querySelectorAll<HTMLElement>('body *')) {
    if (
      node.closest(
        'svg,.visually-hidden,.appearance-preview,.source-text,.target-text,.phonetics,[hidden]'
      ) ||
      node.matches('.segment-row,.reading-unit')
    )
      continue;
    const box = node.getBoundingClientRect();
    if (!box.width && !box.height) continue;
    const map = node.computedStyleMap();
    for (const prop of props) {
      const value = map.get(prop);
      if (!(value instanceof CSSUnitValue) || value.unit !== 'px' || value.value === 0) continue;
      const grid =
        prop === 'padding-right' && node.matches('.place-header') ? value.value - scrollbar : value.value;
      if (Math.abs(grid) % 4) problems.add(`${prop} ${value.value}px: ${node.className || node.tagName}`);
    }
  }
  return [...problems];
}

async function audit(page: Page, screen: string, seen: Map<string, number[]>) {
  const type = await page.evaluate(typeAudit),
    spacing = await page.evaluate(spacingAudit);
  expect.soft(type.problems, `${screen}: text sizes`).toEqual([]);
  expect.soft(spacing, `${screen}: spacing`).toEqual([]);
  expect(type.scale).toEqual([11, 12, 13, 15, 20, 28]);
  seen.set(screen, type.ui);
}

test('views, panes and popovers use one type scale and the 4 px grid', async ({page}) => {
  test.setTimeout(120000);
  const seen = new Map<string, number[]>();
  await page.goto('/');
  await expect(page.getByRole('searchbox', {name: 'Search projects', exact: true})).toBeVisible();
  await audit(page, 'library', seen);
  await open(page);
  await audit(page, 'editor', seen);
  const row = page.locator('.pair-row[data-segment="1"]');
  await tab(page, 'words', async () => {
    await row.hover();
    await row.locator('.alignment-action').click();
  });
  await audit(page, 'words', seen);
  for (const name of ['Review', 'History']) {
    await tab(page, name.toLowerCase(), () => page.getByRole('tab', {name: new RegExp('^' + name)}).click());
    if (name === 'History') await expect(page.locator('.version-entry').first()).toBeVisible();
    await audit(page, name, seen);
  }
  await page
    .locator('#passage-inspector')
    .getByRole('button', {name: 'Close inspector', exact: true})
    .click();
  await settle(page);
  await tab(page, 'words', () => page.keyboard.press('ControlOrMeta+Alt+r'));
  await expect(page.getByRole('button', {name: 'Lookup word', exact: true})).toBeVisible();
  await audit(page, 'research', seen);
  for (const name of ['Glossary', 'Guidelines']) {
    await view(page, name.toLowerCase(), () => menuCommand(page, name));
    await audit(page, name, seen);
    await page.keyboard.press('Escape');
    await settle(page);
  }
  for (const [name, place] of [
    ['Notes', 'notes'],
    ['Processing', 'processing'],
    ['References', 'references'],
    ['Edit source', 'source'],
    ['Project settings', 'settings']
  ] as const) {
    await view(page, place, () => menuCommand(page, name));
    await audit(page, name, seen);
    await page.keyboard.press('Escape');
    await settle(page);
  }
  await view(page, 'search', async () => {
    await page.keyboard.press('ControlOrMeta+Shift+f');
    await page.getByRole('searchbox', {name: 'Search the whole project', exact: true}).fill('Tibetan');
    await expect(page.locator('.project-search-result').first()).toBeVisible();
  });
  await audit(page, 'Search the whole project', seen);
  await page.keyboard.press('Escape');
  await settle(page);
  await view(page, 'library', () => page.locator('.bar-title').click());
  await audit(page, 'library', seen);
  await page.locator('.ledger-row .ledger-chevron').first().click();
  await expect(page.locator('.projects-details').first()).toBeVisible();
  await settle(page);
  await audit(page, 'library details', seen);
  await page.keyboard.press('Escape');
  await settle(page);
  for (const name of [
    'Appearance',
    'Workspace',
    'AI review',
    'Dictionaries',
    'Backups',
    'Keyboard shortcuts'
  ]) {
    await view(page, 'settings', () => openSettings(page, name).then(() => {}));
    await audit(page, name, seen);
  }
  await page.keyboard.press('Escape');
  await settle(page);
  await page.getByRole('button', {name: 'Application menu', exact: true}).click();
  await expect(page.getByRole('menu', {name: 'Application menu', exact: true})).toBeVisible();
  await settle(page);
  await audit(page, 'menu', seen);
  await page.keyboard.press('Escape');
  await expect(page.getByRole('complementary', {name: 'Contents', exact: true})).toBeVisible();
  await settle(page);
  await audit(page, 'rail', seen);
  await page.getByRole('button', {name: 'Read', exact: true}).click();
  await expect(page.locator('.reading-unit').first()).toBeVisible();
  await settle(page);
  await audit(page, 'reader', seen);
  // Publish, the third mode, with its typography open beside the preview.
  const publish = page.getByRole('region', {name: 'Publish', exact: true});
  await page.getByRole('button', {name: 'Publish', exact: true}).click();
  await expect(publish.getByText(/^Unsaved · passages/)).toBeVisible({timeout: 25000});
  await settle(page);
  await audit(page, 'publish', seen);
  await publish.getByText('Typography', {exact: true}).click();
  await expect(publish.locator('[data-parameter]').first()).toBeVisible();
  await settle(page);
  await audit(page, 'publish typography', seen);
  await page.getByRole('button', {name: 'Read', exact: true}).click();
  await expect(publish).toBeHidden();
  expect(new Set([...seen.values()].flat()).size).toBeLessThanOrEqual(6);
});

test('dialogs use one type scale and the 4 px grid', async ({page}) => {
  test.setTimeout(120000);
  const seen = new Map<string, number[]>();
  await open(page);
  await dialogOf(page, () => menuCommand(page, 'New project…'));
  await audit(page, 'New project', seen);
  for (const way of ['Golden Edition', 'Completed work']) {
    await page
      .getByRole('dialog', {name: 'New project', exact: true})
      .getByRole('button', {name: way, exact: true})
      .click();
    await audit(page, 'New project · ' + way, seen);
  }
  await dismiss(page);
  // Everything else is in Search, which is itself a dialog; ⌘P opens the same one.
  const command = async (name: string) => {
    await page.keyboard.press('ControlOrMeta+k');
    await page.keyboard.type(name);
    await expect(
      page.getByRole('dialog', {name: 'Search', exact: true}).getByRole('option').first()
    ).toContainText(name);
    await page.keyboard.press('Enter');
  };
  // Adding an edition or a language opens its dialog over Settings' Editions.
  for (const name of ['Add edition', 'Add language']) {
    await dialogOf(page, () => command(name));
    await audit(page, name, seen);
    await dismiss(page);
    await page.keyboard.press('Escape');
    await expect(page.getByRole('region', {name: 'Settings', exact: true})).toHaveCount(0);
  }
  await dialogOf(page, () => page.keyboard.press('ControlOrMeta+k'));
  await audit(page, 'search', seen);
  await dismiss(page);
  await dialogOf(page, async () => {
    await page.keyboard.press('ControlOrMeta+p');
    await page.keyboard.type('1');
    await expect(
      page.getByRole('dialog', {name: 'Search', exact: true}).getByRole('option').first()
    ).toBeVisible();
  });
  await audit(page, 'search from ⌘P', seen);
  await dismiss(page);
  expect(new Set([...seen.values()].flat()).size).toBeLessThanOrEqual(6);
});

test('the inspector header is one chrome height under the bar, so their rules line up', async ({page}) => {
  // Beside the text (the suite's 1920 px window) the inspector runs the full height under the bar.
  await open(page);
  await tab(page, 'history', async () => {
    await page.locator('.pair-row[data-segment="1"]').hover();
    await page.locator('.pair-row[data-segment="1"] .version-action').click();
  });
  await expect(page.locator('.version-entry').first()).toBeVisible();
  await expect(page.locator('.workbench-body')).toHaveAttribute('data-pane', 'beside');
  const rules = await page.evaluate(() => {
    const found: {y: number; name: string}[] = [];
    // The two chrome rows: the bar, then the toolbar and the inspector header.
    for (const node of document.querySelectorAll<HTMLElement>('body *')) {
      const box = node.getBoundingClientRect(),
        style = getComputedStyle(node);
      if (box.top > 110 || box.width < 100) continue;
      const drawn = (side: string) =>
        parseFloat(style.getPropertyValue(`border-${side}-width`)) > 0 &&
        style.getPropertyValue(`border-${side}-style`) !== 'none' &&
        !/\/ 0\)|rgba\(0, 0, 0, 0\)/.test(style.getPropertyValue(`border-${side}-color`));
      if (drawn('left') || drawn('right')) continue;
      if (drawn('bottom') && box.bottom <= 110)
        found.push({y: Math.round(box.bottom * 2) / 2, name: node.className});
      if (drawn('top') && box.top >= 0 && box.top <= 110)
        found.push({y: Math.round(box.top * 2) / 2, name: node.className});
    }
    const bar = parseFloat(getComputedStyle(document.querySelector('.app-bar')!).height),
      chrome = parseFloat(
        getComputedStyle(document.querySelector('#passage-inspector .pane-header')!).height
      );
    return {found, bar, chrome};
  });
  const ys = [...new Set(rules.found.map(rule => rule.y))].sort((a, b) => a - b);
  expect(ys, JSON.stringify(rules.found)).toEqual([rules.bar, rules.bar + rules.chrome]);
  for (const name of ['app-bar', 'pane-header inspector-header'])
    expect(
      rules.found.some(rule => rule.name === name),
      name
    ).toBe(true);
  // The bar is one chrome height and a 4 px step, so its title has air under the window's top edge.
  expect(rules.chrome).toBe(48);
  expect(rules.bar).toBe(52);
});

test('density and interface text size reach every control at their extremes', async ({page}) => {
  await open(page);
  await tab(page, 'review', async () => {
    await page.locator('.pair-row[data-segment="1"]').hover();
    await page.locator('.pair-row[data-segment="1"] .annotation-action').click();
  });
  const measure = () =>
    page.evaluate(() =>
      [...document.querySelectorAll<HTMLElement>('button,input,select,textarea,summary')]
        .filter(node => {
          const box = node.getBoundingClientRect();
          return (
            box.width > 0 &&
            box.height > 0 &&
            !node.closest('[hidden],.tibetan,[lang=bo],.outline-rail,[data-command="inspector.pin"]')
          );
        })
        .map(node => {
          const style = getComputedStyle(node),
            box = node.getBoundingClientRect();
          return {
            name: node.getAttribute('aria-label') || node.textContent?.trim().slice(0, 24) || node.className,
            font: style.fontSize,
            box: [
              style.padding,
              style.margin,
              style.gap,
              Math.round(box.left),
              Math.round(box.top),
              Math.round(box.width),
              Math.round(box.height)
            ].join('|')
          };
        })
    );
  const set = async (name: string, value: string) => {
    await page.evaluate(([n, v]) => document.documentElement.style.setProperty(n, v), [name, value]);
    await page.evaluate(() => new Promise(requestAnimationFrame));
    await settle(page);
  };
  // The outline rail and the inspector's pin are left out: at the extremes the text's measure changes, the rail rightly becomes a strip,
  // and the pin appears where the inspector no longer fits beside the whole measure.
  const initial = await measure();
  expect(initial.length).toBeGreaterThan(40);
  for (const [name, extreme, key] of [
    ['--density', '1.5', 'box'],
    ['--density', '0.8', 'box'],
    ['--ui-size', '18px', 'font'],
    ['--ui-size', '12px', 'font']
  ] as const) {
    const original = await page.evaluate(n => document.documentElement.style.getPropertyValue(n), name);
    await set(name, extreme);
    const changed = await measure();
    await set(name, original || '');
    expect(changed.length).toBe(initial.length);
    const unchanged = initial
      .filter((control, index) => control[key] === changed[index][key])
      .map(control => control.name);
    expect(unchanged, `${name} ${extreme}`).toEqual([]);
  }
});

test('focus rings sit on a field’s own border and one step outside buttons', async ({page}) => {
  await open(page);
  await page.keyboard.press('ControlOrMeta+f');
  const search = page.getByRole('searchbox', {name: 'Find in text', exact: true});
  await expect(search).toBeFocused();
  await expect(search).toHaveCSS('outline-offset', '-1px');
  await expect(search).toHaveCSS('outline-style', 'solid');
  // Back from the find bar to the outline rail's last button, and forward to a chip.
  await page.keyboard.press('Shift+Tab');
  const focused = page.locator(':focus');
  await expect(focused).toHaveAttribute('aria-label', 'Next unresolved');
  await expect(focused).toHaveCSS('outline-offset', '2px');
  await page.keyboard.press('Tab');
  await page.keyboard.press('Tab');
  await expect(focused).toHaveAttribute('role', 'radio');
  await expect(focused).toHaveCSS('outline-offset', '2px');
});

test('the pane kit gives the inspector and full-screen views one header, sections and disclosure', async ({
  page
}) => {
  await open(page);
  await tab(page, 'history', async () => {
    await page.locator('.pair-row[data-segment="1"]').hover();
    await page.locator('.pair-row[data-segment="1"] .version-action').click();
  });
  const inspector = page.locator('#passage-inspector');
  await expect(inspector.locator('.pane-header .pane-title')).toHaveText('Passage 1');
  await expect(inspector.locator('.pane-header .pane-context')).not.toBeEmpty();
  await expect(inspector.locator('.pane-footer')).toContainText('Mark Ready');
  await expect(inspector.locator('.pane-body')).toBeVisible();
  const versions = page.locator('.version-inspector');
  await expect(versions.locator('.pane-section-label').first()).toHaveText('Timeline');
  await expect(versions.locator('.pane-section.version-entry').first()).toBeVisible();
  const time = versions.locator('.version-entry time').first();
  await expect(time).toHaveText(/^\d{1,2}:\d{2}( [AP]M)?$/);
  await expect(time).toHaveAttribute('title', /\d{4}/);
  await expect(time).toHaveAttribute('datetime', /T.*Z$/);
  await expect(inspector.locator('.pane-header')).toHaveCSS('height', '48px');
  await view(page, 'glossary', () => menuCommand(page, 'Glossary'));
  await expect(page.locator('.fullscreen-view .pane-header .pane-title')).toHaveText('Glossary');
  await expect(page.locator('.fullscreen-view .pane-header')).toHaveCSS('height', '48px');
  await expect(page.locator('.glossary-pane .pane-section-label').first()).toHaveCSS(
    'text-transform',
    'uppercase'
  );
  await expect(page.locator('.glossary-pane .disclosure-toggle').first()).toBeVisible();
});

test('script and stylesheet motion share the tokens, and reduced motion zeroes both', async ({page}) => {
  await open(page);
  const pane = page.evaluate(
    () =>
      new Promise<number>(resolve => {
        const look = () => {
          const found = document
            .getAnimations()
            .find(
              a => ((a.effect as KeyframeEffect).target as HTMLElement | null)?.id === 'passage-inspector'
            );
          if (found) resolve(Number(found.effect!.getTiming().duration));
          else requestAnimationFrame(look);
        };
        look();
      })
  );
  await page.keyboard.press('ControlOrMeta+Alt+r');
  expect(await pane).toBe(240);
  await expect(page.locator('.bar-title')).toHaveCSS('transition-duration', /^(0\.12s, ){3}0\.12s$/);
  await page.emulateMedia({reducedMotion: 'reduce'});
  await expect(page.locator('.bar-title')).toHaveCSS('transition-duration', /^(0s, ){3}0s$/);
  expect(
    await page.evaluate(() =>
      getComputedStyle(document.documentElement).getPropertyValue('--motion-slow').trim()
    )
  ).toMatch(/^0m?s$/);
});

test('one date formatter, and stylesheets that reject values outside the tokens', async () => {
  const source = 'frontend/src';
  for (const file of readdirSync(source).filter(name => name.endsWith('.ts') && name !== 'dates.ts')) {
    const text = readFileSync(`${source}/${file}`, 'utf8');
    expect(text, file).not.toMatch(
      /new Date\([^)]*\)\.toLocale|Intl\.DateTimeFormat|Intl\.RelativeTimeFormat/
    );
  }
  const project = await stylelint.lint({files: 'frontend/src/**/*.css'});
  expect(project.errored, project.report).toBe(false);
  const probe = await stylelint.lint({
    code: '@layer features { .x { padding: 7px 11px; border-top: 1px solid var(--hairline); font-size: 12px; } @media (max-width: 1200px) { .x { z-index: 3; } } }',
    codeFilename: 'frontend/src/styles/features/probe.css'
  });
  const rules = probe.results[0].warnings.map(warning => warning.rule);
  for (const rule of [
    'declaration-property-value-disallowed-list',
    'declaration-property-value-allowed-list',
    'media-feature-name-allowed-list'
  ])
    expect(rules).toContain(rule);
  expect(probe.results[0].warnings.map(warning => warning.text).join('\n')).not.toContain('1px solid');
});
