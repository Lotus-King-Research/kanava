import {el} from './client';
import {motion} from './motion';

/** Accessible labels for icon-only controls, with the shortcut that reaches them. The first appears after
 * half a second; while one is showing, or just after, the next appears at once. */
export function installTooltips() {
  const tip = el('div', 'icon-tooltip');
  tip.id = 'kanava-icon-tooltip';
  tip.role = 'tooltip';
  tip.popover = 'manual';
  document.body.append(tip);
  let target: HTMLElement | null = null;
  let timer = 0,
    warm = 0;
  const hide = () => {
    clearTimeout(timer);
    if (tip.matches(':popover-open')) {
      tip.hidePopover();
      warm = performance.now() + 700;
    }
    if (target) {
      const ids = (target.getAttribute('aria-describedby') ?? '')
        .split(' ')
        .filter(id => id && id !== tip.id);
      if (ids.length) target.setAttribute('aria-describedby', ids.join(' '));
      else target.removeAttribute('aria-describedby');
    }
    target = null;
  };
  const show = (node: HTMLElement) => {
    if (node === target) return;
    hide();
    target = node;
    if (node.title) {
      node.dataset.tooltip = node.title;
      node.removeAttribute('title');
    }
    const instant = performance.now() < warm;
    timer = window.setTimeout(
      () => {
        if (target !== node || !node.isConnected || node.closest('[inert]')) return;
        const text = node.dataset.tooltip || node.getAttribute('aria-label') || node.textContent?.trim();
        if (!text) return;
        tip.replaceChildren(text);
        if (node.dataset.shortcut) tip.append(el('kbd', 'tooltip-keys', node.dataset.shortcut));
        tip.showPopover();
        if (!instant)
          tip.animate({opacity: [0, 1], transform: ['translateY(2px)', 'translateY(0)']}, motion('fast'));
        const rect = node.getBoundingClientRect();
        tip.style.left =
          Math.max(
            8,
            Math.min(rect.left + rect.width / 2 - tip.offsetWidth / 2, innerWidth - tip.offsetWidth - 8)
          ) + 'px';
        tip.style.top =
          (rect.bottom + 8 + tip.offsetHeight < innerHeight
            ? rect.bottom + 8
            : rect.top - tip.offsetHeight - 8) + 'px';
        node.setAttribute(
          'aria-describedby',
          [node.getAttribute('aria-describedby'), tip.id].filter(Boolean).join(' ')
        );
      },
      instant ? 0 : 500
    );
  };
  const control = (event: Event) => {
    // Icon buttons, buttons with a shortcut to teach, and the gutter's state glyph and style tag, which show state without words.
    const target = event.target instanceof Element ? event.target : null,
      node = target?.closest<HTMLElement>('button, .passage-state, .style-tag');
    if (
      node &&
      (node.querySelector('svg') ||
        node.dataset.shortcut ||
        node.classList.contains('glossary-table-close') ||
        node.classList.contains('style-tag')) &&
      !node.closest('[role=menu]')
    )
      return node;
    // Words that say what a column head or a tab's count counts (#420), or what a status line means (weak spots E5, T6).
    return (
      target?.closest<HTMLElement>(
        'th[data-tooltip], .tab-count[data-tooltip]:not([data-tooltip=""]), .rail-earlier-text[data-tooltip]'
      ) ?? null
    );
  };
  document.addEventListener('pointerover', event => {
    const node = control(event);
    if (node) show(node);
  });
  document.addEventListener('pointerout', event => {
    if (target && !target.contains(event.relatedTarget as Node)) hide();
  });
  document.addEventListener('focusin', event => {
    const node = control(event);
    if (node) show(node);
    else hide();
  });
  document.addEventListener('focusout', hide);
  document.addEventListener('pointerdown', hide, true);
  document.addEventListener('keydown', event => {
    if (event.key === 'Escape') hide();
  });
  document.addEventListener('scroll', hide, true);
  window.addEventListener('blur', hide);
}
