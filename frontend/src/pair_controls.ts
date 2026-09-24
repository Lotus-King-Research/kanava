import {button} from './client';

type Tool = 'boundaries' | 'alignment' | 'ready' | 'annotations' | 'versions';
const paths: Record<Tool, string[]> = {
  versions: ['M3 11a9 9 0 1 1 3 8M3 5v6h6M12 7v6l4 2'],
  annotations: ['M4 4h16v13H9l-5 4V4Z','M8 8h8M8 12h5'],
  boundaries: ['M4 7h4M4 12h4M4 17h4M16 7h4M16 12h4M16 17h4', 'M12 5v14'],
  alignment: ['M4 7h4M16 7h4M4 17h4M16 17h4', 'M8 7c5 0 3 10 8 10M8 17c5 0 3-10 8-10'],
  ready: ['M20.5 12a8.5 8.5 0 1 1-17 0 8.5 8.5 0 0 1 17 0', 'm8 12 2.6 2.7L16 9'],
};
export function pairTool(tool: Tool, label: string, action: () => void | Promise<void>) {
  const control = button('', action, `quiet icon-control pair-tool ${tool === 'ready' ? 'ready-action' : tool === 'boundaries' ? 'source-word-action' : tool === 'annotations' ? 'annotation-action' : tool === 'versions' ? 'version-action' : 'alignment-action'}`);
  control.dataset.tool = tool; control.setAttribute('aria-label', label);
  control.dataset.tooltip = label; control.setAttribute('aria-pressed', 'false');
  const svg = document.createElementNS('http://www.w3.org/2000/svg', 'svg');
  for (const [name, value] of Object.entries({viewBox: '0 0 24 24', fill: 'none', stroke: 'currentColor', 'stroke-width': '1.5', 'stroke-linecap': 'round', 'stroke-linejoin': 'round', 'aria-hidden': 'true', focusable: 'false'})) svg.setAttribute(name, value);
  paths[tool].forEach((d, index) => {const path = document.createElementNS(svg.namespaceURI, 'path'); path.setAttribute('d', d); if (index === 1) path.classList.add('tool-detail'); svg.append(path);});
  control.append(svg);
  // Mouse actions retain the exact text selection; Tab still reaches every tool.
  control.addEventListener('mousedown', event => {if (event.button === 0) event.preventDefault();});
  return control;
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
