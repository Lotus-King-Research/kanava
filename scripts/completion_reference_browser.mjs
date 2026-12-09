// Read-only UI inspection against a disposable reference copy. No model workers.
import {spawn} from 'node:child_process';
import {writeFile, mkdir} from 'node:fs/promises';
import {chromium} from 'playwright';
import {resolve} from 'node:path';

const library = process.argv[2],
  evidence = process.argv[3];
if (!library || !evidence || !library.includes('acceptance-release-'))
  throw new Error('Pass the disposable acceptance-release library and evidence directory.');
const base = 'http://127.0.0.1:8756';
await mkdir(evidence, {recursive: true});
const server = spawn(
  resolve('.venv/bin/python'),
  [
    '-c',
    "import sys,uvicorn;from kanava.api import create_app;app=create_app(sys.argv[1],enable_workers=False,allowed_origins=['http://127.0.0.1:8756']);uvicorn.run(app,host='127.0.0.1',port=8756,log_level='warning')",
    resolve(library)
  ],
  {
    cwd: process.cwd(),
    stdio: ['ignore', 'pipe', 'pipe'],
    env: {...process.env, PYTHONPATH: process.cwd(), PYTHONDONTWRITEBYTECODE: '1'}
  }
);
let log = '';
server.stdout.on('data', chunk => (log += chunk));
server.stderr.on('data', chunk => (log += chunk));
let browser;
try {
  for (let trial = 0; trial < 80; trial++) {
    try {
      if ((await fetch(base + '/api/health')).ok) break;
    } catch {}
    if (trial === 79 || server.exitCode !== null)
      throw new Error('Reference server did not become ready: ' + log);
    await new Promise(done => setTimeout(done, 250));
  }
  browser = await chromium.launch({headless: true});
  const page = await browser.newPage({viewport: {width: 1500, height: 1000}}),
    errors = [],
    writes = [];
  page.on('pageerror', error => errors.push(error.message));
  page.on('request', request => {
    if (!['GET', 'HEAD', 'OPTIONS'].includes(request.method())) writes.push(new URL(request.url()).pathname);
  });
  await page.goto(base);
  await page.locator('.project-link').first().click();
  await page.getByLabel('Translation edition', {exact: true}).waitFor();
  await page
    .getByLabel('Translation edition', {exact: true})
    .selectOption('edition_cc1a0eedc6954d2db54df0535e94c37a');
  const reader = page.getByRole('button', {name: 'Editor', exact: true});
  if (await reader.isVisible()) await reader.click();
  await page.getByRole('textbox', {name: 'Search text', exact: true}).fill('');
  await page.getByRole('textbox', {name: 'Search text', exact: true}).press('Enter');
  await page.getByLabel('Passage filter', {exact: true}).selectOption('all');
  const checks = [];
  for (const passage of [1, 49, 88, 132, 146]) {
    await page.getByLabel('Go to passage', {exact: true}).fill(String(passage));
    await page.getByRole('button', {name: 'Go', exact: true}).click();
    const target = page.getByRole('textbox', {name: `Translation passage ${passage}`, exact: true});
    await target.waitFor({state: 'visible'});
    const state = await (
      await page.request.get(
        `${base}/api/editions/edition_cc1a0eedc6954d2db54df0535e94c37a/segments/${passage}`
      )
    ).json();
    const expected = state.draft?.text ?? state.head.target_text;
    if ((await target.textContent()) !== expected)
      throw new Error(`Rendered text differs at passage ${passage}`);
    checks.push({passage, exact_target: true, mounted_rows: await page.locator('.editing-unit').count()});
  }
  await page.screenshot({path: resolve(evidence, 'reference-editor.png')});
  await page.getByRole('button', {name: 'Reader', exact: true}).click();
  await page.getByLabel('Reading layout', {exact: true}).waitFor();
  await page.getByLabel('Go to passage', {exact: true}).fill('146');
  await page.getByRole('button', {name: 'Go', exact: true}).click();
  await page.locator('.reading-unit[data-segment="146"]').waitFor({state: 'visible'});
  await page.screenshot({path: resolve(evidence, 'reference-reader.png')});
  await page.getByRole('button', {name: 'Editor', exact: true}).click();
  await page.getByRole('textbox', {name: 'Translation passage 146', exact: true}).waitFor({state: 'visible'});
  await page.getByRole('button', {name: 'Notes', exact: true}).click();
  await page.screenshot({path: resolve(evidence, 'reference-editorial-panel.png')});
  await page.getByRole('button', {name: 'Processing', exact: true}).click();
  await page.locator('.processing-workbench .run-card').first().waitFor();
  await page.screenshot({path: resolve(evidence, 'reference-processing.png')});
  if (errors.length) throw new Error(JSON.stringify(errors));
  const unexpected = writes.filter(
    path =>
      !['/reading-position', '/editing-position', '/workspace', '/editing-window', '/reading-window'].some(
        suffix => path.endsWith(suffix)
      )
  );
  if (unexpected.length)
    throw new Error('Unexpected mutation route during inspection: ' + JSON.stringify(unexpected));
  await writeFile(
    resolve(evidence, 'reference-browser.json'),
    JSON.stringify(
      {
        checked_at: new Date().toISOString(),
        copy_library: resolve(library),
        workers_enabled: false,
        edition_id: 'edition_cc1a0eedc6954d2db54df0535e94c37a',
        checks,
        reader_editor_round_trip: 146,
        editorial_panel: true,
        processing_history: true,
        errors,
        post_or_put_routes: [...new Set(writes)]
      },
      null,
      2
    ) + '\n'
  );
} finally {
  await browser?.close();
  server.kill('SIGTERM');
  await writeFile(resolve(evidence, 'reference-server.log'), log);
}
