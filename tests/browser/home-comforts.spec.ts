import {test, expect, type Locator, type Page} from '@playwright/test';
import {chooseProject, goToPassage, settingsSection, textReady} from './navigation_helpers';

// Stage 6 (#10): an installable window, a daylight theme, focus mode, Tibetan inside the interface and one icon grid.
// One test for each item of the issue's "Done when".
const headers = {'X-Kanava-Client': 'home-comforts-tests'};
async function rhythm(page: Page) {
  const p = await (await page.request.post('/__test/rhythm/project', {headers})).json();
  await page.goto('/');
  await chooseProject(page, new RegExp(p.project.title));
  return p;
}
const bar = (page: Page) => page.locator('.app-bar');
const scroll = (page: Page) => page.locator('.text-scroll');
/** The focus line: about two fifths down the text area, where focus mode holds the active passage. */
const focusLine = (page: Page) => scroll(page).evaluate(node => Math.round(node.clientHeight * 0.38));
/** The caret at the end of a passage's translation: End keeps it on a Mac. */
const caretAtEnd = (text: Locator) =>
  text.evaluate(node => {
    (node as HTMLElement).focus();
    const range = document.createRange();
    range.selectNodeContents(node);
    range.collapse(false);
    getSelection()!.removeAllRanges();
    getSelection()!.addRange(range);
  });
/** A command, run from the palette: in focus mode the bar's own controls are above the window's edge. */
async function run(page: Page, title: string) {
  await page.keyboard.press('ControlOrMeta+k');
  const field = page.getByRole('combobox', {name: 'Search', exact: true});
  await field.fill(title);
  await expect(page.locator('dialog[open]').getByRole('option').first()).toContainText(title);
  await field.press('Enter');
  await expect(field).toHaveCount(0);
}
const topInText = (page: Page, row: Locator) =>
  row.evaluate(node =>
    Math.round(node.getBoundingClientRect().top - node.closest('.text-scroll')!.getBoundingClientRect().top)
  );
type Described = {nodeType: number; backendNodeId: number; children?: Described[]; shadowRoots?: Described[]};
/** The fonts the browser drew a node's text with. A field draws its text inside its own shadow tree, so the element
 * that holds the text is asked. */
async function drawnWith(page: Page, selector: string) {
  const cdp = await page.context().newCDPSession(page);
  await cdp.send('DOM.enable');
  await cdp.send('CSS.enable');
  const {root} = await cdp.send('DOM.getDocument', {depth: -1, pierce: true});
  const {nodeId} = await cdp.send('DOM.querySelector', {nodeId: root.nodeId, selector});
  const {node} = (await cdp.send('DOM.describeNode', {nodeId, depth: -1, pierce: true})) as {node: Described};
  const holder = (item: Described): Described | undefined =>
    item.children?.some(child => child.nodeType === 3)
      ? item
      : [...(item.shadowRoots ?? []), ...(item.children ?? [])].map(holder).find(Boolean);
  const {nodeIds} = await cdp.send('DOM.pushNodesByBackendIdsToFrontend', {
    backendNodeIds: [(holder(node) ?? node).backendNodeId]
  });
  const {fonts} = await cdp.send('CSS.getPlatformFontsForNode', {nodeId: nodeIds[0]});
  await cdp.detach();
  return fonts.map(font => font.familyName);
}
/** The rows of a screenshot that hold ink, as a first and last row, read in the page. */
async function inkRows(page: Page, png: Buffer) {
  return page.evaluate(async data => {
    const image = new Image();
    image.src = 'data:image/png;base64,' + data;
    await image.decode();
    const canvas = document.createElement('canvas');
    canvas.width = image.width;
    canvas.height = image.height;
    const context = canvas.getContext('2d')!;
    context.drawImage(image, 0, 0);
    const pixels = context.getImageData(0, 0, image.width, image.height).data;
    const at = (x: number, y: number) => {
      const i = (y * image.width + x) * 4;
      return pixels[i] + pixels[i + 1] + pixels[i + 2];
    };
    const ground = at(Math.floor(image.width / 2), 1);
    let first = -1,
      last = -1;
    for (let y = 2; y < image.height - 2; y++)
      for (let x = 2; x < image.width - 2; x++)
        if (Math.abs(at(x, y) - ground) > 120) {
          if (first < 0) first = y;
          last = y;
          break;
        }
    return {first, last, height: image.height};
  }, png.toString('base64'));
}
/** A field's Tibetan is drawn in Noto Serif Tibetan and not clipped: its ink is as tall in the field as the same text
 * set freely beside it, with the field's own font, whose faces the browser reports (a field hides its text from that report). */
