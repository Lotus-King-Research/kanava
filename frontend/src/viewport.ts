import {recoveryStorage} from './account';
import {api, ApiError, button, el, field, input, notify, report, select} from './client';
import {stackedPairs} from './breakpoints';
import {stageLabels, stageOf} from './passage_state';
import {renderText, textOffset, textPoint} from './text';
import {sourceHeader, sourceObject} from './source_content';
import type {Edition, Mark, Row, SourceContent} from './types';

export type Layout = 'target' | 'target_phonetics' | 'target_phonetics_source' | 'source' | 'target_source';
type Side = 'target' | 'source' | 'phonetic';
export type Item = {
  segment_id: number;
  source_length: number;
  target_length: number;
  type: 'verse' | 'prose';
  formatting: string;
  heading: string;
  source_content?: SourceContent;
  list_item_id?: string | null;
  statuses?: string[];
  /** With Find's words, how often they occur in the passage (its Tibetan, then its translation). */
  matches?: number;
  fixed_boundaries?: boolean;
};
type Join = 'first' | 'lead' | 'line' | 'paragraph' | 'break' | 'heading';
// A list's items share an id prefix ("l7-2" is item 2 of list 7); ids without that
// convention all count as one list.
const run = (item: Item) =>
  item.list_item_id
    ? 'list ' + (/-\d+$/.test(item.list_item_id) ? item.list_item_id.replace(/-\d+$/, '') : '')
    : item.type === 'verse'
      ? 'verse'
      : '';
/** How a passage meets the one before it. The lines of a stanza and the items of a list
 * sit close, paragraphs stand apart, and a stanza, a list or a heading opens a break. */
export function join(before: Item | undefined, item: Item): Join {
  if (item.formatting.startsWith('h') || item.source_content?.heading) return 'heading';
  if (!before) return 'first';
  if (before.segment_id !== item.segment_id - 1) return 'break';
  if (before.formatting.startsWith('h')) return 'lead';
  const a = run(before),
    b = run(item);
  return a && a === b && before.formatting === item.formatting ? 'line' : a || b ? 'break' : 'paragraph';
}
export type ViewUnit = {
  row?: Row;
  segment_id: number;
  source_text: string;
  source_content?: SourceContent;
  target_text: string | null;
  target_marks: Mark[];
  phonetic_text: string | null;
  type: string;
  formatting: string;
  ready: boolean;
  draft_ref: string | null;
  diagnostics: {code: string; message: string}[];
};
type Note = {segment_id: number | null; anchor_status: string; data?: {additional_segments?: number[]}};
export type ReadingPosition = {
  text_version_id: string;
  segment_id: number;
  side: Side;
  offset: number;
  inset: number;
  layout: Layout;
};
type PositionState = {position: ReadingPosition | null; version: number};
export type ViewWindow = {text_version_id: string; units: ViewUnit[]; annotations: Note[]; rows?: Row[]};
export type ReadingIndex = {
  text_version_id: string;
  total: number;
  items: Item[];
  counts?: Record<string, number>;
  workspace_position?: PositionState;
  first_window?: ViewWindow | null;
  /** The passages whose latest review was made under earlier instructions, and what changed since (weak spots T6). */
  reviewed_before?: number;
  policy_changes?: string[];
};
export const layouts: Record<Layout, string> = {
  target_source: 'Translation + Tibetan',
  target: 'Translation',
  target_phonetics: 'Translation + phonetics',
  target_phonetics_source: 'Translation + phonetics + Tibetan',
  source: 'Tibetan'
};

function positionKey(libraryId: string, mode: string, path: string) {
  return `kanava-${mode}:${libraryId}:${path}`;
}
function recoveredPosition(key: string): ReadingPosition | null {
  let pending: ReadingPosition | null = null;
  try {
    pending = JSON.parse(recoveryStorage.getItem(key) ?? 'null')?.position ?? null;
  } catch {
    /* Retain an unreadable recovery copy. */
  }
  return pending &&
    Number.isSafeInteger(pending.segment_id) &&
    Number.isSafeInteger(pending.offset) &&
    pending.offset >= 0 &&
    Number.isFinite(pending.inset) &&
    Math.abs(pending.inset) <= 2000 &&
    ['source', 'target', 'phonetic'].includes(pending.side) &&
    Object.hasOwn(layouts, pending.layout)
    ? pending
    : null;
}
function readingIndexUrl(
  edition: Edition,
  view: 'editor' | 'reader',
  query: string,
  scope: string,
  status: string,
  pending: ReadingPosition | null
) {
  const params = new URLSearchParams({query, scope, status, view});
  if (pending?.text_version_id === edition.text_version_id)
    params.set('recovered_segment', String(pending.segment_id));
  return `/editions/${edition.translation_edition_id}/reading-index?${params}`;
}
export function readIndexForOpening(
  edition: Edition,
  libraryId: string,
  view: 'editor' | 'reader',
  query: string,
  scope: string,
  status: string
) {
  const pending = recoveredPosition(
    positionKey(libraryId, view === 'editor' ? 'editing' : 'reading', edition.translation_edition_id)
  );
  const url = readingIndexUrl(edition, view, query, scope, status, pending);
  const read = api<ReadingIndex>(url);
  void read.catch(() => {});
  return {url, read};
}

// Prefix sums retain measured heights without scanning 20,000 rows for every scroll event.
class Heights {
  values: number[];
  private tree: Float64Array;
  constructor(values: number[]) {
    this.values = values;
    this.tree = new Float64Array(values.length + 1);
    values.forEach((value, i) => this.add(i, value));
  }
  private add(index: number, value: number) {
    for (let i = index + 1; i < this.tree.length; i += i & -i) this.tree[i] += value;
  }
  set(index: number, value: number) {
    this.add(index, value - this.values[index]);
    this.values[index] = value;
  }
  sum(end: number) {
    let sum = 0;
    for (let i = end; i > 0; i -= i & -i) sum += this.tree[i];
    return sum;
  }
  at(offset: number) {
    let lo = 0,
      hi = this.values.length;
    while (lo < hi) {
      const mid = (lo + hi) >>> 1;
      if (this.sum(mid + 1) <= offset) lo = mid + 1;
      else hi = mid;
    }
    return Math.min(lo, this.values.length - 1);
  }
}

export interface EditorAdapter {
  dataPath?: string;
  label?: string;
  mount(row: Row, unit: ViewUnit): HTMLElement;
  update(row: Row, unit: ViewUnit): Row;
  retain(id: number): boolean;
  release(id: number): void;
}

