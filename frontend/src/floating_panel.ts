import {el} from './client';
import {motion} from './motion';
// Whether the last input was the pointer: a menu opened by a click starts at its first item without the keyboard's ring.
let pointerLast = false;
addEventListener(
  'pointerdown',
  () => {
    pointerLast = true;
  },
  true
);
addEventListener(
  'keydown',
  () => {
    pointerLast = false;
  },
  true
);
/** A light-dismiss surface in the top layer, never clipped by the single-row toolbar. */
export class FloatingPanel {
  readonly body = el('div', 'floating-panel');
  open = false;
  private epoch = 0;
  private motion?: Animation;
  private observer = new ResizeObserver(() => this.position());
  constructor(
    readonly trigger: HTMLButtonElement,
    label: string,
    readonly menu = false
  ) {
    this.body.popover = 'manual';
    this.body.id = 'panel-' + crypto.randomUUID();
    this.body.setAttribute('role', menu ? 'menu' : 'dialog');
    this.body.setAttribute('aria-label', label);
    trigger.setAttribute('aria-haspopup', menu ? 'menu' : 'dialog');
    trigger.setAttribute('aria-controls', this.body.id);
    trigger.setAttribute('aria-expanded', 'false');
    document.body.append(this.body);
    this.observer.observe(this.body);
    this.body.addEventListener('kanava:navigate', () => {
      void this.set(false, true);
    });
  }
  private position = () => {
    if (!this.open) return;
    const r = this.trigger.getBoundingClientRect(),
      w = this.body.offsetWidth,
      h = this.body.offsetHeight;
    this.body.style.left = Math.max(8, Math.min(r.right - w, innerWidth - w - 8)) + 'px';
    // Under its control; above it when there is no room under it, so a control at the foot stays in view.
    const above = r.bottom + 8 + h > innerHeight - 8 && r.top - 8 - h >= 8;
    this.body.style.top =
      (above ? r.top - 8 - h : Math.min(r.bottom + 8, Math.max(8, innerHeight - h - 8))) + 'px';
  };
  private outside = (event: PointerEvent) => {
    if (!this.body.contains(event.target as Node) && !this.trigger.contains(event.target as Node))
      void this.set(false);
  };
  private key = (event: KeyboardEvent) => {
    if (!this.open) return;
    if (event.key === 'Escape') {
      event.preventDefault();
      event.stopImmediatePropagation();
      void this.set(false, true);
      return;
    }
    if (this.menu && event.key === 'Tab') {
      void this.set(false);
      return;
    }
    if (!this.menu || !['ArrowDown', 'ArrowUp', 'Home', 'End'].includes(event.key)) return;
    const items = [
      ...this.body.querySelectorAll<HTMLButtonElement>(
        ':is([role=menuitem],[role=menuitemradio],[role=menuitemcheckbox]):not(:disabled)'
      )
    ];
    if (!items.length) return;
    event.preventDefault();
    const at = items.indexOf(document.activeElement as HTMLButtonElement);
    const next =
      event.key === 'Home'
        ? 0
        : event.key === 'End'
          ? items.length - 1
          : (at + (event.key === 'ArrowDown' ? 1 : -1) + items.length) % items.length;
    items[next].focus();
  };
  async set(open: boolean, focus = false) {
    const ticket = ++this.epoch;
    const visible = this.body.matches(':popover-open');
    const opacity = visible ? getComputedStyle(this.body).opacity : '0';
    const transform = visible ? getComputedStyle(this.body).transform : 'translateY(-4px)';
    this.motion?.cancel();
    this.open = open;
    this.trigger.setAttribute('aria-expanded', String(open));
    this.body.inert = !open;
    if (open && !visible) this.body.showPopover();
    this.position();
    document.removeEventListener('pointerdown', this.outside, true);
    document.removeEventListener('keydown', this.key, true);
    window.removeEventListener('resize', this.position);
    if (open) {
      document.addEventListener('pointerdown', this.outside, true);
      document.addEventListener('keydown', this.key, true);
      window.addEventListener('resize', this.position);
    }
    if (
      !open &&
      focus &&
      this.trigger.isConnected &&
      (this.body.contains(document.activeElement) || document.activeElement === document.body)
    )
      this.trigger.focus({preventScroll: true});
    if (!visible && !open) return;
    this.body.style.opacity = open ? '1' : '0';
    this.body.style.transform = open ? 'none' : 'translateY(-4px)';
    this.motion = this.body.animate(
      {
        opacity: [Number(opacity), open ? 1 : 0],
        transform: [transform, open ? 'translateY(0)' : 'translateY(-4px)']
      },
      motion()
    );
    // A menu of actions starts at its first; a menu of choices at the one chosen.
    if (open && focus)
      (
        this.body.querySelector<HTMLElement>('[role=menuitem]:not(:disabled)') ??
        this.body.querySelector<HTMLElement>('[role=menuitemradio][aria-checked=true]') ??
        this.body.querySelector<HTMLElement>('input, select, button') ??
        this.body
      ).focus({preventScroll: true, focusVisible: !pointerLast} as FocusOptions);
    try {
      await this.motion.finished;
    } catch {
      return;
    }
    if (ticket !== this.epoch) return;
    if (!open) {
      if (this.body.matches(':popover-open')) this.body.hidePopover();
    }
  }
  toggle() {
    return this.set(!this.open, true);
  }
  dispose() {
    this.epoch++;
    this.observer.disconnect();
    this.motion?.cancel();
    document.removeEventListener('pointerdown', this.outside, true);
    document.removeEventListener('keydown', this.key, true);
    window.removeEventListener('resize', this.position);
    this.body.remove();
  }
}
