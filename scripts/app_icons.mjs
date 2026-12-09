// Renders Kanava's app icons from their SVG sources (frontend/public/icons), for the web app manifest and Safari.
// The sources hold the letter ཀ and its tsheg from Noto Serif Tibetan (SIL OFL 1.1) in the three palette colours;
// scripts/app_icon_svgs.py draws them. Usage: node scripts/app_icons.mjs
import {chromium} from 'playwright';
import {readFileSync} from 'node:fs';
import {fileURLToPath} from 'node:url';

const icons = fileURLToPath(new URL('../frontend/public/icons/', import.meta.url));
const renders = [
  ['kanava.svg', 'kanava-192.png', 192],
  ['kanava.svg', 'kanava-512.png', 512],
  ['kanava-maskable.svg', 'kanava-maskable-512.png', 512],
  ['kanava-maskable.svg', 'apple-touch-icon.png', 180]
];
const browser = await chromium.launch();
for (const [source, target, size] of renders) {
  const page = await browser.newPage({viewport: {width: size, height: size}});
  await page.setContent(
    `<style>html,body{margin:0;background:transparent}svg{display:block;width:${size}px;height:${size}px}</style>${readFileSync(icons + source, 'utf8')}`
  );
  await page.screenshot({path: icons + target, omitBackground: true});
  await page.close();
}
await browser.close();