async function unclipped(page: Page, field: Locator) {
  // Measured once the fonts are in and the dialog around the field has finished fading in.
  await field.evaluate(async node => {
    (node as HTMLElement).style.caretColor = 'transparent';
    (node as HTMLElement).blur();
    await document.fonts.ready;
    for (let item: Element | null = node; item; item = item.parentElement)
      await Promise.all(item.getAnimations().map(animation => animation.finished.catch(() => {})));
  });
  // A frame that holds still: two captures alike.
  let shot = await field.screenshot();
  for (let i = 0; i < 10; i++) {
    const next = await field.screenshot();
    if (next.equals(shot)) break;
    shot = next;
  }
  const inField = await inkRows(page, shot);
  await field.evaluate(node => {
    const style = getComputedStyle(node),
      free = document.createElement('div');
    free.id = 'free-tibetan';
    // Beside the field, in the same dialog: the top layer would cover anything placed over the page.
    Object.assign(free.style, {
      display: 'block',
      width: 'max-content',
      padding: '24px',
      whiteSpace: 'pre',
      lineHeight: 'normal',
      background: style.backgroundColor,
      color: style.color,
      fontFamily: style.fontFamily,
      fontSize: style.fontSize,
      fontWeight: style.fontWeight,
      letterSpacing: style.letterSpacing
    });
    free.textContent = (node as HTMLInputElement).value;
    node.after(free);
  });
  const free = await inkRows(page, await page.locator('#free-tibetan').screenshot()),
    fonts = await drawnWith(page, '#free-tibetan');
  await page.locator('#free-tibetan').evaluate(node => node.remove());
  expect(fonts, "the field's font draws Tibetan in Noto Serif Tibetan").toContain('Noto Serif Tibetan');
  expect(fonts).not.toContain('Kokonor');
  expect(inField.first, 'ink starts inside the field').toBeGreaterThan(1);
  expect(
    inField.last - inField.first,
    'the field shows the whole height of the stacks'
  ).toBeGreaterThanOrEqual(free.last - free.first - 1);
}

test.describe('the installable window', () => {
  // The service worker is blocked everywhere else (playwright.config.ts).
  test.use({serviceWorkers: 'allow'});
  test('Kanava installs as its own window, and explains a stopped server when it opens', async ({
    page,
    context
  }) => {
    await rhythm(page);
    // The page names its manifest and icons, and Chromium finds nothing that stops an install.
    await expect(page.locator('link[rel=manifest]')).toHaveAttribute('href', '/manifest.webmanifest');
    await expect(page.locator('link[rel=icon]')).toHaveAttribute('href', '/icons/kanava.svg');
    await expect(page.locator('link[rel=apple-touch-icon]')).toHaveAttribute(
      'href',
      '/icons/apple-touch-icon.png'
    );
    const cdp = await context.newCDPSession(page);
    const manifest = await cdp.send('Page.getAppManifest');
    expect(manifest.errors).toEqual([]);
    expect((await cdp.send('Page.getInstallabilityErrors')).installabilityErrors).toEqual([]);
    const body = JSON.parse(manifest.data!);
    expect(body).toMatchObject({
      name: 'Kanava',
      start_url: '/',
      scope: '/',
      display: 'standalone',
      theme_color: '#262421',
      background_color: '#262421'
    });
    // Each icon is the size it claims: a PNG's width and height are in its header.
    for (const icon of body.icons as {src: string; sizes: string; type: string; purpose: string}[]) {
      const response = await page.request.get(icon.src);
      expect(response.headers()['content-type']).toBe(icon.type);
      if (icon.type === 'image/png') {
        const png = await response.body();
        expect(`${png.readUInt32BE(16)}x${png.readUInt32BE(20)}`).toBe(icon.sizes);
      }
    }
    expect(body.icons.map((icon: {purpose: string}) => icon.purpose)).toContain('maskable');
    // The service worker holds the whole origin, and answers a stopped server with a page that says so.
    expect(await page.evaluate(async () => (await navigator.serviceWorker.ready).scope)).toBe(
      'http://127.0.0.1:8754/'
    );
    await context.setOffline(true);
    await page.reload();
    await expect(page.getByRole('heading', {name: 'Kanava is not running', exact: true})).toBeVisible();
    await expect(page.locator('main')).toContainText('uv run kanava');
    // Back in reach, the window reconnects by itself.
    await context.setOffline(false);
    await expect(bar(page).locator('.bar-title')).toBeVisible({timeout: 10000});
  });
});

