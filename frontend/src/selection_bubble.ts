import {el} from './client';
import {iconButton} from './navigation_icons';

/** What a selection in a passage can do, over the selection instead of in the toolbar: formatting for a translation
 * (⌘B, ⌘I and ⌘K do the same from the keyboard) and a note about the selected words, in either script. The buttons
 * take no focus, so the selection stays. */
export class SelectionBubble {
  readonly node = el('div', 'selection-bubble');
  private readonly bold;
  private readonly italic;
  private readonly controls = new Map<'bold' | 'italic' | 'link', HTMLButtonElement>();
  private readonly note: HTMLButtonElement | null = null;
  constructor(
    format: (command: 'bold' | 'italic' | 'link') => void,
    private readonly shortcut: (command: 'bold' | 'italic' | 'link') => string,
    note?: () => void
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
    this.node.append(this.bold, this.italic, make('link', 'Link'));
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
   * offers only the note: formatting belongs to the translation. */
  show(rect: DOMRect, formatting = true) {
    // The keys come from the command registry, which is filled after the bubble is made.
    for (const [command, control] of this.controls) {
      control.dataset.shortcut = this.shortcut(command);
      control.hidden = !formatting;
    }
    if (formatting) {
      this.bold.setAttribute('aria-pressed', String(document.queryCommandState('bold')));
      this.italic.setAttribute('aria-pressed', String(document.queryCommandState('italic')));
    }
    if (!formatting && !this.note) {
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
      Math.round(rect.top - height - gap >= top ? rect.top - height - gap : rect.bottom + gap) + 'px';
  }
  hide() {
    if (this.shown) this.node.hidePopover();
  }
}
