import {expect, type BrowserContext, type Locator, type Page} from '@playwright/test';
import {chooseProject, openSettings} from './navigation_helpers';

/** Shared by the recovery and autosave browser tests: recovery-qc.spec.ts (the 2026-11-21 QC and its first reviews) and
 * recovery-review.spec.ts (later review follow-ups), kept apart so each fits one CI shard. */
export const headers = {'X-Kanava-Client': 'recovery-qc'};
export type Fixture = {
  project: {project_id: string; title: string};
  source_edition: {source_edition_id: string};
};
export const save = (page: Page) => page.locator('.app-bar .bar-save');
export const row = (page: Page, id = 1) => page.locator(`.pair-row[data-segment="${id}"]`);
export const fixture = async (page: Page, kind: 'alignment' | 'source' = 'alignment'): Promise<Fixture> =>
  (await page.request.post(`/__test/${kind}/project`, {headers})).json();
export async function project(page: Page, kind: 'alignment' | 'source' = 'alignment') {
  const p = await fixture(page, kind);
  await page.goto('/');
  await chooseProject(page, new RegExp(p.project.title));
  return p;
}
/** Opens the project's text from a link, so nothing it last had open (a table, a source draft) opens over it. */
export async function openText(page: Page, p: Fixture) {
  await page.goto(`/?project=${p.project.project_id}&view=editor`);
  await expect(page.locator('.text-scroll[data-mounted="true"]')).toBeVisible();
}
/** Closes every window and opens a new one, as a browser restart does: each window's session goes, its storage stays. */
export async function restart(context: BrowserContext) {
  for (const open of context.pages()) await open.close();
  return context.newPage();
}
/** The library applies the first such request, but its answer never reaches the browser. Returns that answer's status. */
export async function loseAnswer(page: Page, url: string, method: string) {
  let status = 0;
  await page.route(url, async route => {
    if (status || route.request().method() !== method) return route.fallback();
    status = (await route.fetch()).status();
    await route.abort();
  });
  return () => status;
}
export async function caret(node: Locator, offset: number) {
  await node.evaluate((node, offset) => {
    const walker = document.createTreeWalker(node, NodeFilter.SHOW_TEXT);
    let left = offset,
      text: Node | null;
    while ((text = walker.nextNode())) {
      const length = text.textContent!.length;
      if (left <= length) {
        const range = document.createRange();
        range.setStart(text, left);
        range.collapse(true);
        getSelection()!.removeAllRanges();
        getSelection()!.addRange(range);
        return;
      }
      left -= length;
    }
  }, offset);
}
export async function phoneticText(page: Page) {
  await page.getByRole('button', {name: 'Select passage 1', exact: true}).click();
  await page.locator('.segment-row[data-segment="1"]').hover();
  await page
    .locator('.segment-row[data-segment="1"]')
    .getByRole('button', {name: 'Alignment', exact: true})
    .click();
  await page.locator('.words-phonetics > summary').click();
  const text = page.getByRole('textbox', {name: 'Phonetic text', exact: true});
  await expect(text).toBeVisible();
  return text;
}
export async function inspectorWidth(page: Page, width: number) {
  const settings = await openSettings(page, 'Workspace');
  await settings.getByLabel('Inspector width', {exact: true}).evaluate((node, width) => {
    const range = node as HTMLInputElement;
    range.value = String(width);
    range.dispatchEvent(new Event('input', {bubbles: true}));
  }, width);
}
export async function editLayer(page: Page, layer: string) {
  const settings = await openSettings(page, 'Appearance');
  await settings.getByLabel('Edit appearance for', {exact: true}).selectOption(layer);
  await page.keyboard.press('Escape');
  await expect(settings).toHaveCount(0);
}
/** Puts the Global appearance layer back as it was. */
export async function restoreGlobal(page: Page, original: {data: unknown}) {
  const global = (await (await page.request.get('/api/appearance/context')).json()).layers.global;
  expect(
    (
      await page.request.put('/api/appearance/preferences', {
        headers,
        data: {project_id: null, layer: 'global', expected_version: global.version, data: original.data}
      })
    ).ok()
  ).toBeTruthy();
}
export const projectTitle = async (page: Page, pid: string) =>
  (await (await page.request.get(`/api/projects/${pid}`)).json()).project as {
    title: string;
    author: string;
    description: string;
    entity_version: number;
  };
export const globalWidth = async (page: Page) =>
  (await (await page.request.get('/api/appearance/context')).json()).layers.global.data.values[
    'inspector-width'
  ];
export const translationParameter = async (page: Page) => {
  const parameter = (await (await page.request.get('/api/appearance/registry')).json()).parameters.find(
    (item: {type: string; group: string}) => item.type === 'number' && item.group === 'Translation'
  );
  return {
    parameter,
    value: parameter.minimum === Number(parameter.default) ? parameter.maximum : parameter.minimum
  };
};
export const appearanceContext = async (page: Page, pid: string) =>
  (await page.request.get(`/api/appearance/context?project_id=${pid}&view=editor`)).json();
export const numberParameters = async (page: Page) => {
  const parameters = (await (await page.request.get('/api/appearance/registry')).json()).parameters
    .filter((item: {type: string}) => item.type === 'number')
    .slice(0, 2);
  return parameters.map((parameter: {key: string; minimum: number; maximum: number; default: unknown}) => ({
    key: parameter.key,
    value: parameter.minimum === Number(parameter.default) ? parameter.maximum : parameter.minimum
  }));
};
