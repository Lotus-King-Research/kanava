import {recoveryStorage} from './account';
import {compact} from './breakpoints';

/** Where the passage inspector sits, and how wide the text block is.
 *
 * The block's width never depends on whether the inspector is open, so opening, closing or
 * switching it never changes a line break (spec §13). Where the window has room for the
 * block's full measure beside the inspector, the inspector takes the margin and the block
 * moves over. Where it has not, the inspector floats over the text, unless it is pinned: a
 * pinned inspector keeps its column, and the block its narrower width, even while closed.
 * Below the compact breakpoint the inspector is a sheet. */
export type PaneMode = 'beside' | 'pinned' | 'over' | 'sheet';
const quarter = (value: number) => Math.round(value / 4) * 4;

export class PaneLayout {
  mode: PaneMode = 'beside';
  /** What the text area shows: pairs, the Reader, or something with its own layout (source editing, the library). */
  view: 'pairs' | 'reader' | 'other' = 'other';
  private frame = 0;
  constructor(private body: HTMLElement, private scroll: HTMLElement, private pinKey: () => string, private railKey: () => string) {
    new ResizeObserver(() => this.schedule()).observe(body);
    matchMedia(compact).addEventListener('change', () => this.update());
    document.addEventListener('kanava:after-appearance', () => this.update());
  }
  get pinned() { try { return recoveryStorage.getItem(this.pinKey()) === 'true'; } catch { return false; } }
  set pinned(value: boolean) { try { recoveryStorage.setItem(this.pinKey(), String(value)); } catch { /* The choice lasts for this window. */ } this.update(); }
  /** The outline rail collapsed to its strip by choice, where a column would fit: kept, like the pin, for the library. */
  get railCollapsed() { try { return recoveryStorage.getItem(this.railKey()) === 'true'; } catch { return false; } }
  set railCollapsed(value: boolean) { try { recoveryStorage.setItem(this.railKey(), String(value)); } catch { /* The choice lasts for this window. */ } this.update(); }
  /** Whether the window has room for the rail's column beside the full measure and the inspector. */
  railFits = false;
  get width() { return parseFloat(getComputedStyle(document.documentElement).getPropertyValue('--inspector-width')) || 350; }
  /** Whether a pin changes anything: only where the block cannot keep its measure beside the inspector. */
  get crowded() { return this.mode === 'over' || this.mode === 'pinned'; }
  private schedule() { if (!this.frame) this.frame = requestAnimationFrame(() => { this.frame = 0; this.update(); }); }
  /** The block's full measure: the translation measure and its share of a pair row, or the Reader's measure. */
  private measure() {
    const css = getComputedStyle(document.documentElement), v = (name: string) => parseFloat(css.getPropertyValue('--' + name));
    if (this.view === 'reader') return v('reader-measure');
    const share = Math.min(.9, v('source-width') / 100), gutter = quarter(Math.max(2 * v('row-padding'), v('ui-size') * 44 / 13));
    return Math.ceil(gutter + (v('target-width') + v('gutter')) / (1 - share) + quarter(v('row-padding')));
  }
  /** Where the outline rail goes (stage 5): a column where the text keeps its full measure and the inspector
   * still fits beside it, unless it has been collapsed; otherwise a strip in the text area's margin that opens over the text. */
  rail: 'column' | 'strip' | 'none' = 'none';
  /** Focus mode (stage 6) hides the rail; the text keeps its block. */
  focus = false;
  update() {
    const style = getComputedStyle(this.scroll), chrome = parseFloat(style.paddingLeft) + parseFloat(style.paddingRight) + (this.scroll.offsetWidth - this.scroll.clientWidth);
    const full = this.measure(), pane = this.width, railWidth = parseFloat(getComputedStyle(document.documentElement).getPropertyValue('--rail-width')) || 160;
    let room = this.body.clientWidth - chrome;
    this.railFits = room - railWidth - pane >= full;
    this.rail = this.view === 'other' || this.focus || matchMedia(compact).matches ? 'none' : this.railFits && !this.railCollapsed ? 'column' : 'strip';
    if (this.rail === 'column') room -= railWidth;
    this.body.dataset.rail = this.rail;
    let block = Math.min(full, room);
    if (matchMedia(compact).matches) this.mode = 'sheet';
    else if (room - pane >= full) this.mode = 'beside';
    else if (this.pinned) { this.mode = 'pinned'; block = Math.max(Math.min(full, room - pane), Math.min(full, room) / 2); }
    else this.mode = 'over';
    this.body.dataset.pane = this.mode;
    if (this.view === 'other') this.scroll.style.removeProperty('--text-block');
    else this.scroll.style.setProperty('--text-block', Math.floor(block) + 'px');
    document.dispatchEvent(new Event('kanava:pane-layout'));
  }
}
