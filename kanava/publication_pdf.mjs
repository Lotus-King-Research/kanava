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
  const oversized = await page.evaluate(async () => {
    await document.fonts.ready;
    const required = [...document.querySelectorAll('.source,.target,.phonetic,.title')];
    for (const node of required) {
      const style = getComputedStyle(node);
      if (!document.fonts.check(`${style.fontWeight} ${style.fontSize} ${style.fontFamily}`, node.textContent)) throw new Error('A required publication font is unavailable.');
    }
    // Measure with the printable width, the same fonts and the same print CSS as the PDF.
    const article = document.querySelector('article');
    const size = document.createElement('div');
    size.style.cssText = 'position:absolute;visibility:hidden;'
      + 'width:calc(var(--paper-width) - var(--margin-left) - var(--margin-right));'
      + 'height:calc(var(--paper-height) - var(--margin-top) - var(--margin-bottom));';
    document.body.append(size);
    const {width, height} = size.getBoundingClientRect();
    size.remove();
    article.style.width = Math.floor(width) + 'px';
    const pair = [...article.querySelectorAll('.unit')].find(unit =>
      unit.querySelector(':scope > .target') && unit.querySelector(':scope > .source')
      && unit.getBoundingClientRect().height > Math.floor(height));
    article.style.removeProperty('width');
    return pair ? Number(pair.dataset.segment) : null;
  });
  if (oversized !== null) {
    process.stdout.write(JSON.stringify({oversized_pair: oversized}));
  } else {
    const pdf = await page.pdf({preferCSSPageSize: true, printBackground: true, tagged: true, outline: true});
    await writeFile(output, pdf);
    process.stdout.write(JSON.stringify({engine: 'Chromium', engine_version: version, playwright_version: require('playwright/package.json').version,
      network: 'disabled', print_background: true, css_page_size: true, tagged: true, outline: true}));
  }
} catch (error) {
  process.stderr.write(String(error.stack || error)); process.exitCode = 1;
} finally { await close(); }
