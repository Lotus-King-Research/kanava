// Chromium receives only a retained standalone document; all networking is disabled.
import {readFile, writeFile} from 'node:fs/promises';
import {createRequire} from 'node:module';
import {chromium} from 'playwright';
const require = createRequire(import.meta.url);
const [input, output] = process.argv.slice(2);
let browser;
async function close() { if (browser) { const active = browser; browser = undefined; await active.close(); } }
process.once('SIGTERM', () => { close().finally(() => process.exit(143)); });
process.once('SIGINT', () => { close().finally(() => process.exit(130)); });
try {
  browser = await chromium.launch({headless: true});
  const version = browser.version();
  const context = await browser.newContext({offline: true, serviceWorkers: 'block'});
  await context.route('**/*', route => route.abort());
  const page = await context.newPage();
  await page.emulateMedia({media: 'print', reducedMotion: 'reduce'});
  await page.setContent(await readFile(input, 'utf8'), {waitUntil: 'load', timeout: 30000});
  await page.evaluate(async () => {
    await document.fonts.ready;
    const required = [...document.querySelectorAll('.source,.target,.phonetic,.title')];
    for (const node of required) {
      const style = getComputedStyle(node);
      if (!document.fonts.check(`${style.fontWeight} ${style.fontSize} ${style.fontFamily}`, node.textContent)) throw new Error('A required publication font is unavailable.');
    }
  });
  const pdf = await page.pdf({preferCSSPageSize: true, printBackground: true, tagged: true, outline: true});
  await writeFile(output, pdf);
  process.stdout.write(JSON.stringify({engine: 'Chromium', engine_version: version, playwright_version: require('playwright/package.json').version,
    network: 'disabled', print_background: true, css_page_size: true, tagged: true, outline: true}));
} catch (error) {
  process.stderr.write(String(error.stack || error)); process.exitCode = 1;
} finally { await close(); }