test('a daylight theme derives from the three palette colours, and dark stays the default', async ({
  page
}) => {
  const p = await rhythm(page);
  const root = page.locator('html');
  await expect(root).toHaveAttribute('data-theme', 'dark');
  await expect(page.locator('meta[name=theme-color]')).toHaveAttribute('content', '#262421');
  // The colours in use, and their contrast on the page, measured in the page.
  const palette = () =>
    page.evaluate(() => {
      const probe = (value: string) => {
        const node = document.createElement('span');
        node.style.color = value;
        document.body.append(node);
        const color = getComputedStyle(node).color;
        node.remove();
        return color;
      };
      const rgb = (color: string) => {
        const canvas = document.createElement('canvas').getContext('2d')!;
        canvas.fillStyle = color;
        canvas.fillRect(0, 0, 1, 1);
        return [...canvas.getImageData(0, 0, 1, 1).data.slice(0, 3)];
      };
      const luminance = (color: number[]) => {
        const [r, g, b] = color.map(v => {
          v /= 255;
          return v <= 0.03928 ? v / 12.92 : ((v + 0.055) / 1.055) ** 2.4;
        });
        return 0.2126 * r + 0.7152 * g + 0.0722 * b;
      };
      const contrast = (a: number[], b: number[]) => {
        const [x, y] = [luminance(a), luminance(b)].sort((m, n) => n - m);
        return Math.round(((x + 0.05) / (y + 0.05)) * 100) / 100;
      };
      const ground = rgb(getComputedStyle(document.documentElement).backgroundColor),
        ink = rgb(getComputedStyle(document.documentElement).color);
      const muted = rgb(probe('var(--muted)')),
        accentText = rgb(probe('var(--accent-text)')),
        accent = rgb(probe('var(--accent)')),
        onAccent = rgb(probe('var(--on-accent)'));
      return {
        ground,
        ink,
        accent,
        onAccent,
        ink_ground: contrast(ink, ground),
        muted_ground: contrast(muted, ground),
        accent_ground: contrast(accentText, ground),
        onAccent_accent: contrast(onAccent, accent)
      };
    });
  const dark = await palette();
  // The accent is gold (polish pass): its text reads on the page, and text on it is dark.
  expect(dark).toMatchObject({ground: [38, 36, 33], ink: [224, 219, 210], accent: [184, 145, 58]});
  expect(dark.muted_ground).toBeGreaterThanOrEqual(4.5);
  expect(dark.accent_ground).toBeGreaterThanOrEqual(4.5);
  expect(dark.onAccent_accent).toBeGreaterThanOrEqual(4.5);
  expect(Math.max(...dark.onAccent)).toBeLessThan(64);

  // The Theme setting is in Appearance, beside the three colours; set for this text only, it leaves the others dark.
  await page.keyboard.press('ControlOrMeta+Alt+Comma');
  const appearance = page.getByRole('region', {name: 'Settings', exact: true});
  await expect(appearance).toBeVisible();
  await settingsSection(appearance, 'Appearance');
  await appearance.getByRole('combobox', {name: 'Edit appearance for', exact: true}).selectOption('project');
  await appearance
    .locator('details.control-group', {hasText: 'Palette and surfaces'})
    .locator('summary')
    .click();
  const theme = appearance.getByRole('combobox', {name: 'Theme', exact: true});
  await expect(theme.locator('option')).toHaveText(['Dark', 'Daylight', 'Match the system']);
  await expect(theme).toHaveValue('dark');
  await theme.selectOption('daylight');
  await expect(root).toHaveAttribute('data-theme', 'daylight');
  await expect(appearance.locator('.appearance-preview')).toHaveAttribute('data-theme', 'daylight');
  await page.keyboard.press('Escape');
  await expect(appearance).toHaveCount(0);

  // Daylight is the same three colours: the foreground, lightened, is the page and the background its ink; the accent keeps its value.
  const day = await palette();
  expect(day.ink).toEqual([38, 36, 33]);
  expect(day.accent).toEqual([184, 145, 58]);
  expect(day.onAccent).toEqual(dark.onAccent);
  expect(day.onAccent_accent).toBeGreaterThanOrEqual(4.5);
  for (const [value, expected] of day.ground.map((v, i) => [v, [224, 219, 210][i] * 0.6 + 255 * 0.4]))
    expect(Math.abs(value - expected)).toBeLessThanOrEqual(1);
  expect(day.ink_ground).toBeGreaterThanOrEqual(12);
  expect(day.muted_ground).toBeGreaterThanOrEqual(4.5);
  expect(day.accent_ground).toBeGreaterThanOrEqual(4.5);
  const hex = '#' + day.ground.map(v => v.toString(16).padStart(2, '0')).join('');
  await expect(page.locator('meta[name=theme-color]')).toHaveAttribute('content', hex);
  // The menu shows it; the palette offers the way back.
  await page.getByRole('button', {name: 'Application menu', exact: true}).click();
  await expect(page.getByRole('menuitemradio', {name: 'Daylight', exact: true})).toHaveAttribute(
    'aria-checked',
    'true'
  );
  await expect(page.getByRole('menuitemradio', {name: 'Dark', exact: true})).toHaveAttribute(
    'aria-checked',
    'false'
  );
  await expect(page.getByRole('menuitemcheckbox', {name: 'Focus mode', exact: true})).toHaveAttribute(
    'aria-checked',
    'false'
  );
  await page.keyboard.press('Escape');

  // The next start opens in daylight before the settings arrive.
  let release = () => {};
  const held = new Promise<void>(resolve => {
    release = resolve;
  });
  await page.route('**/api/appearance/context**', async route => {
    await held;
    await route.continue();
  });
  await page.reload();
  await expect(root).toHaveAttribute('data-theme', 'daylight');
  expect(await page.locator('.text-scroll[data-mounted="true"]').count()).toBe(0);
  // Released, the route passes the settings on.
  release();
  await chooseProject(page, new RegExp(p.project.title));
  await expect(root).toHaveAttribute('data-theme', 'daylight');

  // Match the system follows it, both ways.
  await page.emulateMedia({colorScheme: 'dark'});
  await run(page, 'Theme: Match the system');
  await expect(root).toHaveAttribute('data-theme', 'dark');
  await page.emulateMedia({colorScheme: 'light'});
  await expect(root).toHaveAttribute('data-theme', 'daylight');
  await run(page, 'Theme: Dark');
  await expect(root).toHaveAttribute('data-theme', 'dark');
  await expect(page.locator('meta[name=theme-color]')).toHaveAttribute('content', '#262421');
});

