import {el} from './client';
import {iconButton} from './navigation_icons';

/** Formatting for a selection in a translation. It appears over the selection instead of living in
 * the toolbar as buttons that are disabled whenever the caret is elsewhere. The buttons take no
 * focus, so the selection stays; ⌘B, ⌘I and ⌘K do the same from the keyboard. */
export class SelectionBubble {
  readonly node = el('div', 'selection-bubble');
  private readonly bold; private readonly italic; private readonly controls = new Map<'bold' | 'italic' | 'link', HTMLButtonElement>();
  constructor(format: (command: 'bold' | 'italic' | 'link') => void, private readonly shortcut: (command: 'bold' | 'italic' | 'link') => string) {
    this.node.setAttribute('role', 'toolbar'); this.node.setAttribute('aria-label', 'Formatting'); this.node.popover = 'manual';
    const make = (command: 'bold' | 'italic' | 'link', label: string) => {
      const control = iconButton(command, label, () => format(command)); control.tabIndex = -1; this.controls.set(command, control);
      control.addEventListener('mousedown', event => event.preventDefault()); return control;
    };
    this.bold = make('bold', 'Bold'); this.italic = make('italic', 'Italic');
    this.bold.setAttribute('aria-pressed', 'false'); this.italic.setAttribute('aria-pressed', 'false');
    this.node.append(this.bold, this.italic, make('link', 'Link')); document.body.append(this.node);
  }
  get shown() { return this.node.matches(':popover-open'); }
  /** Places the bubble above the selection, or below it when there is no room under the bar. */
  show(rect: DOMRect) {
    // The keys come from the command registry, which is filled after the bubble is made.
    for (const [command, control] of this.controls) control.dataset.shortcut = this.shortcut(command);
    this.bold.setAttribute('aria-pressed', String(document.queryCommandState('bold'))); this.italic.setAttribute('aria-pressed', String(document.queryCommandState('italic')));
    if (!this.shown) this.node.showPopover();
    const width = this.node.offsetWidth, height = this.node.offsetHeight, gap = 8, top = Math.max(0, document.querySelector('.app-bar')?.getBoundingClientRect().bottom ?? 0) + gap;
    this.node.style.left = Math.round(Math.max(gap, Math.min(rect.left + rect.width / 2 - width / 2, innerWidth - width - gap))) + 'px';
    this.node.style.top = Math.round(rect.top - height - gap >= top ? rect.top - height - gap : rect.bottom + gap) + 'px';
  }
  hide() { if (this.shown) this.node.hidePopover(); }
}
