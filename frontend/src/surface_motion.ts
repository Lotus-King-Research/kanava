import {el} from './client';
import {motion} from './motion';

/** Animate measured geometry, not max-height guesses. ResizeObserver moves the
 * following virtual rows on each frame, preserving a single continuous surface. */
export class PairDisclosure {
  readonly node = el('div', 'pair-disclosure');
  readonly content = el('div', 'pair-disclosure-content');
  open = false;
  private epoch = 0;
  private animation?: Animation;
  private height = 0;
  private observer = new ResizeObserver(() => {
    if (
      this.open &&
      this.node.isConnected &&
      Math.abs(this.content.getBoundingClientRect().height - this.height) > 0.5
    )
      void this.set(true);
  });
  constructor(id: string) {
    this.node.id = id;
    this.node.hidden = true;
    this.node.append(this.content);
    this.observer.observe(this.content);
  }
  async set(open: boolean) {
    const ticket = ++this.epoch;
    const from = this.node.hidden ? 0 : this.node.getBoundingClientRect().height;
    const opacity = this.node.hidden ? 0 : Number(getComputedStyle(this.node).opacity);
    this.animation?.cancel();
    this.open = open;
    this.node.hidden = false;
    this.node.inert = !open;
    this.node.setAttribute('aria-hidden', String(!open));
    this.node.dataset.open = String(open);
    this.node.dataset.animating = 'true';
    const to = open ? this.content.getBoundingClientRect().height : 0;
    this.height = to;
    this.node.style.height = `${to}px`;
    this.node.style.opacity = open ? '1' : '0';
    this.animation = this.node.animate(
      {height: [`${from}px`, `${to}px`], opacity: [opacity, open ? 1 : 0]},
      motion('slow')
    );
    try {
      await this.animation.finished;
    } catch {
      return;
    }
    if (ticket !== this.epoch) return;
    this.node.style.height = `${to}px`;
    this.node.hidden = !open;
    delete this.node.dataset.animating;
  }
  async settled() {
    while (this.animation) {
      const current = this.animation;
      try {
        await current.finished;
      } catch {
        /* Retargeted or reversed motion. */
      }
      if (current === this.animation) return;
    }
  }
  dispose() {
    this.epoch++;
    this.observer.disconnect();
    this.animation?.cancel();
    this.node.remove();
  }
}

/** The inspector slides and fades in; nothing animates a width. Docked, it takes its column at
 * once, and the text block, whose width never changes, glides to its new place (a FLIP of
 * its offset). Leaving, it stops taking space at once and fades where it was. */
export class InspectorMotion {
  readonly shell = el('div', 'inspector-shell');
  open = false;
  private epoch = 0;
  private ink?: Animation;
  /** `changed` lets the frame follow the inspector (PaneLayout.open): where it cannot dock beside the full text block, the
   * block makes room for it while it is open rather than being covered (coherence review Q8). */
  constructor(
    readonly panel: HTMLElement,
    private before: () => void,
    private text: () => HTMLElement | null,
    private changed?: (open: boolean) => void
  ) {
    this.shell.hidden = true;
    this.shell.append(panel);
  }
  async set(open: boolean) {
    if (open === this.open) return;
    const ticket = ++this.epoch;
    this.before();
    const block = this.text(),
      from = block?.getBoundingClientRect().left ?? 0;
    const opacity = this.panel.hidden ? 0 : Number(getComputedStyle(this.panel).opacity);
    const transform = this.panel.hidden ? 'translateX(16px)' : getComputedStyle(this.panel).transform;
    this.ink?.cancel();
    this.open = open;
    this.shell.hidden = false;
    this.panel.hidden = false;
    this.panel.inert = !open;
    this.shell.dataset.open = String(open);
    this.shell.toggleAttribute('data-leaving', !open);
    this.changed?.(open);
    this.panel.style.opacity = open ? '1' : '0';
    const to = block?.getBoundingClientRect().left ?? 0;
    if (block && Math.abs(from - to) > 0.5)
      block.animate({transform: [`translateX(${from - to}px)`, 'none']}, motion('slow'));
    this.ink = this.panel.animate(
      {
        opacity: [opacity, open ? 1 : 0],
        transform: [
          transform === 'none' ? 'translateX(0)' : transform,
          open ? 'translateX(0)' : 'translateX(16px)'
        ]
      },
      motion('slow')
    );
    try {
      await this.ink.finished;
    } catch {
      return;
    }
    if (ticket === this.epoch && !open) {
      this.shell.hidden = true;
      this.panel.hidden = true;
      this.shell.removeAttribute('data-leaving');
    }
  }
}
