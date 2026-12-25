import {button, el} from './client';
import {drawIcon, iconButton} from './navigation_icons';

/** Splitting or merging passages, offered over selected Tibetan: what it says, and what it does. */
export interface BubbleChange {
  kind: 'split' | 'merge';
  label: string;
}
/** What a selection in a passage can do, over the selection instead of in the toolbar: formatting for a translation
 * (⌘B, ⌘I and ⌘K do the same from the keyboard), splitting or merging passages for the Tibetan, and a note about the
 * selected words, in either script. The buttons take no focus, so the selection stays. */
export class SelectionBubble {
  readonly node = el('div', 'selection-bubble');
  private readonly bold;
  private readonly italic;
  private readonly controls = new Map<'bold' | 'italic' | 'link', HTMLButtonElement>();
  private readonly note: HTMLButtonElement | null = null;
  private readonly change: HTMLButtonElement;
  /** Whether it offers formatting, which only a translation has. */
  formatting = false;
  constructor(
    format: (command: 'bold' | 'italic' | 'link') => void,
    private readonly shortcut: (command: 'bold' | 'italic' | 'link') => string,
    note?: () => void,
    change?: {apply: () => void; preview: (on: boolean) => void}
  ) {
    this.node.setAttribute('role', 'toolbar');
    this.node.setAttribute('aria-label', 'Selection');
    this.node.popover = 'manual';
    const make = (command: 'bold' | 'italic' | 'link', label: string) => {
      const control = iconButton(command, label, () => format(command));
      control.tabIndex = -1;
      this.controls.set(command, control);
      control.addEventListener('mousedown', event => event.preventDefault());
      return control;
    };
    this.bold = make('bold', 'Bold');
    this.italic = make('italic', 'Italic');
    this.bold.setAttribute('aria-pressed', 'false');
    this.italic.setAttribute('aria-pressed', 'false');
    this.change = button('', () => change?.apply(), 'quiet selection-change');
    this.change.tabIndex = -1;
    this.change.addEventListener('mousedown', event => event.preventDefault());
    this.change.addEventListener('pointerenter', () => change?.preview(true));
    this.change.addEventListener('pointerleave', () => change?.preview(false));
    this.node.append(this.change, this.bold, this.italic, make('link', 'Link'));
    if (note) {
      const control = iconButton('notes', 'Note on the selection', () => note());
      control.tabIndex = -1;
      control.classList.add('selection-note');
      control.addEventListener('mousedown', event => event.preventDefault());
      this.note = control;
      this.node.append(control);
    }
    document.body.append(this.node);
  }
  get shown() {
    return this.node.matches(':popover-open');
  }
  /** Places the bubble above the selection, or below it when there is no room under the bar. A selection in the Tibetan
   * offers a split or a merge, and the note: formatting belongs to the translation. */
  show(
    rect: DOMRect,
    formatting = true,
    {
      change = null,
      note = true,
      below = false
    }: {change?: BubbleChange | null; note?: boolean; below?: boolean} = {}
  ) {
    this.formatting = formatting;
    // The keys come from the command registry, which is filled after the bubble is made.
    for (const [command, control] of this.controls) {
      control.dataset.shortcut = this.shortcut(command);
      control.hidden = !formatting;
    }
    if (formatting) {
      this.bold.setAttribute('aria-pressed', String(document.queryCommandState('bold')));
      this.italic.setAttribute('aria-pressed', String(document.queryCommandState('italic')));
    }
    this.change.hidden = !change;
    if (change && this.change.dataset.label !== change.label) {
      this.change.dataset.label = change.label;
      this.change.replaceChildren(drawIcon(change.kind), el('span', '', change.label));
    }
    if (this.note) this.note.hidden = !note;
    if (!formatting && !change && !(this.note && note)) {
      this.hide();
      return;
    }
    if (!this.shown) this.node.showPopover();
    const width = this.node.offsetWidth,
      height = this.node.offsetHeight,
      gap = 8,
      top = Math.max(0, document.querySelector('.app-bar')?.getBoundingClientRect().bottom ?? 0) + gap;
    this.node.style.left =
      Math.round(Math.max(gap, Math.min(rect.left + rect.width / 2 - width / 2, innerWidth - width - gap))) +
      'px';
    this.node.style.top =
      Math.round(
        rect.top - height - gap >= top && !(below && rect.bottom + gap + height <= innerHeight)
          ? rect.top - height - gap
          : rect.bottom + gap
      ) + 'px';
  }
  hide() {
    if (this.shown) this.node.hidePopover();
  }
}
