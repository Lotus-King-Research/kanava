import {button} from './client';
/** Every icon in Kanava (stage 6, S7): one 20-unit grid, drawn inside 2–18 (circles r 7.25 about the centre, squares
 * a little smaller so both read the same size), and one 1.5 px stroke that stays 1.5 px at any rendered size, so a
 * 16 px passage tool and a 20 px bar icon weigh the same. A second path, where there is one, is the icon's detail
 * (the check inside Ready), which the passage tools can quiet. The state glyphs in passage_state.ts share the grid. */
export const paths = {
  reviewer: ['M10 2.75a3.5 3.5 0 1 0 0 7 3.5 3.5 0 0 0 0-7Z', 'M3.5 17.25v-1a6.5 5 0 0 1 13 0v1'],
  translator: ['M10 2.5l1.9 5.6 5.6 1.9-5.6 1.9-1.9 5.6-1.9-5.6-5.6-1.9 5.6-1.9Z'],
  reply: ['M7.5 4 3 8.5 7.5 13', 'M3 8.5h8a6 6 0 0 1 6 6v1.5'],
  send: ['M3 3.25 17.5 10 3 16.75 6 10 3 3.25Z', 'M6 10h11.5'],
  filter: ['M3 5.5h14M5.5 10h9M8 14.5h4'],
  pause: ['M7 4v12M13 4v12'],
  // Voice notes (voice_notes.ts): record, listen, stop.
  mic: ['M10 2.5a3 3 0 0 1 3 3v4a3 3 0 0 1-6 0v-4a3 3 0 0 1 3-3Z', 'M4.5 9.5a5.5 5.5 0 0 0 11 0M10 15v2.5'],
  play: ['M6.5 4.25v11.5L16 10 6.5 4.25Z'],
  stop: ['M5.75 5.75h8.5v8.5h-8.5Z'],
  open: [
    'M10 2.75a7.25 7.25 0 1 0 0 14.5 7.25 7.25 0 0 0 0-14.5Z',
    'M10 8.75a1.25 1.25 0 1 0 0 2.5 1.25 1.25 0 0 0 0-2.5Z'
  ],
  info: ['M10 2.75a7.25 7.25 0 1 0 0 14.5 7.25 7.25 0 0 0 0-14.5Z', 'M10 9.25v4.5M10 6.5h.01'],
  table: ['M2.75 3.75h14.5v12.5H2.75ZM2.75 8h14.5M7.5 8v8.25M12.5 8v8.25'],
  history: ['M3.5 10a7 7 0 1 1 2.05 4.95', 'M3.5 5.75V10h4.25M10.5 6.5v3.75l2.75 1.75'],
  copy: ['M7.25 7.25h9.5v9.5h-9.5Z', 'M12.75 7.25v-4h-9.5v9.5h4'],
  download: ['M10 2.75v10M6 8.75l4 4 4-4', 'M3.25 13.75v3.5h13.5v-3.5'],
  upload: ['M10 12.75v-10M6 6.75l4-4 4 4', 'M3.25 13.75v3.5h13.5v-3.5'],
  refresh: [
    'M16.25 8.25A6.5 6.5 0 0 0 4.9 5.6L3.25 7.25M3.25 3.25v4h4',
    'M3.75 11.75a6.5 6.5 0 0 0 11.35 2.65l1.65-1.65M16.75 16.75v-4h-4'
  ],
  check: ['M4 10.5l4 4 8-9'],
  close: ['M4.5 4.5l11 11M15.5 4.5l-11 11'],
  plus: ['M10 4v12M4 10h12'],
  menu: ['M3 5.5h14M3 10h14M3 14.5h14'],
  editor: ['M3.5 16.5l.75-3.25L13.5 4 16 6.5l-9.25 9.25-3.25.75Z', 'M11.75 5.75l2.5 2.5'],
  research: [
    'M10.5 3.75h-7v12.5h9.5V13',
    'M6 8h2.5M6 11h3',
    'M14 2.75a3 3 0 1 0 0 6 3 3 0 0 0 0-6Zm2.25 5.25 1.5 1.5'
  ],
  notes: ['M3.25 3.75h13.5v10H8l-4.75 3.5V3.75Z', 'M6.5 7.25h7M6.5 10.25h4.5'],
  undo: ['M7 3.5 3 7.5l4 4', 'M3 7.5h8a5 5 0 0 1 0 10H8.5'],
  redo: ['M13 3.5l4 4-4 4', 'M17 7.5H9a5 5 0 0 0 0 10h2.5'],
  bold: ['M6 3.5v13h5.25a3.25 3.25 0 0 0 0-6.5H6h4.5a3.25 3.25 0 0 0 0-6.5H6Z'],
  italic: ['M9 3.5h6M5 16.5h6M12 3.5l-4 13'],
  link: [
    'M8.25 11.75l3.5-3.5',
    'M9.25 6.25l1.5-1.5a3 3 0 0 1 4.25 4.25l-1.5 1.5M10.75 13.75l-1.5 1.5A3 3 0 0 1 5 11l1.5-1.5'
  ],
  previous: ['M5.5 10.5 10 6l4.5 4.5M10 6v11', 'M4.5 3h11'],
  next: ['M5.5 9.5 10 14l4.5-4.5M10 14V3', 'M4.5 17h11'],
  search: ['M8.75 3a5.75 5.75 0 1 0 0 11.5 5.75 5.75 0 0 0 0-11.5Z', 'M13 13l4.25 4.25'],
  navigate: ['M7.5 5h9.5M7.5 10h9.5M7.5 15h9.5', 'M3.5 5h.01M3.5 10h.01M3.5 15h.01'],
  // The contents rail's own toggle: a window with its side panel.
  sidebar: ['M2.75 3.75h14.5v12.5H2.75Z', 'M7.75 3.75v12.5'],
  up: ['M4.5 12.75 10 7.25l5.5 5.5'],
  down: ['M4.5 7.25l5.5 5.5 5.5-5.5'],
  left: ['M12.75 4.5 7.25 10l5.5 5.5'],
  right: ['M7.25 4.5 12.75 10l-5.5 5.5'],
  pin: ['M7.5 2.75h5M8.5 2.75v4.75L5.5 11h9l-3-3.5V2.75', 'M10 11v6.25'],
  // Passage tools: split and merge, a line with the passages parting from it or coming together, word boundaries, Ready
  // and the passage style.
  split: ['M3 10h14', 'M6.75 6.5 10 3.25l3.25 3.25M6.75 13.5 10 16.75l3.25-3.25'],
  merge: ['M3 10h14', 'M6.75 3.25 10 6.5l3.25-3.25M6.75 16.75 10 13.5l3.25 3.25'],
  boundaries: ['M3 6.5h4M3 10h4M3 13.5h4M13 6.5h4M13 10h4M13 13.5h4', 'M10 3.5v13'],
  ready: ['M10 2.75a7.25 7.25 0 1 0 0 14.5 7.25 7.25 0 0 0 0-14.5Z', 'M6.75 10.25 9 12.5l4.25-4.75'],
  style: ['M8.75 3.5h6M12.5 3.5v13M8.75 3.5v13', 'M8.75 3.5a3.25 3.25 0 0 0 0 6.5'],
  // Settings: two sliders, each with its knob.
  settings: [
    'M3.5 6h2.25M9.25 6h7.25M3.5 14h7.25M14.25 14h2.25',
    'M7.5 4.25a1.75 1.75 0 1 0 0 3.5a1.75 1.75 0 1 0 0-3.5ZM12.5 12.25a1.75 1.75 0 1 0 0 3.5a1.75 1.75 0 1 0 0-3.5Z'
  ]
} as const;
export type NavigationIcon = keyof typeof paths;
/** An icon's SVG: the grid, the stroke, and a stroke width kept in screen pixels. */
export function drawIcon(name: NavigationIcon) {
  const svg = document.createElementNS('http://www.w3.org/2000/svg', 'svg');
  for (const [key, value] of Object.entries({
    viewBox: '0 0 20 20',
    fill: 'none',
    stroke: 'currentColor',
    'stroke-width': '1.5',
    'stroke-linecap': 'round',
    'stroke-linejoin': 'round',
    'aria-hidden': 'true',
    focusable: 'false'
  }))
    svg.setAttribute(key, value);
  paths[name].forEach((d, index) => {
    const path = document.createElementNS(svg.namespaceURI, 'path');
    path.setAttribute('d', d);
    path.setAttribute('vector-effect', 'non-scaling-stroke');
    if (index === 1) path.classList.add('icon-detail');
    svg.append(path);
  });
  return svg;
}
export function setIcon(control: HTMLElement, name: NavigationIcon) {
  control.replaceChildren(drawIcon(name));
}
export function iconButton(name: NavigationIcon, label: string, action: () => void | Promise<void>) {
  const control = button('', action, 'quiet icon-control');
  setIcon(control, name);
  control.setAttribute('aria-label', label);
  control.title = label;
  control.dataset.action = name;
  control.addEventListener('mousedown', event => {
    if (event.button === 0) event.preventDefault();
  });
  return control;
}
