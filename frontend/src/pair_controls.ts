import {button} from './client';
import {drawIcon, type NavigationIcon} from './navigation_icons';

type Tool = 'split' | 'merge' | 'boundaries' | 'words' | 'ready' | 'annotations' | 'versions' | 'style';
// The passage tools draw from the one icon set (navigation_icons.ts): versions are its history, annotations its notes
// and Words its research, a page under a lens.
const icons: Record<Tool, NavigationIcon> = {
  split: 'split',
  merge: 'merge',
  versions: 'history',
  annotations: 'notes',
  boundaries: 'boundaries',
  words: 'research',
  ready: 'ready',
  style: 'style'
};
const classes: Record<Tool, string> = {
  split: 'split-action',
  merge: 'merge-action',
  ready: 'ready-action',
  boundaries: 'source-word-action',
  annotations: 'annotation-action',
  versions: 'version-action',
  words: 'words-action',
  style: 'style-action'
};
export function pairTool(tool: Tool, label: string, action: () => void | Promise<void>) {
  const control = button('', action, `quiet icon-control pair-tool ${classes[tool]}`);
  control.dataset.tool = tool;
  control.setAttribute('aria-label', label);
  control.dataset.tooltip = label;
  control.setAttribute('aria-pressed', 'false');
  control.append(drawIcon(icons[tool]));
  // Mouse actions retain the exact text selection. The passage's text is its only tab
  // stop: Ctrl/⌘+Alt+P reaches the tools, and the toolbar's arrow keys move between them.
  control.tabIndex = -1;
  control.addEventListener('mousedown', event => {
    if (event.button === 0) event.preventDefault();
  });
  return control;
}
/** Toolbar keys: ← → Home End move between tools; Esc returns to the passage text. */
export function toolbarKey(event: KeyboardEvent, tools: HTMLElement, text: HTMLElement) {
  const items = [...tools.querySelectorAll<HTMLButtonElement>('button:not(:disabled)')],
    at = items.indexOf(document.activeElement as HTMLButtonElement);
  if (at < 0 || event.altKey || event.ctrlKey || event.metaKey) return;
  if (event.key === 'Escape') {
    event.preventDefault();
    event.stopPropagation();
    text.focus({preventScroll: true});
    return;
  }
  const next =
    event.key === 'ArrowRight'
      ? (at + 1) % items.length
      : event.key === 'ArrowLeft'
        ? (at - 1 + items.length) % items.length
        : event.key === 'Home'
          ? 0
          : event.key === 'End'
            ? items.length - 1
            : -1;
  if (next >= 0) {
    event.preventDefault();
    items[next].focus();
  }
}
/** Split and Merge act at once and hold no state. One that can't act here stays in its place and says why. */
export function toolReason(control: Element | null, label: string, reason = '') {
  if (!(control instanceof HTMLElement)) return;
  control.removeAttribute('aria-pressed');
  control.setAttribute('aria-label', label);
  control.setAttribute('aria-disabled', String(!!reason));
  control.dataset.tooltip = reason || label;
}
export function toolState(control: Element | null, pressed: boolean, tooltip?: string) {
  if (!control) return;
  control.setAttribute('aria-pressed', String(pressed));
  if (control.hasAttribute('aria-expanded')) control.setAttribute('aria-expanded', String(pressed));
  if (tooltip) (control as HTMLElement).dataset.tooltip = tooltip;
}
/** The row's Ready ring is status only (weak spots T4): it says whether the passage is Ready and opens its Options tab,
 * where Mark Ready and Reopen review are. R and ⌘⌥↵ still mark Ready from the row. */
export function readyState(control: Element | null, ready: boolean) {
  if (!(control instanceof HTMLElement)) return;
  const label = ready ? 'Ready' : 'Not Ready';
  control.removeAttribute('aria-pressed');
  control.dataset.ready = String(ready);
  control.setAttribute('aria-label', label);
  control.dataset.tooltip = `${label} · Options`;
}