export class TextViewport {
  private canvas = el('div', 'reading-canvas');
  private toolbar = el('div', 'reading-toolbar');
  private status = el('span', 'reader-position');
  private notice = el('span', 'reader-recovery');
  private readonly segmentation = el('p', 'muted segmentation-status', 'Checking passage status…');
  private index: ReadingIndex = {text_version_id: '', total: 0, items: []};
  private indices = new Map<number, number>();
  private heights = new Heights([]);
  private joins: Join[] = [];
  private mounted = new Map<number, HTMLElement>();
  private cache = new Map<number, ViewUnit>();
  private notes = new Map<number, Note[]>();
  private loading = new Set<number>();
  private failed = new Set<number>();
  private deferred = new Set<number>();
  get pendingRefresh() {
    return this.deferred.size > 0;
  }
  private layout: Layout = 'target_source';
  private alive = true;
  private frame = 0;
  private saving: Promise<void> | null = null;
  private saveTimer = 0;
  private version = 0;
  private dirty = false;
  private position: ReadingPosition | null = null;
  private retained: ReadingPosition | null = null;
  private arranging = false;
  private expectedScroll = 0;
  private ready = false;
  private width = 0;
  private opening = true;
  private observer = new ResizeObserver(() => this.measure());
  private surfaceObserver = new ResizeObserver(() => {
    if (this.width !== this.canvas.clientWidth) {
      this.width = this.canvas.clientWidth;
      this.reflow();
    }
  });
  private onScroll = () => {
    if (!this.arranging || Math.abs(this.scroll.scrollTop - this.expectedScroll) > 1) {
      this.position = this.capturePosition();
      this.changed();
    }
    this.expectedScroll = this.scroll.scrollTop;
    this.schedule();
  };
  private onSelection = () => this.schedule();
  private savedSelection: Range | null = null;
  private keepSelection = (event: Event) => {
    this.savedSelection = (event as CustomEvent<Range | null>).detail;
    if (this.savedSelection) this.retained = this.capturePosition(undefined, true) ?? this.position;
  };
  private beforeAppearance = () => {
    this.retained = this.capturePosition(undefined, true) ?? this.position;
  };
  private afterAppearance = () => this.reflow();
  private fontsLoaded = () => this.reflow();
  constructor(
    private scroll: HTMLElement,
    private edition: Edition,
    private libraryId: string,
    private inspect: (id: number, pane: string) => Promise<void>,
    private edit: (position: ReadingPosition) => Promise<void>,
    private editor?: EditorAdapter,
    private refreshView?: () => Promise<void>,
    private controls?: HTMLElement
  ) {}
  /** What to show when no passage matches the search or filter; the text's passage count is given. */
  /** What to show when a find or filter leaves no passage: every passage's total, and the counts among passages that match the words. */
  emptyState: ((total: number, counts: Record<string, number>) => HTMLElement) | null = null;
  /** No toolbar of its own: the outline rail shows contents, position and the reading layout (stage 5). */
  bare = false;
  /** Called after each render of the visible window, so the rail can follow the position. */
  onRender: (() => void) | null = null;
  /** The passages this view shows, in order: all of them, or those the find matches. */
  get items(): readonly Item[] {
    return this.index.items;
  }
  get readingLayout() {
    return this.layout;
  }
  /** The first and last passages in view, by segment id. */
  visibleRange(): {first: number; last: number} | null {
    if (!this.ready || !this.index.items.length) return null;
    const top =
      this.scroll.scrollTop - this.contentTop() + this.visibleTop() - this.scroll.getBoundingClientRect().top;
    const first = this.index.items[Math.max(0, this.heights.at(Math.max(0, top)))],
      last = this.index.items[Math.max(0, this.heights.at(Math.max(0, top + this.scroll.clientHeight - 1)))];
    return first && last ? {first: first.segment_id, last: last.segment_id} : null;
  }
  /** Shows the text in another reading layout, keeping the place. */
  setLayout(layout: Layout) {
    if (layout === this.layout || !(layout in layouts)) return;
    this.retained = this.capturePosition();
    this.layout = layout;
    this.canvas.dataset.parts = String(this.parts);
    this.canvas.dataset.layout = layout;
    if (this.position) this.position.layout = this.layout;
    for (const node of this.mounted.values()) this.observer.unobserve(node);
    this.mounted.clear();
    this.deferred.clear();
    this.canvas.replaceChildren();
    this.reflow();
    this.changed();
  }
  get segmentId() {
    return this.position?.segment_id ?? this.index.items[0]?.segment_id ?? 1;
  }
  /** Passages per state among those the search matches (the reading index's counts). */
  get counts() {
    return this.index.counts ?? {};
  }
  /** Passages reviewed under earlier instructions among those the search matches, and what changed since. */
  get reviewedBefore() {
    return {count: this.index.reviewed_before ?? 0, changes: this.index.policy_changes ?? []};
  }
  get count() {
    return this.index.items.length;
  }
  get total() {
    return this.index.total;
  }
  setSegmentationStatus(text: string) {
    if (this.segmentation.textContent !== text) this.segmentation.textContent = text;
  }
  private get mode() {
    return this.editor ? 'editing' : 'reading';
  }
  private get key() {
    return positionKey(
      this.libraryId,
      this.mode,
      this.editor?.dataPath ?? this.edition.translation_edition_id
    );
  }
  private endpoint(part: 'index' | 'window' | 'position') {
    return this.editor?.dataPath
      ? `${this.editor.dataPath}/${part}`
      : `/editions/${this.edition.translation_edition_id}/${part === 'index' ? 'reading' : this.mode}-${part}`;
  }

