import {recoveryStorage} from './account';
import {compact} from './breakpoints';

/** Where the passage inspector and the outline rail sit, and how wide the text block is.
 *
 * The block's width never depends on whether the inspector is open, so opening, closing or
 * switching it never changes a line break (spec §13). Where the window has room for the
 * block's full measure beside the inspector, the inspector takes the margin and the block
 * moves over. Where it has not, the inspector keeps a column of its own, docked, and the block
 * a narrower width, even while closed, as long as the block keeps two thirds of its measure and
 * its pairs stay side by side. Below that, the block makes room for the inspector while it is open,
 * re-breaking its lines once, rather than being covered (coherence review Q8); only where even that
 * leaves too little text does it float. Floating can also be chosen (the pin), and below the
 * compact breakpoint the inspector is a sheet.
 *
 * The frame is decided once for a window width, from the pair block, the wider of the two text
 * modes, so Translate and Read place the rail and the inspector alike and a mode switch changes
 * only the text. */
export type PaneMode = 'beside' | 'pinned' | 'over' | 'sheet';
const quarter = (value: number) => Math.round(value / 4) * 4;

export class PaneLayout {
  mode: PaneMode = 'beside';
  /** What the text area shows: pairs, the Reader, or something with its own layout (source editing, the library). */
  view: 'pairs' | 'reader' | 'other' = 'other';
  private frame = 0;
  constructor(
    private body: HTMLElement,
    private scroll: HTMLElement,
    private pinKey: () => string,
    private railKey: () => string
  ) {
    new ResizeObserver(() => this.schedule()).observe(body);
    matchMedia(compact).addEventListener('change', () => this.update());
    document.addEventListener('kanava:after-appearance', () => this.update());
  }
  /** Docked unless floating was chosen: the default keeps the inspector off the text wherever it fits. */
  get pinned() {
    try {
      return recoveryStorage.getItem(this.pinKey()) !== 'false';
    } catch {
      return true;
    }
  }
  set pinned(value: boolean) {
    try {
      recoveryStorage.setItem(this.pinKey(), String(value));
    } catch {
      /* The choice lasts for this window. */
    }
    this.update();
  }
  /** The outline rail collapsed to its strip by choice, where a column would fit: kept, like the pin, for the library. */
  get railCollapsed() {
    try {
      return recoveryStorage.getItem(this.railKey()) === 'true';
    } catch {
      return false;
    }
  }
  set railCollapsed(value: boolean) {
    try {
      recoveryStorage.setItem(this.railKey(), String(value));
    } catch {
      /* The choice lasts for this window. */
    }
    this.update();
  }
  /** Whether the window has room for the rail's column beside the docked inspector and a block that keeps its measure. */
  railFits = false;
  get width() {
    return (
      parseFloat(getComputedStyle(document.documentElement).getPropertyValue('--inspector-width')) || 350
    );
  }
  /** Whether docking is possible at this width: the block keeps two thirds of its measure beside the inspector. */
  dockable = false;
  /** Whether the pin is a real choice: the inspector is docked, or floats where it could dock. */
  get crowded() {
    return this.mode === 'pinned' || (this.mode === 'over' && this.dockable);
  }
  private schedule() {
    if (!this.frame)
      this.frame = requestAnimationFrame(() => {
        this.frame = 0;
        this.update();
      });
  }
  /** The block's full measure: the translation measure and its share of a pair row, or the Reader's measure. */
  private measure(view = this.view) {
    const css = getComputedStyle(document.documentElement),
      v = (name: string) => parseFloat(css.getPropertyValue('--' + name));
    if (view === 'reader') return v('reader-measure');
    const share = Math.min(0.9, v('source-width') / 100),
      gutter = quarter(Math.max(2 * v('row-padding'), (v('ui-size') * 44) / 13));
    return Math.ceil(gutter + (v('target-width') + v('gutter')) / (1 - share) + quarter(v('row-padding')));
  }
  /** The narrowest block that still reads as the text: two thirds of the pair block's measure, and wide enough that pairs
   * stay side by side (the `text` container query stacks them below 60 rem). */
  private least(frame: number) {
    return Math.max(
      Math.ceil((frame * 2) / 3),
      60 * parseFloat(getComputedStyle(document.documentElement).fontSize)
    );
  }
  /** Where the outline rail goes (stage 5): a column where the text keeps its full measure and the inspector
   * still fits beside it, unless it has been collapsed; otherwise a strip in the text area's margin that opens over the text. */
  rail: 'column' | 'strip' | 'none' = 'none';
  /** Focus mode (stage 6) hides the rail; the text keeps its block. */
  focus = false;
  /** Whether the inspector is open (InspectorMotion tells it). Where it cannot dock beside the block's full measure, the
   * block makes room for it while it is open, re-breaking its lines once, and takes the room back when it closes: the
   * inspector never covers the text you are working on (coherence review Q8). */
  open = false;
  /** The narrowest text worth making room for; below it the inspector floats, as before. */
  private floor() {
    return 24 * parseFloat(getComputedStyle(document.documentElement).fontSize);
  }
  update() {
    const style = getComputedStyle(this.scroll),
      chrome =
        parseFloat(style.paddingLeft) +
        parseFloat(style.paddingRight) +
        (this.scroll.offsetWidth - this.scroll.clientWidth);
    const full = this.measure(),
      frame = this.measure('pairs'),
      least = this.least(frame),
      pane = this.width,
      railWidth =
        parseFloat(getComputedStyle(document.documentElement).getPropertyValue('--rail-width')) || 160;
    const narrow = matchMedia(compact).matches;
    let room = this.body.clientWidth - chrome;
    this.railFits = room - railWidth - pane >= least;
    this.rail =
      this.view === 'other' || this.focus || narrow
        ? 'none'
        : this.railFits && !this.railCollapsed
          ? 'column'
          : 'strip';
    if (this.rail === 'column') room -= railWidth;
    this.body.dataset.rail = this.rail;
    let block = Math.min(full, room);
    this.dockable = !narrow && room - pane >= least;
    if (narrow) this.mode = 'sheet';
    else if (room - pane >= frame) this.mode = 'beside';
    else if (this.pinned && this.dockable) {
      this.mode = 'pinned';
      block = Math.min(full, room - pane);
    } else if (this.pinned && this.open && room - pane >= this.floor()) {
      this.mode = 'pinned';
      block = room - pane;
    } else this.mode = 'over';
    this.body.dataset.pane = this.mode;
    if (this.view === 'other') this.scroll.style.removeProperty('--text-block');
    else this.scroll.style.setProperty('--text-block', Math.floor(block) + 'px');
    // Floating, the inspector covers the block's right edge: the active passage's tools move out from under it.
    const covered =
      this.mode === 'over' || this.mode === 'sheet'
        ? Math.max(
            0,
            Math.ceil(
              pane -
                (room - block) / 2 -
                parseFloat(style.paddingRight) -
                (this.scroll.offsetWidth - this.scroll.clientWidth)
            )
          )
        : 0;
    this.body.style.setProperty('--pane-cover', covered + 'px');
    document.dispatchEvent(new Event('kanava:pane-layout'));
  }
}
