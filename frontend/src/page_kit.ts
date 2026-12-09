import {button, el, operation} from './client';
import {PairDisclosure} from './surface_motion';

/** The page kit's sections (coherence review A1–A5): what a place or pane is made of, so each is put together the same
 * way. Actions are in client.ts (actionBar, apart, emptyState); headings take their roles from base.css. */

/** A part of a place or pane: its group label, its own tools beside it, then what it holds. */
export function paneSection(label: string, actions: HTMLElement[] = [], className = '') {
  const node = el('section', `pane-section ${className}`.trim()),
    heading = el('div', 'pane-section-header');
  heading.append(el('h3', 'pane-section-label', label));
  if (actions.length) {
    const tools = el('div', 'pane-section-tools');
    tools.role = 'group';
    tools.setAttribute('aria-label', `${label} actions`);
    tools.append(...actions);
    heading.append(tools);
  }
  node.append(heading);
  return node;
}

/** What a section holds, drawn again: everything after its heading is replaced. */
export function fillSection(section: HTMLElement, ...nodes: (Node | null | undefined | false)[]) {
  for (const child of [...section.children]) if (!child.matches('.pane-section-header')) child.remove();
  for (const node of nodes) if (node) section.append(node);
}

/** Advanced and the like: a named toggle that opens what it holds beneath it (surface_motion.ts animates it). */
export function disclosure(label: string, body: HTMLElement, className = '') {
  const box = el('div', `glossary-disclosure ${className}`.trim()),
    panel = new PairDisclosure('disclosure-' + operation());
  const toggle = button(
    label,
    () => {
      const open = !panel.open;
      toggle.setAttribute('aria-expanded', String(open));
      return panel.set(open);
    },
    'quiet disclosure-toggle glossary-disclosure-toggle'
  );
  toggle.setAttribute('aria-label', label);
  toggle.setAttribute('aria-expanded', 'false');
  toggle.setAttribute('aria-controls', panel.node.id);
  panel.content.append(body);
  box.append(toggle, panel.node);
  return {box, panel, toggle};
}
