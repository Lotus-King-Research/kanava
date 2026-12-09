import {recoveryStorage} from './account';
/** The page's theme (stage 6): dark, the designed default, or daylight for a bright room, or whichever of
 * the two the system prefers. It comes from the Theme appearance setting; tokens.css derives both themes
 * from the same three palette colours. */
export type Theme = 'dark' | 'daylight';
export const themeLabels: Record<string, string> = {
  dark: 'Dark',
  daylight: 'Daylight',
  system: 'Match the system'
};

const light = matchMedia('(prefers-color-scheme: light)');
let chosen = 'dark';

/** The theme a setting resolves to now. */
export function resolveTheme(setting: string): Theme {
  return setting === 'daylight' || (setting === 'system' && light.matches) ? 'daylight' : 'dark';
}

/** Applies the Theme setting to the page, and follows the system while the setting says so. The setting is
 * also kept in this browser, so the next start opens in it before the settings arrive (public/theme.js). */
export function applyTheme(setting: string) {
  chosen = setting;
  render();
  try {
    recoveryStorage.setItem('kanava-theme', setting);
  } catch {
    /* The next start opens dark until the settings arrive. */
  }
}

function render() {
  const root = document.documentElement,
    theme = resolveTheme(chosen),
    changed = root.dataset.theme !== theme;
  root.dataset.theme = theme;
  // An installed window's title bar takes the page's colour, which the palette may also have changed.
  const color = hex(getComputedStyle(root).backgroundColor);
  document.querySelector<HTMLMetaElement>('meta[name=theme-color]')?.setAttribute('content', color);
  try {
    recoveryStorage.setItem('kanava-theme-color', color);
  } catch {
    /* theme.js falls back to the manifest's colour. */
  }
  if (changed) document.dispatchEvent(new Event('kanava:theme'));
}
light.addEventListener('change', () => {
  if (chosen === 'system') render();
});

/** A computed colour as #rrggbb, which every browser accepts for theme-color. */
function hex(color: string) {
  const context = document.createElement('canvas').getContext('2d');
  if (!context) return color;
  context.fillStyle = color;
  context.fillRect(0, 0, 1, 1);
  const [r, g, b] = context.getImageData(0, 0, 1, 1).data;
  return '#' + [r, g, b].map(value => value.toString(16).padStart(2, '0')).join('');
}
