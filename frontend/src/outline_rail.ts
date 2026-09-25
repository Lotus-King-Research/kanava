import {el, select} from './client';
import {iconButton} from './navigation_icons';
import type {Item, Layout} from './viewport';

/** The outline rail (C5): the text's headings, a map of every passage coloured by its state, and where
 * you are. It replaces the Navigate passages popover: going to a passage by number is ⌘P, the reading
 * layout is a control here in Read mode, and the text stays current without a Refresh button.
 *
 * Where the window has room for the rail beside the text's full measure (and the inspector beside it),
 * the rail is a column. Otherwise it is a slim strip in the text area's margin, which opens over the
 * text; either way no line of the text re-wraps because of it. */
export interface RailHost {
  /** Goes to a passage, as a jump that Back returns from. */
  go(id: number): unknown;
  unresolved(direction: number): unknown;
  finding(direction: number): unknown;
  /** The current passage, and the first and last in view. */
  place(): {current: number | null; first: number | null; last: number | null};
}
export interface ReaderControls {layout: Layout; layouts: Record<Layout, string>; setLayout(layout: Layout): void; review: boolean; setReview(shown: boolean): void}

const level = (item: Item) => Number(item.formatting[1]) || 1;
const has = (item: Item, status: string) => !!item.statuses?.includes(status);

