import {el} from './client';

const easing = 'cubic-bezier(.22, 1, .36, 1)';
const duration = () => matchMedia('(prefers-reduced-motion: reduce)').matches ? 0 : 240;

/** Animate measured geometry, not max-height guesses. ResizeObserver moves the
 * following virtual rows on each frame, preserving a single continuous surface. */
export class PairDisclosure {
  readonly node = el('div', 'pair-disclosure');
  readonly content = el('div', 'pair-disclosure-content');
  open = false; private epoch = 0; private animation?: Animation; private height = 0;
  private observer = new ResizeObserver(() => {
    if (this.open && this.node.isConnected && Math.abs(this.content.getBoundingClientRect().height - this.height) > .5) void this.set(true);
  });
  constructor(id: string) {this.node.id = id; this.node.hidden = true; this.node.append(this.content); this.observer.observe(this.content);}
  async set(open: boolean) {
    const ticket = ++this.epoch;
    const from = this.node.hidden ? 0 : this.node.getBoundingClientRect().height;
    const opacity = this.node.hidden ? 0 : Number(getComputedStyle(this.node).opacity);
    this.animation?.cancel(); this.open = open; this.node.hidden = false; this.node.inert = !open;
    this.node.setAttribute('aria-hidden', String(!open)); this.node.dataset.open = String(open); this.node.dataset.animating = 'true';
    const to = open ? this.content.getBoundingClientRect().height : 0; this.height = to;
    this.node.style.height = `${to}px`; this.node.style.opacity = open ? '1' : '0';
    this.animation = this.node.animate({height: [`${from}px`, `${to}px`], opacity: [opacity, open ? 1 : 0]}, {duration: duration(), easing});
    try {await this.animation.finished;} catch {return;}
    if (ticket !== this.epoch) return;
    this.node.style.height = `${to}px`; this.node.hidden = !open;
    delete this.node.dataset.animating;
  }
  async settled() {
    while (this.animation) {
      const current = this.animation;
      try {await current.finished;} catch { /* Retargeted or reversed motion. */ }
      if (current === this.animation) return;
    }
  }
  dispose() {this.epoch++; this.observer.disconnect(); this.animation?.cancel(); this.node.remove();}
}

/** The inspector's content keeps its natural width while its outer track opens.
 * No scaled text, overshoot, delayed visibility timers, or focus stealing. */
export class InspectorMotion {
  readonly shell = el('div', 'inspector-shell');
  open = false; private epoch = 0; private track?: Animation; private ink?: Animation;
  private width = 0;
  constructor(readonly panel: HTMLElement, private before: () => void, private edge: 'left' | 'right' = 'right') {
    this.shell.hidden = true; this.shell.append(panel);
    new ResizeObserver(() => {
      if (this.open && Math.abs(panel.getBoundingClientRect().width - this.width) > 1) void this.set(true);
    }).observe(panel);
  }
  async set(open: boolean) {
    const ticket = ++this.epoch; this.before();
    const from = this.shell.hidden ? 0 : this.shell.getBoundingClientRect().width;
    const opacity = this.panel.hidden ? 0 : Number(getComputedStyle(this.panel).opacity);
    const away = this.edge === 'left' ? 'translateX(-8px)' : 'translateX(8px)';
    const transform = this.panel.hidden ? away : getComputedStyle(this.panel).transform;
    this.track?.cancel(); this.ink?.cancel(); this.open = open;
    this.shell.hidden = false; this.panel.hidden = false; this.panel.inert = !open;
    this.shell.dataset.open = String(open);
    this.width = this.panel.getBoundingClientRect().width;
    const overlay = matchMedia('(max-width: 1200px)').matches;
    this.shell.style.width = (open || overlay ? this.width : 0) + 'px';
    this.panel.style.opacity = open ? '1' : '0';
    this.track = this.shell.animate({width: [`${overlay ? this.width : from}px`, `${open || overlay ? this.width : 0}px`]}, {duration: duration(), easing});
    this.ink = this.panel.animate({opacity: [opacity, open ? 1 : 0], transform: [transform, open ? 'translateX(0)' : away]}, {duration: duration(), easing});
    try {await this.track.finished;} catch {return;}
    if (ticket === this.epoch) {this.shell.hidden = !open; this.panel.hidden = !open;}
  }
}