test('focus mode hides the chrome, holds the active passage on one line and dims the rest, for a whole session', async ({
  page,
  context
}) => {
  const p = await rhythm(page);
  const row = (id: number) => page.locator(`.pair-row[data-segment="${id}"]`),
    save = bar(page).locator('.bar-save');
  await goToPassage(page, 3);
  await row(3).locator('.target-text').click();
  await page.keyboard.press('ControlOrMeta+Period');
  const app = page.locator('#app');
  await expect(app).toHaveAttribute('data-focus', '');
  // The chrome steps aside: the bar above the window's edge, the rail gone, the inspector closed.
  await expect(bar(page)).not.toBeInViewport();
  await expect(page.locator('.outline-rail')).toBeHidden();
  await expect(page.locator('#passage-inspector')).toBeHidden();
  const line = await focusLine(page);
  await expect.poll(async () => Math.abs((await topInText(page, row(3))) - line)).toBeLessThanOrEqual(2);
  await expect(row(3)).toHaveClass(/active/);
  await expect(row(3)).toHaveCSS('opacity', '1');
  await expect(row(4)).toHaveCSS('opacity', '0.3');
  // Writing: the edit saves, as always.
  await caretAtEnd(row(3).locator('.target-text'));
  await page.keyboard.type(' Again.');
  await expect(save).toHaveText('Saved');
  await expect(row(3).locator('.target-text')).toContainText('Again.');
  // Moving: from the passage, J holds the next one on the same line.
  await page.keyboard.press('Escape');
  await expect(row(3)).toBeFocused();
  await page.keyboard.press('j');
  await expect(row(4)).toHaveClass(/active/);
  await expect.poll(async () => Math.abs((await topInText(page, row(4))) - line)).toBeLessThanOrEqual(2);
  await expect(row(3)).toHaveCSS('opacity', '0.3');
  // Deciding: R marks it Ready; F opens its review in the inspector, and Esc closes it without leaving focus mode.
  await page.keyboard.press('r');
  await expect(row(4)).toHaveAttribute('data-ready', 'true');
  await page.keyboard.press('f');
  await expect(page.locator('#passage-inspector')).toBeVisible();
  await page.keyboard.press('Escape');
  await expect(page.locator('#passage-inspector')).toBeHidden();
  await expect(app).toHaveAttribute('data-focus', '');
  // Finding: ⌘F opens the find bar in focus mode.
  await page.keyboard.press('ControlOrMeta+f');
  const find = page.getByRole('searchbox', {name: 'Find in text', exact: true});
  await expect(find).toBeVisible();
  await find.fill('Clarity');
  await expect(page.locator('.pair-row[data-segment="7"]')).toBeVisible();
  await page.keyboard.press('Escape');
  await expect(find).toHaveCount(0);
  await expect(app).toHaveAttribute('data-focus', '');
  // The top edge brings the bar back while the pointer rests there, and the menu shows the mode.
  await page.mouse.move(960, 2);
  await expect(bar(page)).toBeInViewport();
  await page.getByRole('button', {name: 'Application menu', exact: true}).click();
  await expect(page.getByRole('menuitemcheckbox', {name: 'Focus mode', exact: true})).toHaveAttribute(
    'aria-checked',
    'true'
  );
  // Esc returns focus to the menu's button, which keeps the bar; back in the text, it steps aside.
  await page.keyboard.press('Escape');
  await expect(bar(page)).toBeInViewport();
  await row(4).locator('.target-text').click();
  await page.mouse.move(960, 500);
  await expect(bar(page)).not.toBeInViewport();
  // A save that fails brings the bar back by itself, and it steps aside again once the save succeeds.
  await context.setOffline(true);
  await caretAtEnd(row(4).locator('.target-text'));
  await page.keyboard.type(' Still.');
  await expect(save).toHaveText('Offline');
  await expect(bar(page)).toBeInViewport();
  await context.setOffline(false);
  await expect(save).toHaveText('Saved');
  await page.mouse.move(960, 600);
  await expect(bar(page)).not.toBeInViewport();
  // A reload keeps the mode for this window.
  await page.reload();
  await textReady(page);
  await expect(app).toHaveAttribute('data-focus', '');
  await expect(bar(page)).not.toBeInViewport();
  // Reading: the passage on the focus line is the held one, and it follows the text as it scrolls.
  await run(page, 'Read');
  await expect(page.locator('.text-scroll.continuous-reader[data-mounted="true"]')).toBeVisible();
  await expect(app).toHaveAttribute('data-focus', '');
  const held = async () =>
    page.locator('.reading-unit[data-held]').evaluate(node => {
      const scroll = node.closest('.text-scroll')!,
        top = node.getBoundingClientRect().top - scroll.getBoundingClientRect().top;
      return {
        id: (node as HTMLElement).dataset.segment,
        top,
        bottom: top + node.getBoundingClientRect().height
      };
    });
  await expect
    .poll(async () => {
      const unit = await held();
      return unit.top <= line && unit.bottom > line;
    })
    .toBe(true);
  const first = (await held()).id;
  await scroll(page).evaluate(node => node.scrollBy(0, 400));
  await expect.poll(async () => (await held()).id).not.toBe(first);
  await expect(page.locator('.reading-unit:not([data-held])').first()).toHaveCSS('opacity', '0.3');
  // Esc leaves once nothing else is open, and the chrome returns.
  await page.keyboard.press('Escape');
  await expect(app).not.toHaveAttribute('data-focus', '');
  await expect(bar(page)).toBeInViewport();
  expect((await bar(page).boundingBox())!.y).toBe(0);
  await expect(page.locator('.outline-rail')).toBeVisible();
  await expect(page.locator('.reading-unit[data-held]')).toHaveCount(0);
});