export class OutlineRail {
  readonly node = el('aside', 'outline-rail');
  private readonly headings = el('nav', 'rail-headings');
  private readonly map = el('canvas', 'rail-map');
  private readonly where = el('p', 'rail-position');
  private readonly findings = el('button', 'quiet rail-findings');
  private readonly ready = el('p', 'rail-ready');
  private readonly reader = el('div', 'rail-reader');
  private readonly toggle: HTMLButtonElement; private readonly previous: HTMLButtonElement; private readonly next: HTMLButtonElement;
  private items: Item[] = []; private indices = new Map<number, number>(); private total = 0;
  private frame = 0; private pending = 0; private target: number | null = null; private marked: HTMLElement | null = null;
  constructor(private readonly host: RailHost) {
    this.node.setAttribute('aria-label', 'Outline'); this.node.dataset.open = 'false';
    this.toggle = iconButton('navigate', 'Contents', () => this.open(this.node.dataset.open !== 'true')); this.toggle.classList.add('rail-toggle'); this.toggle.setAttribute('aria-expanded', 'false');
    const head = el('header', 'rail-header'); head.append(el('h2', 'rail-label', 'Contents'), this.toggle);
    this.headings.setAttribute('aria-label', 'Headings');
    this.map.tabIndex = 0; this.map.setAttribute('role', 'slider'); this.map.setAttribute('aria-label', 'Position in the text'); this.map.setAttribute('aria-valuemin', '1');
    this.map.addEventListener('click', event => { const id = this.at(event.offsetY); if (id !== null) void this.host.go(id); });
    this.map.addEventListener('keydown', event => this.key(event));
    this.findings.type = 'button'; this.findings.addEventListener('click', () => void this.host.finding(1));
    const steps = el('div', 'rail-steps');
    this.previous = iconButton('previous', 'Previous unresolved', async () => { await this.host.unresolved(-1); }); this.next = iconButton('next', 'Next unresolved', async () => { await this.host.unresolved(1); });
    steps.append(this.previous, this.next);
    const legend = el('div', 'rail-legend'); legend.append(this.where, this.findings, this.ready, steps);
    // The map and its legend side by side, under the headings.
    const nav = el('div', 'rail-nav'); nav.append(this.map, legend);
    const body = el('div', 'rail-body'); body.append(this.headings, nav, this.reader);
    this.node.append(head, body);
    this.node.addEventListener('keydown', event => { if (event.key === 'Escape' && this.node.dataset.open === 'true') { event.preventDefault(); event.stopPropagation(); this.open(false); this.toggle.focus(); } });
    new ResizeObserver(() => this.draw()).observe(this.map);
    // The map is drawn in the theme's colours.
    document.addEventListener('kanava:theme', () => this.update());
  }
  /** Ties the rail's controls to their commands, so their tooltips and assistive technology give the keys. */
  bind(bind: (control: HTMLElement, id: string) => unknown) {
    bind(this.toggle, 'navigate'); bind(this.findings, 'finding.next'); bind(this.previous, 'unresolved.previous'); bind(this.next, 'unresolved.next');
  }
  /** Every passage of the text, whatever the find shows, with its statuses. */
  set(items: readonly Item[], total: number) {
    this.items = [...items]; this.total = total; this.indices = new Map(this.items.map((item, index) => [item.segment_id, index]));
    this.map.setAttribute('aria-valuemax', String(Math.max(1, total)));
    const findings = this.items.filter(item => has(item, 'ai_findings')).length, ready = this.items.filter(item => has(item, 'ready')).length;
    this.findings.replaceChildren(el('span', 'rail-mark', '◆'), `${findings} ${findings === 1 ? 'finding' : 'findings'}`); this.findings.hidden = !findings;
    this.findings.dataset.tooltip = 'Next passage with findings'; this.findings.setAttribute('aria-label', `${findings} ${findings === 1 ? 'passage' : 'passages'} with findings · go to the next`);
    this.ready.replaceChildren(el('span', 'rail-mark', '✓'), `${ready} Ready`);
    this.headings.replaceChildren(...this.items.filter(item => item.heading).map(item => {
      const control = el('button', 'quiet rail-heading', item.heading); control.type = 'button'; control.dataset.passage = String(item.segment_id); control.dataset.level = String(level(item));
      control.addEventListener('click', () => void this.host.go(item.segment_id)); return control;
    }));
    this.headings.hidden = !this.headings.childElementCount; this.marked = null; this.update();
  }
  /** A passage's statuses changed, such as a Ready decision; the map and counts follow at once. */
  patch(id: number, statuses: string[]) { const index = this.indices.get(id); if (index === undefined) return; this.items[index] = {...this.items[index], statuses}; this.set(this.items, this.total); }
  /** The reading layout and whether review state shows, in Read mode; nothing in the editor. */
  controls(reader: ReaderControls | null) {
    this.reader.replaceChildren(); this.reader.hidden = !reader; if (!reader) return;
    const layout = select(Object.entries(reader.layouts).map(([value, label]) => ({value, label})), reader.layout); layout.setAttribute('aria-label', 'Reading layout');
    layout.onchange = () => reader.setLayout(layout.value as Layout);
    const review = el('input'); review.type = 'checkbox'; review.checked = reader.review; review.onchange = () => reader.setReview(review.checked);
    const label = el('label', 'rail-switch'); label.append(review, ' Show review state');
    this.reader.append(el('p', 'rail-label', 'Reading'), layout, label);
  }
  /** Opens the rail over the text, where it is a strip; a column is always open. */
  open(open: boolean) { this.node.dataset.open = String(open); this.toggle.setAttribute('aria-expanded', String(open)); this.draw(); if (open) this.headings.querySelector<HTMLElement>('[aria-current]')?.scrollIntoView({block: 'nearest'}); }
  /** Follows the view: called after each render of the text, at most once a frame. */
  update() { if (!this.frame) this.frame = requestAnimationFrame(() => { this.frame = 0; this.place(); this.draw(); }); }
  private place() {
    const {current} = this.host.place(), id = this.target ?? current;
    this.where.textContent = id ? `${id} / ${this.total}` : `${this.total} passages`; this.where.setAttribute('aria-label', id ? `Passage ${id} of ${this.total}` : `${this.total} passages`);
    this.map.setAttribute('aria-valuenow', String(id ?? 1)); this.map.setAttribute('aria-valuetext', id ? `Passage ${id} of ${this.total}` : 'Start of the text');
    // The section you are in: the last heading at or before the current passage.
    let section: HTMLElement | null = null;
    for (const node of this.headings.children as HTMLCollectionOf<HTMLElement>) { if (id !== null && Number(node.dataset.passage) <= id) section = node; else break; }
    if (section !== this.marked) { this.marked?.removeAttribute('aria-current'); section?.setAttribute('aria-current', 'location'); this.marked = section; if (section && this.node.checkVisibility()) section.scrollIntoView({block: 'nearest'}); }
  }
  /** The passage at a height of the map. */
  private at(y: number) { const count = this.items.length, height = this.map.clientHeight; if (!count || !height) return null; return this.items[Math.min(count - 1, Math.max(0, Math.floor(y / height * count)))].segment_id; }
  private key(event: KeyboardEvent) {
    const step = {ArrowDown: 1, ArrowRight: 1, ArrowUp: -1, ArrowLeft: -1, PageDown: 10, PageUp: -10}[event.key];
    const count = this.items.length; if (!count) return;
    const from = this.indices.get(this.target ?? this.host.place().current ?? this.items[0].segment_id) ?? 0;
    let index: number | null = step !== undefined ? from + step : event.key === 'Home' ? 0 : event.key === 'End' ? count - 1 : null;
    if (event.key === 'Enter' && this.target !== null) { event.preventDefault(); clearTimeout(this.pending); const id = this.target; this.target = null; void this.host.go(id); return; }
    if (index === null) return;
    event.preventDefault(); index = Math.min(count - 1, Math.max(0, index)); this.target = this.items[index].segment_id; this.update();
    // Arrow presses settle into one jump, so Back returns past them in one step.
    clearTimeout(this.pending); this.pending = window.setTimeout(() => { const id = this.target; this.target = null; if (id !== null) void this.host.go(id); }, 450);
  }
  private color(name: string) { const probe = el('span'); probe.style.color = `var(${name})`; this.node.append(probe); const value = getComputedStyle(probe).color; probe.remove(); return value; }
  private draw() {
    const canvas = this.map, width = canvas.clientWidth, height = canvas.clientHeight, count = this.items.length;
    if (!width || !height) return;
    const ratio = devicePixelRatio || 1; if (canvas.width !== Math.round(width * ratio) || canvas.height !== Math.round(height * ratio)) { canvas.width = Math.round(width * ratio); canvas.height = Math.round(height * ratio); }
    const context = canvas.getContext('2d'); if (!context) return;
    context.setTransform(ratio, 0, 0, ratio, 0, 0); context.clearRect(0, 0, width, height);
    const colors = {track: this.color('--band'), faint: this.color('--hairline'), muted: this.color('--muted'), ready: this.color('--ink'), accent: this.color('--accent-text')};
    context.fillStyle = colors.track; context.fillRect(0, 0, width, height);
    if (!count) return;
    // Each row of the map shows the passage there that most needs attention.
    const rows = Math.max(1, Math.round(height)), worst = new Array<number>(rows).fill(-1), notch = new Array<boolean>(rows).fill(false);
    const rank = (item: Item) => has(item, 'untranslated') ? 3 : has(item, 'draft') || has(item, 'alignment') ? 2 : has(item, 'ready') ? 0 : 1;
    this.items.forEach((item, index) => {
      const from = Math.floor(index / count * rows), to = Math.max(from + 1, Math.floor((index + 1) / count * rows));
      for (let row = from; row < to && row < rows; row++) { worst[row] = Math.max(worst[row], rank(item)); if (has(item, 'ai_findings')) notch[row] = true; }
    });
    const fill = [colors.ready, colors.muted, colors.muted, colors.faint];
    for (let row = 0; row < rows; row++) {
      if (worst[row] < 0) continue;
      context.globalAlpha = worst[row] === 2 ? .55 : 1; context.fillStyle = fill[worst[row]]; context.fillRect(0, row, width * .6, 1);
      context.globalAlpha = 1; if (notch[row]) { context.fillStyle = colors.accent; context.fillRect(width * .6, row, width * .4, 1); }
    }
    // The passages in view, and the current one.
    const {current, first, last} = this.host.place(), y = (id: number, end = false) => { const index = this.indices.get(id); return index === undefined ? null : (index + (end ? 1 : 0)) / count * height; };
    const top = first !== null ? y(first) : null, bottom = last !== null ? y(last, true) : null;
    if (top !== null && bottom !== null) { context.strokeStyle = colors.ready; context.globalAlpha = .7; context.lineWidth = 1; context.strokeRect(.5, Math.max(.5, top), width - 1, Math.max(3, bottom - top)); context.globalAlpha = 1; }
    const mark = this.target ?? current, at = mark !== null ? y(mark) : null;
    if (at !== null) { context.fillStyle = colors.accent; context.fillRect(0, Math.min(height - 2, at), width, 2); }
  }
  dispose() { cancelAnimationFrame(this.frame); clearTimeout(this.pending); }
}
