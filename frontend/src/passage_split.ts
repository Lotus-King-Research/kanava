import {button, el} from './client';
import {likelyPlace, splitPlaces} from './split_places';
import {scalars, textPoint} from './text';

/** The line a passage divides at, drawn in its Tibetan. What follows it is set in the accent: the passage it becomes. */
export class SplitMarker {
  readonly node = el('div', 'split-marker');
  at: number | null = null;
  constructor(
    readonly source: HTMLElement,
    private readonly row: HTMLElement
  ) {
    this.node.setAttribute('aria-hidden', 'true');
    row.append(this.node);
  }
  /** Where a place is on screen: the start of the letter that follows it, so one at a line's end is on the next line. */
  box(at: number) {
    const range = document.createRange();
    range.setStart(...textPoint(this.source, at));
    range.setEnd(...textPoint(this.source, at + 1));
    return range.getClientRects()[0] ?? range.getBoundingClientRect();
  }
  show(at: number) {
    this.at = at;
    const box = this.box(at),
      row = this.row.getBoundingClientRect();
    this.node.style.left = `${box.left - row.left}px`;
    this.node.style.top = `${box.top - row.top}px`;
    this.node.style.height = `${box.height}px`;
    if (typeof Highlight === 'undefined' || !CSS.highlights) return;
    const rest = document.createRange();
    rest.setStart(...textPoint(this.source, at));
    rest.setEnd(this.source, this.source.childNodes.length);
    CSS.highlights.set('kanava-split', new Highlight(rest));
  }
  remove() {
    this.node.remove();
    if (typeof Highlight !== 'undefined') CSS.highlights?.delete('kanava-split');
  }
}

/** Choosing where a passage divides, without a selection: the line follows the pointer from syllable to syllable, or
 * the arrow keys, and a click or Enter splits there. Esc, or a press anywhere else, leaves the passage whole. */
export class SplitPicker {
  private readonly marker: SplitMarker;
  private readonly hint = el('div', 'selection-bubble split-hint');
  private readonly places: number[];
  private done = false;
  private readonly away = (event: PointerEvent) => {
    const at = event.target as Node;
    if (!this.source.contains(at) && !this.hint.contains(at)) this.close();
  };
  private readonly follow = () => this.show(this.marker.at!);
  constructor(
    readonly source: HTMLElement,
    row: HTMLElement,
    readonly id: number,
    private readonly text: string,
    private readonly choose: (at: number) => void,
    private readonly closed: (focused: boolean) => void
  ) {
    this.places = splitPlaces(text);
    this.marker = new SplitMarker(source, row);
    const line = this.marker.node;
    line.removeAttribute('aria-hidden');
    line.tabIndex = -1;
    line.setAttribute('role', 'slider');
    line.setAttribute('aria-label', `Where passage ${id + 1} begins`);
    line.setAttribute('aria-valuemin', '1');
    line.setAttribute('aria-valuemax', String(this.places.length));
    line.addEventListener('keydown', event => this.key(event));
    const cancel = button('Cancel', () => this.close(), 'quiet');
    this.hint.append(
      el('span', 'split-hint-text', `Click where passage ${id + 1} begins`),
      el('kbd', 'split-hint-keys', '← → ↵'),
      cancel
    );
    this.hint.popover = 'manual';
    this.hint.setAttribute('role', 'group');
    this.hint.setAttribute('aria-label', 'Split passage');
    document.body.append(this.hint);
    this.hint.showPopover();
    source.dataset.splitting = 'true';
    source.addEventListener('pointermove', this.point);
    source.addEventListener('pointerdown', this.press);
    source.addEventListener('click', this.click);
    document.addEventListener('pointerdown', this.away, true);
    addEventListener('scroll', this.follow, {capture: true, passive: true});
    addEventListener('resize', this.follow);
    getSelection()?.removeAllRanges();
    // A press on the hint leaves the keyboard with the line; focus going anywhere else ends the choice.
    this.hint.addEventListener('mousedown', event => event.preventDefault());
    line.addEventListener('blur', () => {
      if (document.activeElement !== line) this.close();
    });
    this.show(likelyPlace(text, this.places)!);
    line.focus({preventScroll: true});
  }
  private show(at: number) {
    this.marker.show(at);
    const chars = scalars(this.text),
      line = this.marker.node;
    line.setAttribute('aria-valuenow', String(this.places.indexOf(at) + 1));
    line.setAttribute(
      'aria-valuetext',
      `Before ${chars
        .slice(at, at + 24)
        .join('')
        .trim()}`
    );
    // The hint stays over the passage, clear of its text, while the line moves in it.
    const box = this.source.getBoundingClientRect(),
      height = this.hint.offsetHeight,
      bar = document.querySelector('.app-bar')?.getBoundingClientRect().bottom ?? 0,
      above = box.top - height - 8;
    this.hint.style.left = `${Math.round(Math.max(8, Math.min(box.left, innerWidth - this.hint.offsetWidth - 8)))}px`;
    this.hint.style.top = `${Math.round(above >= bar + 8 ? above : box.bottom + 8)}px`;
  }
  /** The place nearest a point: on its line first, then along it. */
  private nearest(x: number, y: number) {
    let best = this.places[0],
      least = Number.POSITIVE_INFINITY;
    for (const at of this.places) {
      const box = this.marker.box(at),
        off = y < box.top ? box.top - y : y > box.bottom ? y - box.bottom : 0,
        distance = off * 1000 + Math.abs(x - box.left);
      if (distance < least) [best, least] = [at, distance];
    }
    return best;
  }
  private readonly point = (event: PointerEvent) => this.show(this.nearest(event.clientX, event.clientY));
  // A press chooses a place: it selects nothing and leaves the keyboard with the line.
  private readonly press = (event: PointerEvent) => event.preventDefault();
  private readonly click = (event: MouseEvent) => {
    event.preventDefault();
    this.split(this.nearest(event.clientX, event.clientY));
  };
  private split(at: number) {
    this.show(at);
    this.close(false);
    this.choose(at);
  }
  private key(event: KeyboardEvent) {
    const at = this.places.indexOf(this.marker.at!),
      moves: Record<string, number> = {
        ArrowLeft: at - 1,
        ArrowRight: at + 1,
        ArrowUp: this.line(-1),
        ArrowDown: this.line(1),
        Home: 0,
        End: this.places.length - 1
      };
    if (event.metaKey || event.ctrlKey || event.altKey) return;
    if (event.key in moves)
      this.show(this.places[Math.max(0, Math.min(this.places.length - 1, moves[event.key]))]);
    else if (event.key === 'Enter' || event.key === ' ') this.split(this.marker.at!);
    else if (event.key === 'Escape') this.close();
    else return;
    event.preventDefault();
    event.stopPropagation();
  }
  /** The place above or below on the next line of the Tibetan, or this one when there is no such line. */
  private line(direction: number) {
    const now = this.marker.box(this.marker.at!),
      at = this.nearest(now.left, now.top + now.height / 2 + direction * now.height);
    return this.places.indexOf(at);
  }
  close(cancelled = true) {
    if (this.done) return;
    this.done = true;
    this.source.removeEventListener('pointermove', this.point);
    this.source.removeEventListener('pointerdown', this.press);
    this.source.removeEventListener('click', this.click);
    document.removeEventListener('pointerdown', this.away, true);
    removeEventListener('scroll', this.follow, {capture: true});
    removeEventListener('resize', this.follow);
    delete this.source.dataset.splitting;
    const focused = this.marker.node === document.activeElement;
    this.hint.remove();
    this.marker.remove();
    if (cancelled) this.closed(focused);
  }
}