test('Tibetan in fields and in mixed text is Noto Serif Tibetan at about 1.3× the Latin, with no clipped stacks', async ({
  page
}) => {
  const p = await rhythm(page);
  // A title and author in Tibetan, as a translator names a text.
  const detail = await (await page.request.get(`/api/projects/${p.project.project_id}`)).json();
  const syllables = [
    'ཀ',
    'ཁ',
    'ག',
    'ང',
    'ཅ',
    'ཆ',
    'ཇ',
    'ཉ',
    'ཏ',
    'ཐ',
    'ད',
    'ན',
    'པ',
    'ཕ',
    'བ',
    'མ',
    'ཙ',
    'ཚ',
    'ཛ',
    'ཝ',
    'ཞ',
    'ཟ',
    'འ',
    'ཡ',
    'ར',
    'ལ',
    'ཤ',
    'ས',
    'ཧ',
    'ཨ'
  ];
  const named =
    'ནམ་མཁའ་སྤྲིན་ཕུང་། ' +
    Array.from({length: 4}, () => syllables[Math.floor(Math.random() * syllables.length)]).join('་');
  const renamed = await page.request.patch(`/api/projects/${p.project.project_id}`, {
    headers: {...headers, 'X-Operation-Id': crypto.randomUUID()},
    data: {
      expected_version: detail.project.entity_version,
      title: named,
      author: 'ཀློང་ཆེན་རབ་འབྱམས།',
      description: '',
      archived: false,
      selected_source_edition_id: detail.project.selected_source_edition_id
    }
  });
  expect(renamed.ok(), await renamed.text()).toBeTruthy();
  const deep = 'སྒྲུབ་བརྒྱུད་ཀྱི་ཞིང་ཁམས། ཕྱྭ་ཀྵྣཱ';
  // The Library's search, with a Tibetan query: the field grows to hold its stacks.
  await page.reload();
  await bar(page).locator('.bar-title').click();
  const search = page.getByRole('searchbox', {name: 'Search projects', exact: true});
  await search.fill(deep);
  await expect(search).toHaveAttribute('data-script', 'bo');
  expect(Math.round((await search.boundingBox())!.height)).toBe(40);
  await unclipped(page, search);
  await chooseProject(page, new RegExp(named));
  // The bar's title: the interface's Tibetan at 1.3× the bar's 13 px, never clipped above or below.
  const title = bar(page).locator('.bar-title-text');
  await expect(title).toHaveAttribute('lang', 'bo');
  await expect(title).toHaveCSS('font-size', '17px');
  await expect(title).toHaveCSS('overflow-y', 'visible');
  expect(await drawnWith(page, '.bar-title-text')).toEqual(['Noto Serif Tibetan']);
  // Mixed text: the finding on passage 9 quotes Tibetan, which is wrapped, sized from the text around it and drawn in Noto.
  await goToPassage(page, 9);
  await page.locator('.pair-row[data-segment="9"] .target-text').click();
  await page.keyboard.press('Escape');
  await page.keyboard.press('f');
  const quoted = page.locator('#passage-inspector span[lang=bo]', {hasText: 'ཡེ་ཤེས་'}).first();
  await expect(quoted).toBeVisible();
  const sizes = await quoted.evaluate(node => [
    parseFloat(getComputedStyle(node).fontSize),
    parseFloat(getComputedStyle(node.parentElement!).fontSize)
  ]);
  expect(sizes[0]).toBe(Math.round(sizes[1] * 1.3));
  expect(await drawnWith(page, '#passage-inspector span[lang=bo]')).toEqual(['Noto Serif Tibetan']);
  await expect(page.locator('#passage-inspector')).toContainText("ཡེ་ཤེས་ can also be read as 'gnosis'.");
  // Find, the switcher and the text's details: each field holds Tibetan whole.
  await page.keyboard.press('Escape');
  await page.keyboard.press('ControlOrMeta+f');
  const find = page.getByRole('searchbox', {name: 'Find in text', exact: true});
  await find.fill(deep);
  await expect(find).toHaveAttribute('data-script', 'bo');
  await unclipped(page, find);
  await page.keyboard.press('Escape');
  await page.keyboard.press('ControlOrMeta+p');
  const go = page.getByRole('combobox', {name: 'Search', exact: true});
  const height = Math.round((await go.boundingBox())!.height);
  await go.fill(deep);
  await expect(go).toHaveAttribute('data-script', 'bo');
  expect(Math.round((await go.boundingBox())!.height), 'the field keeps its height').toBe(height);
  await unclipped(page, go);
  await go.fill('ནམ་མཁའ');
  // The switcher lists the text by its Tibetan title, in the interface's Tibetan.
  const option = page.getByRole('option', {name: new RegExp(named)}).first();
  await expect(option.locator('[lang=bo]').first()).toHaveCSS('font-size', '17px');
  await page.keyboard.press('Escape');
  await run(page, 'Project settings');
  const details = page.getByRole('region', {name: 'Settings', exact: true});
  const titleField = details.getByRole('textbox', {name: 'Title', exact: true}).first(),
    authorField = details.getByRole('textbox', {name: 'Author', exact: true}).first();
  await expect(titleField).toHaveValue(named);
  await expect(titleField).toHaveAttribute('data-script', 'bo');
  await expect(authorField).toHaveAttribute('data-script', 'bo');
  await unclipped(page, titleField);
  await unclipped(page, authorField);
  await page.keyboard.press('Escape');
  // The Library names the author in Tibetan too, at 1.3× its small Latin size.
  await bar(page).locator('.bar-title').click();
  const author = page
    .locator('.fullscreen-view[data-view=library] .library-author[lang=bo]', {hasText: 'ཀློང་ཆེན་རབ་འབྱམས།'})
    .first();
  await expect(author).toHaveCSS('font-size', '16px');
  await page.keyboard.press('Escape');
});

