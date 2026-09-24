import {button} from './client';

type Tool = 'boundaries' | 'alignment' | 'ready' | 'annotations' | 'versions' | 'style';
const paths: Record<Tool, string[]> = {
  versions: ['M3 11a9 9 0 1 1 3 8M3 5v6h6M12 7v6l4 2'],
  annotations: ['M4 4h16v13H9l-5 4V4Z','M8 8h8M8 12h5'],
  boundaries: ['M4 7h4M4 12h4M4 17h4M16 7h4M16 12h4M16 17h4', 'M12 5v14'],
  alignment: ['M4 7h4M16 7h4M4 17h4M16 17h4', 'M8 7c5 0 3 10 8 10M8 17c5 0 3-10 8-10'],
  ready: ['M20.5 12a8.5 8.5 0 1 1-17 0 8.5 8.5 0 0 1 17 0', 'm8 12 2.6 2.7L16 9'],
  style: ['M11 4h7M15 4v16M11 4v16', 'M11 4a4 4 0 0 0 0 8'],
};
const classes: Record<Tool, string> = {ready: 'ready-action', boundaries: 'source-word-action', annotations: 'annotation-action', versions: 'version-action', alignment: 'alignment-action', style: 'style-action'};
export function pairTool(tool: Tool, label: string, action: () => void | Promise<void>) {
  const control = button('', action, `quiet icon-control pair-tool ${classes[tool]}`);
  control.dataset.tool = tool; control.setAttribute('aria-label', label);
  control.dataset.tooltip = label; control.setAttribute('aria-pressed', 'false');
  const svg = document.createElementNS('http://www.w3.org/2000/svg', 'svg');
  for (const [name, value] of Object.entries({viewBox: '0 0 24 24', fill: 'none', stroke: 'currentColor', 'stroke-width': '1.5', 'stroke-linecap': 'round', 'stroke-linejoin': 'round', 'aria-hidden': 'true', focusable: 'false'})) svg.setAttribute(name, value);
  paths[tool].forEach((d, index) => {const path = document.createElementNS(svg.namespaceURI, 'path'); path.setAttribute('d', d); if (index === 1) path.classList.add('tool-detail'); svg.append(path);});
  control.append(svg);
  // Mouse actions retain the exact text selection. The passage's text is its only tab
  // stop: Ctrl/⌘+Alt+P reaches the tools, and the toolbar's arrow keys move between them.
  control.tabIndex = -1; control.addEventListener('mousedown', event => {if (event.button === 0) event.preventDefault();});
  return control;
}
/** Toolbar keys: ← → Home End move between tools; Esc returns to the passage text. */
export function toolbarKey(event: KeyboardEvent, tools: HTMLElement, text: HTMLElement) {
  const items = [...tools.querySelectorAll<HTMLButtonElement>('button:not(:disabled)')], at = items.indexOf(document.activeElement as HTMLButtonElement);
  if (at < 0 || event.altKey || event.ctrlKey || event.metaKey) return;
  if (event.key === 'Escape') { event.preventDefault(); event.stopPropagation(); text.focus({preventScroll: true}); return; }
  const next = event.key === 'ArrowRight' ? (at + 1) % items.length : event.key === 'ArrowLeft' ? (at - 1 + items.length) % items.length : event.key === 'Home' ? 0 : event.key === 'End' ? items.length - 1 : -1;
  if (next >= 0) { event.preventDefault(); items[next].focus(); }
}
export function toolState(control: Element | null, pressed: boolean, tooltip?: string) {
  if (!control) return;
  control.setAttribute('aria-pressed', String(pressed));
  if (control.hasAttribute('aria-expanded')) control.setAttribute('aria-expanded', String(pressed));
  if (tooltip) (control as HTMLElement).dataset.tooltip = tooltip;
}
export function readyState(control: Element | null, ready: boolean) {
  toolState(control, ready, ready ? 'Reopen review' : 'Mark Ready');
  control?.setAttribute('aria-label', ready ? 'Reopen review' : 'Mark Ready');
}