  contains(id: number) {
    return this.indices.has(id);
  }
  /** With `still`, the page takes the place of one already on screen: its passages are at hand and it stands there. */
  async mount(
    query = '',
    scope = 'all',
    status = 'all',
    opening?: ReturnType<typeof readIndexForOpening>,
    still?: {position: ReadingPosition | null | undefined; windows: ViewWindow[]}
  ) {
    const pending = recoveredPosition(this.key);
    const sourceEditor = !!this.editor?.dataPath;
    const url = sourceEditor
      ? `${this.endpoint('index')}?${new URLSearchParams({query, scope, status})}`
      : readingIndexUrl(this.edition, this.editor ? 'editor' : 'reader', query, scope, status, pending);
    const [index, position] = await Promise.all([
      opening?.url === url ? opening.read : api<ReadingIndex>(url),
      sourceEditor ? api<PositionState>(this.endpoint('position')) : undefined
    ]);
    const state =
      position ?? index.workspace_position ?? (await api<PositionState>(this.endpoint('position')));
    if (!this.alive) return;
    this.index = index;
    this.version = state.version;
    const recovered = pending?.text_version_id === index.text_version_id;
    this.position = still?.position ?? (recovered ? pending : state.position);
    if (this.position?.text_version_id !== index.text_version_id) this.position = null;
    if (this.editor && this.position?.side === 'phonetic')
      this.position = {...this.position, side: 'source', offset: 0};
    this.layout =
      this.position?.layout && this.position.layout in layouts ? this.position.layout : 'target_source';
    this.canvas.dataset.parts = String(this.parts);
    this.canvas.dataset.layout = this.layout;
    this.indices = new Map(index.items.map((item, i) => [item.segment_id, i]));
    const first = index.first_window;
    if (first?.text_version_id === index.text_version_id)
      for (const data of first.units) this.cacheUnit(data, first);
    for (const shown of still?.windows ?? [])
      if (shown.text_version_id === index.text_version_id)
        for (const data of shown.units) this.cacheUnit(data, shown);
    if (this.bare) this.scroll.replaceChildren(this.notice, this.canvas);
    else if (this.controls) {
      this.controls.replaceChildren(this.toolbar);
      this.scroll.replaceChildren(this.notice, this.canvas);
    } else this.scroll.replaceChildren(this.toolbar, this.canvas);
    this.scroll.classList.toggle('reader-view', !this.editor);
    this.scroll.classList.add(this.editor ? 'continuous-editor' : 'continuous-reader');
    this.scroll.dataset.virtualized = 'true';
    const layout = select(
      Object.entries(layouts).map(([value, label]) => ({value, label})),
      this.layout
    );
    layout.onchange = () => this.setLayout(layout.value as Layout);
    const outline = select(
      [
        {value: '', label: 'Contents'},
        ...index.items
          .filter(item => item.heading)
          .map(item => ({
            value: String(item.segment_id),
            label: `${'· '.repeat(Math.max(0, Number(item.formatting[1]) - 1))}${item.heading}`
          }))
      ],
      ''
    );
    outline.setAttribute('aria-label', this.editor ? 'Translate contents' : 'Read contents');
    outline.onchange = () => {
      if (outline.value) void this.navigate(Number(outline.value)).catch(report);
    };
    const passage = input('1');
    passage.type = 'number';
    passage.min = '1';
    passage.max = String(index.total);
    passage.setAttribute('aria-label', 'Go to passage');
    const go = async () => {
      if (!Number.isInteger(passage.valueAsNumber) || !this.contains(passage.valueAsNumber)) {
        notify('That passage is outside the current reading results.');
        return;
      }
      await this.navigate(passage.valueAsNumber);
    };
    passage.addEventListener('keydown', event => {
      if (event.key === 'Enter') go();
    });
    const jump = el('div', 'reading-jump');
    jump.append(passage, button('Go', go, 'quiet'));
    this.status.setAttribute('role', 'status');
    this.notice.setAttribute('role', 'status');
    this.toolbar.append(
      this.editor
        ? el('span', 'eyebrow', this.editor?.label ?? 'Tibetan · ' + this.edition.name)
        : field('Reading layout', layout),
      outline,
      jump,
      this.status
    );
    if (!this.controls && !this.bare) this.toolbar.append(this.notice);
    this.canvas.setAttribute('role', 'document');
    this.canvas.setAttribute('aria-label', `${this.edition.name} · working text`);
    if (!index.items.length) {
      this.segmentation.setAttribute('role', 'status');
      this.canvas.append(
        index.total
          ? (this.emptyState?.(index.total, index.counts ?? {}) ?? el('p', 'muted', 'No matching passages.'))
          : this.segmentation
      );
      if (this.editor && !index.total) {
        const source = await api<{version: {source_text: string}}>(`/sources/${index.text_version_id}`);
        if (!this.alive) return;
        const preview = el('div', 'source-preview');
        preview.append(el('div', 'tibetan', source.version.source_text));
        this.canvas.append(preview);
      }
      return;
    }
    this.ready = true;
    this.width = this.canvas.clientWidth;
    this.rhythm();
    this.heights = new Heights(index.items.map(this.estimator()));
    this.scroll.addEventListener('scroll', this.onScroll, {passive: true});
    document.addEventListener('selectionchange', this.onSelection);
    document.addEventListener('kanava:retain-selection', this.keepSelection);
    document.addEventListener('kanava:before-appearance', this.beforeAppearance);
    document.addEventListener('kanava:after-appearance', this.afterAppearance);
    document.fonts.addEventListener('loadingdone', this.fontsLoaded);
    this.surfaceObserver.observe(this.canvas);
    if (!this.position || !this.indices.has(this.position.segment_id))
      this.position = this.start(index.items[0].segment_id);
    this.place(this.position);
    this.renderWindow();
    await this.ensure(this.position.segment_id);
    this.opening = false;
    this.schedule();
    if (recovered) this.changed();
  }
  // An editor passage starts below the text area's top padding, so the tools above its first line stay in view.
  private start(id: number): ReadingPosition {
    return {
      text_version_id: this.index.text_version_id,
      segment_id: id,
      side: this.editor || this.layout === 'source' ? 'source' : 'target',
      offset: 0,
      inset: this.editor ? parseFloat(getComputedStyle(this.scroll).paddingTop) || 0 : 0,
      layout: this.layout
    };
  }
  private rhythm() {
    const items = this.index.items;
    this.joins = items.map((item, i) => join(items[i - 1], item));
  }
  private estimator() {
    const css = getComputedStyle(this.scroll);
    const values = new Map<string, number>();
    const v = (name: string) => {
      if (!values.has(name)) values.set(name, parseFloat(css.getPropertyValue('--' + name)));
      return values.get(name)!;
    };
    const width = Math.min(this.canvas.clientWidth || 700, v('reader-measure'));
    return (item: Item, i: number) => {
      const ratio = item.formatting.startsWith('h')
        ? v('heading-scale') * v(item.formatting + '-ratio')
        : item.formatting === 'rubric'
          ? v('rubric-scale')
          : 1;
      const lines = (length: number, prefix: string, scale = 1) =>
        Math.max(1, Math.ceil((length * v(prefix + '-size') * scale * 0.48) / Math.max(120, width))) *
        v(prefix + '-size') *
        scale *
        v(prefix + '-leading');
      const quarter = (value: number) => Math.round(value / 4) * 4;
      if (this.editor) {
        const usable = Math.max(
          160,
          this.canvas.clientWidth -
            (this.editor.dataPath
              ? 3 * v('row-padding') + 2
              : quarter(Math.max(2 * v('row-padding'), (v('ui-size') * 44) / 13)) + quarter(v('row-padding')))
        );
        const sourceWidth = Math.max(80, (usable * v('source-width')) / 100);
        const targetWidth = Math.max(80, Math.min(v('target-width'), usable - sourceWidth - v('gutter')));
        const block = (length: number, prefix: string, w: number, leading = v(prefix + '-leading')) =>
          Math.max(1, Math.ceil((length * v(prefix + '-size') * ratio * 0.48) / w)) *
          v(prefix + '-size') *
          ratio *
          leading;
        if (!this.editor.dataPath) {
          // Match the pair-row spacing and first-line compensation.
          const stacked = stackedPairs(this.canvas.clientWidth),
            heading = item.formatting.startsWith('h');
          const targetInset = stacked ? 0 : Math.round(4 * v('density'));
          const sourceLeading = v(heading ? 'heading-bo-leading' : 'bo-leading');
          const targetLeading = v(heading ? 'heading-leading' : 'target-leading');
          const source = block(item.source_length, 'bo', stacked ? usable : sourceWidth, sourceLeading);
          const target =
            block(item.target_length || 24, 'target', stacked ? usable : targetWidth, targetLeading) +
            targetInset;
          const lineDifference =
            ratio * (v('bo-size') * sourceLeading - v('target-size') * targetLeading) - targetInset;
          const content = stacked
            ? source + target + v('pair-spacing')
            : Math.max(source + Math.max(0, -lineDifference), target + Math.max(0, lineDifference));
          const loose = quarter(
            Math.max(v('segment-spacing') * v('paragraph-rhythm') * 2, v('pair-spacing') * 2)
          );
          const before = {
            first: 0,
            lead: 0,
            line: stacked ? loose : quarter(v('segment-spacing') * v('verse-rhythm')),
            paragraph: stacked ? loose : quarter(v('segment-spacing') * v('paragraph-rhythm') * 2),
            break: quarter(v('segment-spacing') * 4),
            heading: quarter(v('heading-before'))
          }[this.joins[i] ?? 'paragraph'];
          return content + before + (heading ? quarter(v('heading-after')) : 0);
        }
        return (
          Math.max(
            block(item.source_length, 'bo', sourceWidth) +
              v('bo-spacing') +
              v('phonetic-size') * v('phonetic-leading'),
            block(item.target_length || 24, 'target', targetWidth) + v('control-height')
          ) +
          2 * v('row-padding') +
          v('segment-spacing')
        );
      }
      // The Reader: the same rhythm as its styles (tokens.css), and the state line only where it is in the flow.
      const parts = this.parts,
        heading = item.formatting.startsWith('h'),
        join = this.joins[i] ?? 'paragraph',
        // Where a Tibetan line meets another line, the space keeps clear of how far its letters reach past it:
        // between passages at the body Tibetan's size (--bo-rise, --bo-fall: --reader-floor in workbench.css),
        // inside one at this passage's size and line spacing (--tibetan-rise, --tibetan-fall).
        reach = (top: number, leading = v('bo-leading'), size = v('bo-size')) =>
          Math.ceil(+(Math.max(0, top - leading / 2) * size).toFixed(6)),
        leading = v(heading ? 'heading-bo-leading' : 'bo-leading'),
        rise = reach(1.14, leading, Math.round(v('bo-size') * ratio)),
        fall = reach(0.906, leading, Math.round(v('bo-size') * ratio)),
        tibetan = this.layout === 'source' || this.layout.endsWith('_source'),
        floor = this.layout === 'source' ? reach(1.14) + reach(0.906) : tibetan ? reach(0.906) : 0,
        inner = quarter(v('pair-spacing')),
        apart = quarter(v('segment-spacing') * v('paragraph-rhythm') * 5),
        line = quarter(v('segment-spacing') * v('verse-rhythm') * (parts > 1 ? 4 : 1));
      const before =
        join === 'first' || join === 'lead'
          ? 0
          : heading
            ? quarter(v('heading-before'))
            : Math.max(join === 'line' ? line : apart, floor);
      const content =
        (this.layout !== 'source' ? lines(item.target_length || 22, 'target', ratio) : 0) +
        (this.layout.includes('phonetics') ? lines(item.source_length, 'phonetic') : 0) +
        (this.layout === 'source' || this.layout.endsWith('_source')
          ? lines(item.source_length, 'bo', ratio)
          : 0);
      return (
        before +
        content +
        inner * (parts - 1) +
        (tibetan && parts > 1 ? Math.max(0, rise - inner) : 0) +
        (this.reviewing ? Math.max(inner, tibetan ? fall : 0) + Math.round(v('control-height') * 0.75) : 0) +
        (heading ? quarter(v('heading-after')) : 0)
      );
    };
  }
  /** How many parts each passage shows in this layout. */
  private get parts() {
    return (
      (this.layout !== 'source' ? 1 : 0) +
      (this.layout.includes('phonetics') ? 1 : 0) +
      (this.layout === 'source' || this.layout.endsWith('_source') ? 1 : 0)
    );
  }
  /** Whether each passage's state line is in the flow: review state shown, or no hover to reveal it. */
  private get reviewing() {
    return this.scroll.dataset.review === 'true' || matchMedia('(hover: none)').matches;
  }
  /** Shows or hides each passage's state and tools in the Reader, keeping the place. */
  setReview(shown: boolean) {
    if (this.scroll.dataset.review === String(shown)) return;
    this.retained = this.capturePosition();
    this.scroll.dataset.review = String(shown);
    this.reflow();
  }
  private visibleTop() {
    return this.controls
      ? this.scroll.getBoundingClientRect().top
      : Math.max(this.scroll.getBoundingClientRect().top, this.toolbar.getBoundingClientRect().bottom);
  }
  private contentTop() {
    return (
      this.canvas.getBoundingClientRect().top -
      this.scroll.getBoundingClientRect().top +
      this.scroll.scrollTop
    );
  }
  private schedule() {
    if (!this.frame && this.alive)
      this.frame = requestAnimationFrame(() => {
        this.frame = 0;
        this.renderWindow();
      });
  }
  private pinned(node: HTMLElement) {
    const selection = getSelection();
    return (
      !!this.editor?.retain(Number(node.dataset.segment)) ||
      node.contains(document.activeElement) ||
      (!!this.savedSelection?.startContainer.isConnected && this.savedSelection.intersectsNode(node)) ||
      (!!selection?.rangeCount && !selection.isCollapsed && selection.getRangeAt(0).intersectsNode(node))
    );
  }
  private renderWindow() {
    if (!this.alive || !this.ready || !this.index.items.length) return;
    const top =
      this.scroll.scrollTop - this.contentTop() + this.visibleTop() - this.scroll.getBoundingClientRect().top;
    const first = Math.max(0, this.heights.at(Math.max(0, top - this.scroll.clientHeight)));
    const last = Math.min(this.index.items.length - 1, this.heights.at(top + this.scroll.clientHeight * 2));
    const wanted = new Set<number>();
    for (let i = first; i <= last; i++) wanted.add(this.index.items[i].segment_id);
    if (this.position) wanted.add(this.position.segment_id);
    for (const [id, node] of this.mounted) if (!wanted.has(id) && !this.pinned(node)) this.unmount(id, node);
    const needed: number[] = [];
    for (const id of wanted) {
      if (!this.mounted.has(id)) {
        const data = this.cache.get(id);
        const node = data
          ? this.unit(data)
          : el(
              'article',
              'segment-row ' + (this.editor ? 'editing-unit' : 'reading-unit') + ' reading-placeholder',
              `Loading passage ${id}…`
            );
        node.dataset.segment = String(id);
        if (!data) node.style.height = this.heights.values[this.indices.get(id)!] + 'px';
        this.mounted.set(id, node);
        this.canvas.append(node);
        if (data) this.observer.observe(node);
      }
      if (!this.cache.has(id) && !this.loading.has(id) && !this.failed.has(id)) needed.push(id);
    }
    this.arrange();
    const visibleFirst = Math.max(0, this.heights.at(Math.max(0, top)));
    // Load the visible text before passages kept ahead of scrolling.
    let load = needed;
    if (this.opening && needed.length) {
      const visibleLast = this.heights.at(Math.max(0, top + this.scroll.clientHeight));
      load = needed.filter(id => {
        const index = this.indices.get(id)!;
        return id === this.position?.segment_id || (index >= visibleFirst && index <= visibleLast);
      });
    }
    if (load.length) void this.load(load.slice(0, 120));
    for (const id of this.cache.keys())
      if (this.cache.size > 400 && !this.mounted.has(id)) {
        this.cache.delete(id);
        this.notes.delete(id);
      }
    const visible = this.index.items[visibleFirst];
    this.status.textContent = `Passage ${visible?.segment_id ?? 1} of ${this.index.total}`;
    this.onRender?.();
  }
  private unmount(id: number, node: HTMLElement) {
    this.observer.unobserve(node);
    node.remove();
    this.mounted.delete(id);
    this.deferred.delete(id);
    this.editor?.release(id);
    if (this.editor) this.cache.delete(id);
  }
  private arrange() {
    this.canvas.style.height = Math.ceil(this.heights.sum(this.index.items.length)) + 'px';
    for (const [id, node] of this.mounted) {
      const index = this.indices.get(id)!;
      node.style.top = this.heights.sum(index) + 'px';
      if (node.dataset.join !== this.joins[index]) node.dataset.join = this.joins[index];
    }
    // DOM order follows source order even when a selection pins a distant passage.
    let cursor = this.canvas.firstChild;
    for (const [, node] of [...this.mounted].sort(
      (a, b) => this.indices.get(a[0])! - this.indices.get(b[0])!
    )) {
      if (node === cursor) cursor = cursor.nextSibling;
      else this.canvas.insertBefore(node, cursor);
    }
  }
  private flights = new Map<number, Promise<void>>();
  private async ensure(id: number) {
    if (!this.cache.has(id)) await (this.flights.get(id) ?? this.load([id]));
  }
  private async load(requested: number[]) {
    const waiting = requested.flatMap(id => (this.flights.has(id) ? [this.flights.get(id)!] : []));
    const ids = requested.filter(id => !this.flights.has(id));
    if (!ids.length) {
      await Promise.all(waiting);
      return;
    }
    const flight = this.fetch(ids);
    ids.forEach(id => this.flights.set(id, flight));
    try {
      await Promise.all([...waiting, flight]);
    } finally {
      ids.forEach(id => this.flights.delete(id));
    }
  }
  async refreshMounted() {
    // A changed edition also invalidates visited passages outside the current window.
    // Refetch them when they return, even if processing has already finished.
    for (const id of this.cache.keys())
      if (!this.mounted.has(id)) {
        this.cache.delete(id);
        this.notes.delete(id);
      }
    await this.load([...this.mounted.keys()].filter(id => !this.failed.has(id)));
  }
  mountedIds() {
    return [...this.mounted.keys()];
  }
  neighbour(id: number, direction: number) {
    return this.index.items[(this.indices.get(id) ?? -1) + direction]?.segment_id;
  }
  /** Whether a passage keeps its boundaries, as an original source object does: it can be neither split nor joined. */
  fixedBoundaries(id: number | undefined) {
    return id !== undefined && !!this.index.items[this.indices.get(id) ?? -1]?.fixed_boundaries;
  }
  private cacheUnit(data: ViewUnit, response: ViewWindow) {
    data.row = response.rows?.find(row => row.segment.segment_id === data.segment_id);
    this.cache.set(data.segment_id, data);
    this.notes.set(
      data.segment_id,
      response.annotations.filter(
        note =>
          note.segment_id === data.segment_id || note.data?.additional_segments?.includes(data.segment_id)
      )
    );
  }
  private readWindow(ids: number[]) {
    return api<ViewWindow>(this.endpoint('window'), 'POST', {segment_ids: ids});
  }
  /** Fetch a destination before revealing it, leaving the current canvas in place. */
  async prepare(id: number) {
    if (this.cache.has(id)) return;
    await this.flights.get(id);
    if (!this.alive || this.cache.has(id)) return;
    if (this.mounted.has(id)) {
      await this.load([id]);
      if (!this.alive || this.cache.has(id)) return;
      throw new Error('The next passage could not be loaded.');
    }
    const response = await this.readWindow([id]);
    if (!this.alive) return;
    const unit = response.units.find(item => item.segment_id === id);
    if (!unit || response.text_version_id !== this.index.text_version_id)
      throw new Error('The next passage could not be loaded.');
    this.cacheUnit(unit, response);
  }
  private async fetch(ids: number[]) {
    ids.forEach(id => {
      this.loading.add(id);
      this.failed.delete(id);
    });
    try {
      const response = await this.readWindow(ids);
      if (!this.alive) return;
      if (response.text_version_id !== this.index.text_version_id)
        throw new Error('The source version changed. Reopen this reading view.');
      for (const data of response.units) {
        if (!this.mounted.has(data.segment_id)) continue;
        this.cacheUnit(data, response);
        const old = this.mounted.get(data.segment_id);
        if (old && !old.classList.contains('reading-placeholder')) {
          if (this.editor) {
            if (data.row) data.row = this.editor.update(data.row, data);
          } else this.updateReadingUnit(old, data);
        } else if (old) {
          const node = this.unit(data);
          node.dataset.segment = String(data.segment_id);
          node.style.top = old.style.top;
          old.replaceWith(node);
          this.observer.unobserve(old);
          this.mounted.set(data.segment_id, node);
          this.observer.observe(node);
        }
      }
      this.measure();
      this.renderWindow();
    } catch (error) {
      if (!this.alive) return;
      for (const id of ids) {
        this.failed.add(id);
        const node = this.mounted.get(id);
        if (node && !this.cache.has(id)) {
          node.replaceChildren(
            el('p', 'muted', error instanceof Error ? error.message : 'Reading could not load.'),
            button('Retry passage', () => this.load([id]), 'quiet')
          );
        }
      }
    } finally {
      ids.forEach(id => this.loading.delete(id));
    }
  }
  private updateReadingUnit(row: HTMLElement, data: ViewUnit) {
    const updated = this.unit(data);
    this.deferred.delete(data.segment_id);
    row.dataset.kind = updated.dataset.kind;
    row.dataset.format = updated.dataset.format;
    // Keep unchanged text nodes and controls: live generation must not detach a selection or focus.
    [...updated.children].forEach((next, index) => {
      const previous = row.children[index] as HTMLElement;
      if (previous.isEqualNode(next)) return;
      if (this.pinned(previous)) {
        this.deferred.add(data.segment_id);
        return;
      }
      previous.replaceWith(next);
    });
  }
  private unit(data: ViewUnit) {
    if (this.editor && data.row) {
      const row = this.editor.mount(data.row, data);
      row.classList.add('editing-unit');
      for (const side of ['source', 'target']) {
        const node = row.querySelector<HTMLElement>(`[data-side="${side}"]`);
        if (node) node.dataset.readerPart = side;
      }
      return row;
    }
    const row = el('article', 'segment-row reading-unit');
    row.dataset.segment = String(data.segment_id);
    row.dataset.kind = data.type;
    row.dataset.format = data.formatting;
    const header = sourceHeader(data.source_content);
    if (header) row.append(header);
    const parts: [Side, string | null, string][] = [];
    if (this.layout !== 'source') parts.push(['target', data.target_text, 'target-text']);
    if (this.layout.includes('phonetics')) parts.push(['phonetic', data.phonetic_text, 'phonetics']);
    if (this.layout === 'source' || this.layout.endsWith('_source'))
      parts.push(['source', data.source_text, 'source-text tibetan']);
    for (const [index, [side, text, className]] of parts.entries()) {
      const node = el('div', className);
      node.dataset.readerPart = side;
      node.lang = side === 'source' ? 'bo' : this.edition.target_language;
      if (text === null) {
        node.classList.add('reader-missing');
        node.textContent = side === 'target' ? 'Awaiting translation' : 'Phonetics unavailable';
      } else {
        if (side !== 'phonetic') node.dataset.side = side;
        renderText(node, text, side === 'target' ? data.target_marks : []);
      }
      if (side === 'phonetic') node.dataset.phoneticSegment = String(data.segment_id);
      if (data.formatting.startsWith('h') && index === 0) {
        node.setAttribute('role', 'heading');
        node.setAttribute('aria-level', data.formatting[1]);
      }
      node.addEventListener('mouseup', () => {
        const selection = getSelection();
        if (selection && !selection.isCollapsed) void this.inspect(data.segment_id, '');
      });
      row.append(side === 'source' ? sourceObject(node, data.source_content) : node);
    }
    const footer = el('footer', 'reading-unit-footer');
    const label =
      this.layout === 'source'
        ? 'Tibetan'
        : stageLabels[stageOf(data.ready, !!data.draft_ref, !!data.target_text)];
    footer.append(
      button(
        `${data.segment_id} · ${label}`,
        () => this.inspect(data.segment_id, 'history'),
        'quiet reading-review'
      ),
      el('span', 'spacer'),
      button(
        'Edit passage',
        () => this.edit(this.capturePosition(data.segment_id) ?? this.start(data.segment_id)),
        'quiet'
      )
    );
    const notes = this.notes.get(data.segment_id) ?? [];
    if (notes.length)
      footer.append(
        button(
          `${notes.length} notes${notes.some(n => n.anchor_status === 'unresolved') ? ' · unresolved' : ''}`,
          () => this.inspect(data.segment_id, 'notes'),
          'quiet'
        )
      );
    if (
      this.layout.includes('phonetics') &&
      data.diagnostics.some(d => ['PHONETICS_UNRESOLVED', 'PHONETICS_OUTDATED'].includes(d.code))
    )
      footer.append(el('small', 'muted', 'Phonetics need review'));
    row.append(footer);
    return row;
  }
  private textRange(node: HTMLElement, offset: number) {
    const range = document.createRange();
    range.setStart(...textPoint(node, offset));
    range.collapse(true);
    return range;
  }
  private capturePosition(id?: number, preferSelection = false): ReadingPosition | null {
    if (!this.ready) return this.position;
    const viewport = {top: this.visibleTop(), bottom: this.scroll.getBoundingClientRect().bottom};
    if (preferSelection) {
      const selected = getSelection();
      const range = this.savedSelection ?? (selected?.rangeCount ? selected.getRangeAt(0) : null);
      const parent =
        range?.startContainer instanceof HTMLElement
          ? range.startContainer
          : range?.startContainer.parentElement;
      const part = parent?.closest<HTMLElement>('[data-reader-part]');
      const row = part?.closest<HTMLElement>('[data-segment]');
      if (range && part && row && this.canvas.contains(row)) {
        const offset = textOffset(part, range.startContainer, range.startOffset);
        const y = this.textRange(part, offset).getBoundingClientRect().top;
        if (y >= viewport.top && y < viewport.bottom)
          return {
            text_version_id: this.index.text_version_id,
            segment_id: Number(row.dataset.segment),
            side: part.dataset.readerPart as Side,
            offset,
            inset: y - viewport.top,
            layout: this.layout
          };
      }
    }
    const rows = [...this.mounted].sort((a, b) => this.indices.get(a[0])! - this.indices.get(b[0])!);
    const entry = id
      ? rows.find(([key]) => key === id)
      : rows.find(
          ([, row]) =>
            row.getBoundingClientRect().bottom > viewport.top + 2 &&
            row.getBoundingClientRect().top < viewport.bottom
        );
    if (!entry) {
      const offset =
        this.scroll.scrollTop - this.contentTop() + viewport.top - this.scroll.getBoundingClientRect().top;
      const index = Math.max(0, this.heights.at(Math.max(0, offset)));
      const item = this.index.items[index];
      return item
        ? {
            ...this.start(id ?? item.segment_id),
            inset: Math.max(-2000, Math.min(2000, this.heights.sum(index) - offset))
          }
        : this.position;
    }
    const [segment_id, row] = entry;
    const parts = [...row.querySelectorAll<HTMLElement>('[data-reader-part]')];
    const node = parts.find(n => n.getBoundingClientRect().bottom > viewport.top + 2) ?? parts[0];
    if (!node) return this.position?.segment_id === segment_id ? this.position : this.start(segment_id);
    const rect = node.getBoundingClientRect();
    let offset = 0;
    const caret = (
      document as Document & {caretRangeFromPoint?: (x: number, y: number) => Range | null}
    ).caretRangeFromPoint?.(rect.left + 4, Math.max(rect.top + 2, viewport.top + 5));
    if (caret && node.contains(caret.startContainer)) {
      offset = textOffset(node, caret.startContainer, caret.startOffset);
    }
    const y = this.textRange(node, offset).getBoundingClientRect().top || rect.top;
    return {
      text_version_id: this.index.text_version_id,
      segment_id,
      side: node.dataset.readerPart as Side,
      offset,
      inset: Math.max(-2000, Math.min(2000, y - viewport.top)),
      layout: this.layout
    };
  }
  private place(position: ReadingPosition) {
    const index = this.indices.get(position.segment_id);
    if (index === undefined) return;
    this.arranging = true;
    this.arrange();
    this.scroll.scrollTop = this.contentTop() + this.heights.sum(index);
    const node = this.mounted
      .get(position.segment_id)
      ?.querySelector<HTMLElement>(`[data-reader-part="${position.side}"]`);
    if (node) {
      const rect = this.textRange(node, position.offset).getBoundingClientRect();
      const top = rect.height || rect.width ? rect.top : node.getBoundingClientRect().top;
      this.scroll.scrollTop += top - this.visibleTop() - position.inset;
    }
    this.expectedScroll = this.scroll.scrollTop;
    requestAnimationFrame(() => {
      this.arranging = false;
    });
  }
  private syncScroll() {
    if (Math.abs(this.scroll.scrollTop - this.expectedScroll) > 1) {
      this.position = this.capturePosition() ?? this.position;
      this.expectedScroll = this.scroll.scrollTop;
      this.changed();
    }
  }
  private measure() {
    if (!this.ready || !this.alive) return;
    this.syncScroll();
    let changed = false;
    for (const [id, node] of this.mounted)
      if (this.cache.has(id)) {
        const index = this.indices.get(id)!;
        const height = Math.ceil(node.getBoundingClientRect().height);
        if (height > 0 && Math.abs(this.heights.values[index] - height) > 1) {
          this.heights.set(index, height);
          changed = true;
        }
      }
    if (changed) {
      this.arrange();
      if (this.position) this.place(this.position);
      this.schedule();
    }
  }
  private reflow() {
    if (!this.ready || !this.alive) return;
    this.syncScroll();
    const anchor = this.retained ?? this.position;
    this.retained = null;
    this.rhythm();
    this.heights = new Heights(this.index.items.map(this.estimator()));
    this.measure();
    if (anchor) {
      this.position = {...anchor, layout: this.layout};
      this.place(this.position);
    }
    this.schedule();
  }
  /** A jump from the contents or the passage field: Back returns to where it left. */
  private async navigate(id: number) {
    const from = this.controls ?? this.toolbar;
    from.dispatchEvent(new Event('kanava:jumping', {bubbles: true}));
    try {
      await this.jump(id);
    } finally {
      from.dispatchEvent(new Event('kanava:jumped', {bubbles: true}));
      this.controls?.dispatchEvent(new Event('kanava:navigate'));
    }
  }
  async jump(id: number, position?: ReadingPosition) {
    if (!Number.isInteger(id) || !this.indices.has(id)) {
      notify('That passage is outside the current reading results.');
      return;
    }
    this.position = position
      ? {...position, text_version_id: this.index.text_version_id, layout: this.layout}
      : this.start(id);
    const requested = this.position;
    this.place(requested);
    this.renderWindow();
    this.changed();
    await this.ensure(id);
    // Hydration can retain the same measured row height; still align the real glyph anchor.
    if (this.alive && this.position === requested) this.place(requested);
  }
  /** Focus mode: scrolls so a passage's top sits `inset` px below the top of the view, gliding unless motion is reduced. */
  async hold(id: number, inset: number, instant = false) {
    if (!this.mounted.has(id) || !this.cache.has(id)) await this.jump(id);
    const row = this.mounted.get(id);
    if (!row || !this.alive) return;
    const delta = row.getBoundingClientRect().top - (this.visibleTop() + inset);
    if (Math.abs(delta) > 1)
      this.scroll.scrollTo({
        top: this.scroll.scrollTop + delta,
        behavior: instant || matchMedia('(prefers-reduced-motion: reduce)').matches ? 'instant' : 'smooth'
      });
  }
  /** The mounted passage that spans a line `inset` px below the top of the view. */
  heldAt(inset: number) {
    const y = this.visibleTop() + inset;
    for (const [id, node] of this.mounted) {
      const box = node.getBoundingClientRect();
      if (box.top <= y && box.bottom > y) return id;
    }
    return null;
  }
  /** Changes the text area's own layout (focus mode's margins, the inspector making room) and keeps the reading position
   * through it. A passage named to hold, while it is in view, keeps its place on screen instead: the passage being worked
   * on when the text re-breaks for the inspector (coherence review Q8). */
  relayout(change: () => void, hold: number | null = null) {
    const row = hold === null ? undefined : this.mounted.get(hold),
      box = row?.getBoundingClientRect();
    const shown =
      !!box && box.bottom > this.visibleTop() && box.top < this.scroll.getBoundingClientRect().bottom;
    this.retained =
      (shown ? this.capturePosition(hold!) : null) ?? this.capturePosition(undefined, true) ?? this.position;
    change();
    this.reflow();
  }
  async reveal(id: number, side: Side = 'target', atEnd = false, instant = false) {
    if (!this.mounted.has(id) || !this.cache.has(id)) await this.jump(id);
    const node = this.mounted.get(id)?.querySelector<HTMLElement>(`[data-reader-part="${side}"]`);
    if (!node) return;
    const offset = atEnd ? Array.from(node.textContent ?? '').length : 0;
    const rect = this.textRange(node, offset).getBoundingClientRect();
    const top = this.visibleTop() + 12,
      bottom = this.scroll.getBoundingClientRect().bottom - 24;
    const delta = rect.top < top ? rect.top - top : rect.bottom > bottom ? rect.bottom - bottom : 0;
    if (Math.abs(delta) > 1)
      this.scroll.scrollTo({
        top: this.scroll.scrollTop + delta,
        behavior: instant || matchMedia('(prefers-reduced-motion: reduce)').matches ? 'instant' : 'smooth'
      });
  }
  preserveLayout() {
    // A motion anchor belongs to this layout change, not a later window resize.
    const anchor = this.capturePosition(undefined, true);
    if (anchor) this.position = anchor;
    this.retained = null;
    this.expectedScroll = this.scroll.scrollTop;
  }
  location() {
    return this.position;
  }
  /** The start of a passage's Tibetan as it stands on screen, or null when none of the passage is in view. */
  anchor(id: number): ReadingPosition | null {
    const row = this.mounted.get(id),
      node = row?.querySelector<HTMLElement>('[data-reader-part="source"]');
    if (!row || !node || !this.cache.has(id)) return null;
    const box = row.getBoundingClientRect(),
      top = this.visibleTop(),
      y = this.textRange(node, 0).getBoundingClientRect().top || node.getBoundingClientRect().top;
    if (
      box.bottom <= top ||
      box.top >= this.scroll.getBoundingClientRect().bottom ||
      Math.abs(y - top) > 2000
    )
      return null;
    return {...this.start(id), side: 'source', offset: 0, inset: y - top};
  }
  /** Apply changed filter results while keeping the rows and scroll anchor that still belong to the view. */
  replaceIndex(index: ReadingIndex, next?: number) {
    if (!this.alive || !this.ready || index.text_version_id !== this.index.text_version_id) return false;
    const previous = this.index.items;
    const anchor = this.capturePosition();
    this.index = index;
    if (
      previous.length === index.items.length &&
      index.items.every((item, i) => item.segment_id === previous[i].segment_id)
    )
      return true;
    const oldIndices = this.indices,
      oldHeights = this.heights.values,
      oldJoins = this.joins;
    this.indices = new Map(index.items.map((item, i) => [item.segment_id, i]));
    for (const [id, node] of this.mounted) if (!this.indices.has(id)) this.unmount(id, node);
    if (!index.items.length) {
      this.position = null;
      this.canvas.style.height = '';
      this.canvas.replaceChildren(
        this.emptyState?.(index.total, index.counts ?? {}) ?? el('p', 'muted', 'No matching passages.')
      );
      this.onRender?.();
      return true;
    }
    if (!previous.length) this.canvas.replaceChildren();
    this.rhythm();
    const estimate = this.estimator();
    this.heights = new Heights(
      index.items.map((item, i) => {
        const old = oldIndices.get(item.segment_id);
        return old !== undefined && oldJoins[old] === this.joins[i] ? oldHeights[old] : estimate(item, i);
      })
    );
    this.position =
      anchor && this.indices.has(anchor.segment_id)
        ? anchor
        : this.start(
            next != null && this.contains(next)
              ? next
              : (index.items.find(item => item.segment_id >= (anchor?.segment_id ?? 0)) ?? index.items[0])
                  .segment_id
          );
    this.place(this.position);
    this.renderWindow();
    this.changed();
    return true;
  }
  refresh() {
    if (this.refreshView) return this.refreshView();
    if (this.editor) return this.refreshMounted();
    this.position = this.capturePosition() ?? this.position;
    this.failed.clear();
    for (const [id, node] of this.mounted)
      if (!this.pinned(node)) {
        this.observer.unobserve(node);
        node.remove();
        this.mounted.delete(id);
      }
    for (const id of this.cache.keys()) if (!this.mounted.has(id)) this.cache.delete(id);
    this.renderWindow();
  }
  formatting(id: number, format: string) {
    const item = this.index.items[this.indices.get(id)!];
    if (item) item.formatting = format;
    const data = this.cache.get(id);
    if (data) data.formatting = format;
    const node = this.mounted.get(id);
    if (node) {
      node.dataset.format = format;
      const parts = this.editor ? [] : [...node.querySelectorAll<HTMLElement>('[data-reader-part]')];
      parts.forEach((part, i) => {
        part.removeAttribute('role');
        part.removeAttribute('aria-level');
        if (i === 0 && format.startsWith('h')) {
          part.setAttribute('role', 'heading');
          part.setAttribute('aria-level', format[1]);
        }
      });
    }
    this.reflow();
  }
  private changed() {
    if (!this.position) return;
    this.dirty = true;
    try {
      recoveryStorage.setItem(this.key, JSON.stringify({position: this.position, version: this.version}));
    } catch {
      this.notice.textContent = 'Reading position could not be cached locally.';
    }
    clearTimeout(this.saveTimer);
    this.saveTimer = window.setTimeout(() => void this.flush(), 500);
  }
  async flush(): Promise<void> {
    clearTimeout(this.saveTimer);
    if (this.saving) {
      await this.saving;
      return;
    }
    if (!this.dirty || !this.position) return;
    const position = {...this.position};
    this.dirty = false;
    let succeeded = false;
    this.saving = (async () => {
      try {
        const value = await api<{version: number}>(this.endpoint('position'), 'PUT', {
          expected_version: this.version,
          position
        });
        this.version = value.version;
        succeeded = true;
        this.notice.textContent = '';
        if (!this.dirty) {
          try {
            recoveryStorage.removeItem(this.key);
          } catch {
            this.notice.textContent = 'Reading position saved. Local copy retained.';
          }
        }
      } catch (error) {
        this.dirty = true;
        this.notice.textContent = 'Reading position stored in this browser.';
        if (error instanceof ApiError && error.code === 'REVISION_CONFLICT') {
          try {
            const latest = await api<{version: number}>(this.endpoint('position'));
            this.version = latest.version;
          } catch {
            /* Retry on the next movement or explicit save. */
          }
        }
      } finally {
        this.saving = null;
        if (succeeded && this.dirty && this.alive)
          this.saveTimer = window.setTimeout(() => void this.flush(), 500);
      }
    })();
    await this.saving;
  }
  dispose() {
    this.alive = false;
    this.toolbar.remove();
    this.observer.disconnect();
    this.surfaceObserver.disconnect();
    cancelAnimationFrame(this.frame);
    clearTimeout(this.saveTimer);
    this.scroll.removeEventListener('scroll', this.onScroll);
    document.removeEventListener('selectionchange', this.onSelection);
    document.removeEventListener('kanava:retain-selection', this.keepSelection);
    document.removeEventListener('kanava:before-appearance', this.beforeAppearance);
    document.removeEventListener('kanava:after-appearance', this.afterAppearance);
    document.fonts.removeEventListener('loadingdone', this.fontsLoaded);
    for (const id of this.mounted.keys()) this.editor?.release(id);
    this.scroll.classList.remove('continuous-reader', 'continuous-editor');
    delete this.scroll.dataset.virtualized;
  }
}