test('every icon is on one 20-unit grid with one 1.5 px stroke, and reads the same size as its neighbours', async ({
  page
}) => {
  await rhythm(page);
  await goToPassage(page, 9);
  const row = page.locator('.pair-row[data-segment="9"]');
  await row.locator('.target-text').click();
  await page.keyboard.press('Escape');
  await page.keyboard.press('f');
  await expect(page.locator('#passage-inspector')).toBeVisible();
  await row.hover();
  await expect(row.locator('.pair-tools')).toBeVisible();
  const icons = await page
    .evaluate(() =>
      [...document.querySelectorAll('svg')]
        .filter(svg => svg.closest('.icon-control, .bar-command, .passage-glyph'))
        .map(svg => {
          const shapes = [...svg.querySelectorAll<SVGGraphicsElement>('path, circle')],
            box = svg.getBBox();
          return {
            where:
              svg.closest('button')?.getAttribute('aria-label') ?? svg.parentElement!.className.toString(),
            glyph: !!svg.closest('.passage-glyph'),
            tool: !!svg.closest('.pair-tool'),
            command: !!svg.closest('.bar-command'),
            viewBox: svg.getAttribute('viewBox'),
            size: Math.round(svg.getBoundingClientRect().width),
            box: [box.x, box.y, box.x + box.width, box.y + box.height],
            extent: Math.max(box.width, box.height),
            strokes: shapes
              .filter(shape => getComputedStyle(shape).stroke !== 'none')
              .map(shape => ({
                width: getComputedStyle(shape).strokeWidth,
                effect: getComputedStyle(shape).vectorEffect
              }))
          };
        })
    )
    .then(all => all.filter(icon => icon.size > 0));
  expect(icons.length).toBeGreaterThan(15);
  for (const icon of icons) {
    expect(icon.viewBox, icon.where).toBe('0 0 20 20');
    for (const stroke of icon.strokes)
      expect(stroke, icon.where).toEqual({width: '1.5px', effect: 'non-scaling-stroke'});
    // Drawn inside the grid's 2–18, a stroke's half-width to spare.
    expect(Math.min(...icon.box.slice(0, 2)), icon.where).toBeGreaterThanOrEqual(1.25);
    expect(Math.max(...icon.box.slice(2)), icon.where).toBeLessThanOrEqual(18.75);
    // Icons read alike: none of them is drawn much smaller or larger than the rest.
    if (!icon.glyph) {
      expect(icon.extent, icon.where).toBeGreaterThanOrEqual(10);
      expect(icon.extent, icon.where).toBeLessThanOrEqual(15.5);
    }
  }
  // Shown at the grid's own size in the bar and the inspector, and at four fifths of it among the passage tools.
  expect(
    new Set(icons.filter(icon => !icon.glyph && !icon.tool && !icon.command).map(icon => icon.size))
  ).toEqual(new Set([20]));
  expect(new Set(icons.filter(icon => icon.command).map(icon => icon.size))).toEqual(new Set([16]));
  expect(new Set(icons.filter(icon => icon.tool).map(icon => icon.size))).toEqual(new Set([16]));
});
