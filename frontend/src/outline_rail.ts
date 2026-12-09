import {button, el, report, select} from './client';
import {changedInstructions, count} from './labels';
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
  /** Hides or shows the rail: a column collapses to its strip, and a strip opens or closes over the text. */
  toggle(): void;
  /** Whether passages can be reviewed again under the current instructions: Auto-review is on (weak spots T6). */
  canReviewAgain(): boolean;
  /** Reviews the edition's passages again under its current instructions. */
  reviewAgain(): Promise<void>;
}
/** The passages whose latest review was made under earlier instructions, and what changed since (weak spots T6). */
export interface Earlier {
  count: number;
  changes: readonly string[];
}
export interface ReaderControls {
  layout: Layout;
  layouts: Record<Layout, string>;
  setLayout(layout: Layout): void;
  review: boolean;
  setReview(shown: boolean): void;
}

const level = (item: Item) => Number(item.formatting[1]) || 1;
const has = (item: Item, status: string) => !!item.statuses?.includes(status);

export class OutlineRail {
  readonly node = el('aside', 'outline-rail');
  private readonly headings = el('nav', 'rail-headings');
  private readonly map = el('canvas', 'rail-map');
  private readonly nav = el('div', 'rail-nav');
  private readonly where = el('p', 'rail-position');
  private readonly findings = el('button', 'quiet rail-findings');
  private readonly ready = el('p', 'rail-ready');
  /** Passages reviewed under earlier instructions, said once for the edition rather than on each passage (T6). */
  private readonly earlier = el('div', 'rail-earlier');
  private reviewedBefore: Earlier = {count: 0, changes: []};
  private readonly reader = el('div', 'rail-reader');
  private readonly toggle: HTMLButtonElement;
  private readonly previous: HTMLButtonElement;
  private readonly next: HTMLButtonElement;
  private items: Item[] = [];
  private indices = new Map<number, number>();
  private total = 0;
  private frame = 0;
  private pending = 0;
  private target: number | null = null;
  private marked: HTMLElement | null = null;
  constructor(private readonly host: RailHost) {
    this.node.setAttribute('aria-label', 'Contents');
    this.node.dataset.open = 'false';
    // Its name stays Contents and aria-expanded says whether the rail shows; the tooltip says what a press will do.
    this.toggle = iconButton('sidebar', 'Contents', () => this.host.toggle());
    this.toggle.classList.add('rail-toggle');
    this.toggle.removeAttribute('title');
    const head = el('header', 'rail-header');
    head.append(el('h2', 'rail-label', 'Contents'), this.toggle);
    this.headings.setAttribute('aria-label', 'Headings');
    this.map.tabIndex = 0;
    this.map.setAttribute('role', 'slider');
    this.map.setAttribute('aria-label', 'Position in the text');
    this.map.setAttribute('aria-valuemin', '1');
    this.map.addEventListener('click', event => {
      const id = this.at(event.offsetY);
      if (id !== null) void this.host.go(id);
    });
    this.map.addEventListener('keydown', event => this.key(event));
    this.findings.type = 'button';
    this.findings.addEventListener('click', () => void this.host.finding(1));
    const steps = el('div', 'rail-steps');
    this.previous = iconButton('previous', 'Previous unresolved', async () => {
      await this.host.unresolved(-1);
    });
    this.next = iconButton('next', 'Next unresolved', async () => {
      await this.host.unresolved(1);
    });
    steps.append(this.previous, this.next);
    const legend = el('div', 'rail-legend');
    legend.append(this.where, this.findings, this.ready, this.earlier, steps);
    // The map and its legend side by side, under the headings.
    this.nav.hidden = true;
    this.nav.append(this.map, legend);
    const body = el('div', 'rail-body');
    body.append(this.headings, this.nav, this.reader);
    this.node.append(head, body);
    this.node.addEventListener('keydown', event => {
      if (event.key === 'Escape' && this.node.dataset.open === 'true') {
        event.preventDefault();
        event.stopPropagation();
        this.open(false);
        this.toggle.focus();
      }
    });
    new ResizeObserver(() => this.draw()).observe(this.map);
    // The map is drawn in the theme's colours; the toggle names what it will do wherever the layout puts the rail.
    document.addEventListener('kanava:theme', () => this.update());
    document.addEventListener('kanava:pane-layout', () => this.label());
    this.label();
  }
  /** Ties the rail's controls to their commands, so their tooltips and assistive technology give the keys. */
  bind(bind: (control: HTMLElement, id: string) => unknown) {
    bind(this.toggle, 'contents.toggle');
    bind(this.findings, 'finding.next');
    bind(this.previous, 'unresolved.previous');
    bind(this.next, 'unresolved.next');
  }
  /** Every passage of the text, whatever the find shows, with its statuses, and those reviewed under earlier instructions. */
  set(items: readonly Item[], total: number, earlier: Earlier = this.reviewedBefore) {
    this.reviewedBefore = earlier;
    this.items = [...items];
    this.total = total;
    this.indices = new Map(this.items.map((item, index) => [item.segment_id, index]));
    this.nav.hidden = !total;
    this.map.setAttribute('aria-valuemax', String(Math.max(1, total)));
    const findings = this.items.filter(item => has(item, 'ai_findings')).length,
      ready = this.items.filter(item => has(item, 'ready')).length;
    this.findings.replaceChildren(
      el('span', 'rail-mark', '◆'),
      count(findings, 'passage with findings', 'passages with findings')
    );
    this.findings.hidden = !findings;
    this.findings.dataset.tooltip = 'Next passage with findings';
    this.findings.setAttribute(
      'aria-label',
      `${findings} ${findings === 1 ? 'passage' : 'passages'} with findings · go to the next`
    );
    this.ready.replaceChildren(el('span', 'rail-mark', '✓'), `${ready} Ready`);
    this.renderEarlier();
    this.headings.replaceChildren(
      ...this.items
        .flatMap(item => [
          ...(item.source_content?.heading ? [{item, text: item.source_content.heading, rank: 1}] : []),
          ...(item.heading ? [{item, text: item.heading, rank: level(item)}] : [])
        ])
        .map(({item, text, rank}) => {
          const control = el('button', 'quiet rail-heading', text);
          control.type = 'button';
          control.dataset.passage = String(item.segment_id);
          control.dataset.level = String(rank);
          if (item.source_content)
            control.title = `${item.source_content.external_pair_id} · ${item.source_content.role}`;
          control.addEventListener('click', () => void this.host.go(item.segment_id));
          return control;
        })
    );
    this.headings.hidden = !this.headings.childElementCount;
    this.marked = null;
    this.update();
  }
  /** What changed in the instructions, once for the edition, with the way to review those passages again (T6). */
  private renderEarlier() {
    const {count: earlier, changes} = this.reviewedBefore;
    this.earlier.hidden = !earlier;
    if (!earlier) {
      this.earlier.replaceChildren();
      return;
    }
    const line = el(
      'p',
      'rail-earlier-text',
      `${count(earlier, 'passage', 'passages')} reviewed under earlier instructions`
    );
    line.dataset.tooltip = `Reviewed before ${changedInstructions(changes)} changed.`;
    if (!this.host.canReviewAgain()) {
      line.dataset.tooltip += ' Auto-review is off, so they are not reviewed again.';
      this.earlier.replaceChildren(line);
      return;
    }
    const again = button(
      'Review again',
      async () => {
        again.disabled = true;
        try {
          await this.host.reviewAgain();
        } catch (error) {
          report(error);
        } finally {
          again.disabled = false;
        }
      },
      'quiet rail-earlier-action'
    );
    again.dataset.tooltip = `Review these passages under the current instructions. Those already reviewed under them keep their review.`;
    this.earlier.replaceChildren(line, again);
  }
  /** A passage's statuses changed, such as a Ready decision; the map and counts follow at once. */
  patch(id: number, statuses: string[]) {
    const index = this.indices.get(id);
    if (index === undefined) return;
    this.items[index] = {...this.items[index], statuses};
    this.set(this.items, this.total);
  }
  /** The reading layout and whether review state shows, in Read mode; nothing in the editor. */
  controls(reader: ReaderControls | null) {
    this.reader.replaceChildren();
    this.reader.hidden = !reader;
    if (!reader) return;
    const layout = select(
      Object.entries(reader.layouts).map(([value, label]) => ({value, label})),
      reader.layout
    );
    layout.setAttribute('aria-label', 'Reading layout');
    // The rail is narrower than the longer layouts' names: the field ends them with an ellipsis and its tooltip gives them whole.
    layout.dataset.tooltip = reader.layouts[reader.layout];
    layout.onchange = () => {
      layout.dataset.tooltip = reader.layouts[layout.value as Layout];
      reader.setLayout(layout.value as Layout);
    };
    const review = el('input');
    review.type = 'checkbox';
    review.checked = reader.review;
    review.onchange = () => reader.setReview(review.checked);
    const label = el('label', 'rail-switch');
    label.append(review, ' Show review state');
    this.reader.append(el('p', 'rail-label', 'Reading'), layout, label);
  }
  /** Opens the rail over the text, where it is a strip; a column is always open. */
  open(open: boolean) {
    this.node.dataset.open = String(open);
    this.label();
    this.draw();
    if (open) this.headings.querySelector<HTMLElement>('[aria-current]')?.scrollIntoView({block: 'nearest'});
  }
  /** Whether the rail is showing: a column always is, a strip only while open. */
  private label() {
    const shown = this.node.parentElement?.dataset.rail === 'column' || this.node.dataset.open === 'true';
    this.toggle.setAttribute('aria-expanded', String(shown));
    this.toggle.dataset.tooltip = shown ? 'Hide contents' : 'Show contents';
  }
  /** Follows the view: called after each render of the text, at most once a frame. */
  update() {
    if (!this.frame)
      this.frame = requestAnimationFrame(() => {
        this.frame = 0;
        this.place();
        this.draw();
      });
  }
  private place() {
    if (!this.total) return;
    const {current} = this.host.place(),
      id = this.target ?? current;
    this.where.textContent = id ? `${id} / ${this.total}` : `${this.total} passages`;
    this.where.setAttribute('aria-label', id ? `Passage ${id} of ${this.total}` : `${this.total} passages`);
    this.map.setAttribute('aria-valuenow', String(id ?? 1));
    this.map.setAttribute('aria-valuetext', id ? `Passage ${id} of ${this.total}` : 'Start of the text');
    // The section you are in: the last heading at or before the current passage.
    let section: HTMLElement | null = null;
    for (const node of this.headings.children as HTMLCollectionOf<HTMLElement>) {
      if (id !== null && Number(node.dataset.passage) <= id) section = node;
      else break;
    }
    if (section !== this.marked) {
      this.marked?.removeAttribute('aria-current');
      section?.setAttribute('aria-current', 'location');
      this.marked = section;
      if (section && this.node.checkVisibility()) section.scrollIntoView({block: 'nearest'});
    }
  }
  /** The passage at a height of the map. */
  private at(y: number) {
    const count = this.items.length,
      height = this.map.clientHeight;
    if (!count || !height) return null;
    return this.items[Math.min(count - 1, Math.max(0, Math.floor((y / height) * count)))].segment_id;
  }
  private key(event: KeyboardEvent) {
    const step = {ArrowDown: 1, ArrowRight: 1, ArrowUp: -1, ArrowLeft: -1, PageDown: 10, PageUp: -10}[
      event.key
    ];
    const count = this.items.length;
    if (!count) return;
    const from = this.indices.get(this.target ?? this.host.place().current ?? this.items[0].segment_id) ?? 0;
    let index: number | null =
      step !== undefined ? from + step : event.key === 'Home' ? 0 : event.key === 'End' ? count - 1 : null;
    if (event.key === 'Enter' && this.target !== null) {
      event.preventDefault();
      clearTimeout(this.pending);
      const id = this.target;
      this.target = null;
      void this.host.go(id);
      return;
    }
    if (index === null) return;
    event.preventDefault();
    index = Math.min(count - 1, Math.max(0, index));
    this.target = this.items[index].segment_id;
    this.update();
    // Arrow presses settle into one jump, so Back returns past them in one step.
    clearTimeout(this.pending);
    this.pending = window.setTimeout(() => {
      const id = this.target;
      this.target = null;
      if (id !== null) void this.host.go(id);
    }, 450);
  }
  private color(name: string) {
    const probe = el('span');
    probe.style.color = `var(${name})`;
    this.node.append(probe);
    const value = getComputedStyle(probe).color;
    probe.remove();
    return value;
  }
  private draw() {
    const canvas = this.map,
      width = canvas.clientWidth,
      height = canvas.clientHeight,
      count = this.items.length;
    if (!width || !height) return;
    const ratio = devicePixelRatio || 1;
    if (canvas.width !== Math.round(width * ratio) || canvas.height !== Math.round(height * ratio)) {
      canvas.width = Math.round(width * ratio);
      canvas.height = Math.round(height * ratio);
    }
    const context = canvas.getContext('2d');
    if (!context) return;
    context.setTransform(ratio, 0, 0, ratio, 0, 0);
    context.clearRect(0, 0, width, height);
    const colors = {
      muted: this.color('--muted'),
      ready: this.color('--ink'),
      accent: this.color('--accent-text')
    };
    if (!count) return;
    // A miniature of the text, not a scrollbar: each passage a line as long as the passage (headings full and a little
    // stronger), bright once Ready and quieter the more work remains, a gold tick beside passages with findings, the
    // passages in view bracketed at the left edge where the map is wide enough, and the current passage a gold line across it.
    const bracket = width >= 12,
      lane = bracket ? 3 : 0,
      dash = Math.max(2, Math.round((width - lane) * 0.6));
    const tickAt = lane + dash + 1,
      tick = Math.max(1, width - tickAt - (bracket ? 1 : 0));
    const rank = (item: Item) =>
      has(item, 'untranslated')
        ? 3
        : has(item, 'draft') || has(item, 'alignment')
          ? 2
          : has(item, 'ready')
            ? 0
            : 1;
    const fill = [colors.ready, colors.muted, colors.muted, colors.muted],
      alpha = [0.9, 0.6, 0.35, 0.18],
      slot = height / count;
    if (slot >= 3) {
      // Line lengths follow the passages' lengths, square-rooted so a short line stays visible; the longest tenth fill the lane.
      const length = (item: Item) => item.source_length || item.target_length || 0,
        sorted = this.items
          .map(length)
          .filter(Boolean)
          .sort((a, b) => a - b);
      const full = sorted.length ? sorted[Math.min(sorted.length - 1, Math.floor(sorted.length * 0.9))] : 1,
        h = Math.max(1, Math.min(2, Math.round(slot * 0.4)));
      this.items.forEach((item, index) => {
        const heading = item.formatting.startsWith('h'),
          high = heading ? h + 1 : h,
          top = Math.round(index * slot + (slot - high) / 2),
          r = rank(item);
        const span = heading
          ? dash
          : Math.max(2, Math.round(dash * Math.min(1, Math.sqrt((length(item) || full) / full))));
        context.globalAlpha = heading ? Math.min(1, alpha[r] + 0.2) : alpha[r];
        context.fillStyle = fill[r];
        context.fillRect(lane, top, span, high);
        if (has(item, 'ai_findings')) {
          context.globalAlpha = 1;
          context.fillStyle = colors.accent;
          context.fillRect(tickAt, top, tick, high);
        }
      });
    } else {
      // Too many passages to part: each pixel row shows the passage there that most needs attention.
      const rows = Math.max(1, Math.round(height)),
        worst = new Array<number>(rows).fill(-1),
        notch = new Array<boolean>(rows).fill(false);
      this.items.forEach((item, index) => {
        const from = Math.floor((index / count) * rows),
          to = Math.max(from + 1, Math.floor(((index + 1) / count) * rows));
        for (let row = from; row < to && row < rows; row++) {
          worst[row] = Math.max(worst[row], rank(item));
          if (has(item, 'ai_findings')) notch[row] = true;
        }
      });
      for (let row = 0; row < rows; row++) {
        if (worst[row] < 0) continue;
        context.globalAlpha = alpha[worst[row]];
        context.fillStyle = fill[worst[row]];
        context.fillRect(lane, row, dash, 1);
        if (notch[row]) {
          context.globalAlpha = 1;
          context.fillStyle = colors.accent;
          context.fillRect(tickAt, row, tick, 1);
        }
      }
    }
    context.globalAlpha = 1;
    const {current, first, last} = this.host.place(),
      y = (id: number, end = false) => {
        const index = this.indices.get(id);
        return index === undefined ? null : ((index + (end ? 1 : 0)) / count) * height;
      };
    const top = first !== null ? y(first) : null,
      bottom = last !== null ? y(last, true) : null;
    if (bracket && top !== null && bottom !== null) {
      const from = Math.max(0, Math.floor(top)),
        to = Math.min(height, Math.max(from + 4, Math.ceil(bottom)));
      context.fillStyle = colors.muted;
      context.fillRect(0, from, 1, to - from);
      context.fillRect(0, from, 2, 1);
      context.fillRect(0, to - 1, 2, 1);
    }
    const mark = this.target ?? current,
      at = mark !== null ? y(mark) : null;
    if (at !== null) {
      context.fillStyle = colors.accent;
      context.fillRect(0, Math.max(0, Math.min(height - 2, Math.round(at + slot / 2 - 1))), width, 2);
    }
  }
  dispose() {
    cancelAnimationFrame(this.frame);
    clearTimeout(this.pending);
  }
}
