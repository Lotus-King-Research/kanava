import {el, report} from './client';
import {motion} from './motion';

/** One row of the palette or the switcher. */
export interface Entry {
  id: string; title: string; section: string; run: () => unknown;
  /** A second line, such as a passage's text or a term's rendering. */
  detail?: string; detailLang?: string; titleLang?: string;
  keys?: string; aliases?: string[];
}
/** A source of entries for a query. Asynchronous sources fill in as they answer. */
export type Source = (query: string, signal: AbortSignal) => Entry[] | Promise<Entry[]>;

/** How well a query matches: every word of the query must appear in a text, and earlier and word-start matches rank higher.
 * The first text is the title; the rest (other words, a group) rank a step lower, and a text the query names exactly ranks first. */
export function score(query: string, ...texts: string[]) {
  const needle = query.trim().toLocaleLowerCase(), words = needle.split(/\s+/).filter(Boolean); if (!words.length) return 1;
  let best = 0;
  texts.forEach((text, index) => {
    const hay = text.toLocaleLowerCase(); let total = 0;
    for (const word of words) {
      const at = hay.indexOf(word); if (at < 0) { total = 0; break; }
      total += at === 0 ? 4 : /[\s·:,(—-]/.test(hay[at - 1]) ? 3 : 1;
    }
    if (total) best = Math.max(best, total + (hay === needle ? 10 : 0) - (index ? 1 : 0), 1);
  });
  return best;
}

/** The command palette (⌘K) and the switcher (⌘P): one field, a list the keyboard drives, Enter to act, Esc to leave. */
export class QuickOpen {
  private node: HTMLDialogElement | null = null;
  get open() { return !!this.node?.open; }
  show(options: {label: string; placeholder: string; sources: Source[]; empty: string; query?: string}) {
    this.node?.close();
    const node = el('dialog', 'quick-open'), field = el('input', 'quick-open-field'), list = el('div', 'quick-open-list'), status = el('p', 'quick-open-status');
    this.node = node; const origin = document.activeElement instanceof HTMLElement ? document.activeElement : null;
    node.setAttribute('aria-label', options.label); field.type = 'text'; field.placeholder = options.placeholder; field.value = options.query ?? ''; field.spellcheck = false; field.autocomplete = 'off';
    field.setAttribute('role', 'combobox'); field.setAttribute('aria-expanded', 'true'); field.setAttribute('aria-autocomplete', 'list'); field.setAttribute('aria-label', options.label);
    list.id = 'quick-open-list-' + crypto.randomUUID(); list.setAttribute('role', 'listbox'); list.setAttribute('aria-label', options.label); field.setAttribute('aria-controls', list.id);
    status.setAttribute('role', 'status'); node.append(field, list, status); document.body.append(node);
    let entries: Entry[] = [], active = 0, ticket = 0, controller = new AbortController(), chosen = false;
    const options_ = () => [...list.querySelectorAll<HTMLElement>('[role=option]')];
    const mark = (index: number) => {
      const all = options_(); if (!all.length) { field.removeAttribute('aria-activedescendant'); return; }
      active = (index + all.length) % all.length;
      all.forEach((option, at) => option.setAttribute('aria-selected', String(at === active)));
      field.setAttribute('aria-activedescendant', all[active].id); all[active].scrollIntoView({block: 'nearest'});
    };
    const render = () => {
      list.replaceChildren(); let section = '', group: HTMLElement = list;
      entries.forEach((entry, index) => {
        if (entry.section !== section) {
          section = entry.section; group = el('div', 'quick-open-group'); group.setAttribute('role', 'group'); group.setAttribute('aria-label', section);
          const heading = el('p', 'quick-open-section', section); heading.setAttribute('aria-hidden', 'true'); group.append(heading); list.append(group);
        }
        const option = el('div', 'quick-open-option'), text = el('span', 'quick-open-text'), title = el('span', 'quick-open-title', entry.title);
        option.id = `${list.id}-${index}`; option.setAttribute('role', 'option'); option.dataset.entry = entry.id; if (entry.titleLang) title.lang = entry.titleLang;
        text.append(title); if (entry.detail) { const detail = el('span', 'quick-open-detail', entry.detail); if (entry.detailLang) detail.lang = entry.detailLang; text.append(detail); }
        option.append(text); if (entry.keys) option.append(el('kbd', 'quick-open-keys', entry.keys));
        option.addEventListener('pointerdown', event => event.preventDefault());
        option.addEventListener('click', () => void choose(index));
        option.addEventListener('pointermove', () => { if (active !== index) mark(index); });
        group.append(option);
      });
      mark(Math.min(active, entries.length - 1));
      status.textContent = entries.length ? `${entries.length} ${entries.length === 1 ? 'result' : 'results'}` : options.empty;
      list.hidden = !entries.length;
    };
    const search = () => {
      const query = field.value.trim(), serial = ++ticket; controller.abort(); controller = new AbortController(); const signal = controller.signal;
      const parts: Entry[][] = options.sources.map(() => []); active = 0;
      const merge = () => { if (serial === ticket) { entries = parts.flat(); render(); } };
      options.sources.forEach((source, index) => {
        const answer = source(query, signal);
        if (Array.isArray(answer)) { parts[index] = answer; return; }
        status.textContent = 'Searching…';
        void answer.then(found => { if (!signal.aborted) { parts[index] = found; merge(); } }).catch(error => { if (!signal.aborted) report(error); });
      });
      merge();
    };
    // Focus goes back where it was before the entry runs, so an entry that opens something can move it on.
    // (The close event comes later, so it must not move focus again.)
    const choose = async (index: number) => {
      const entry = entries[index]; if (!entry || chosen) return; chosen = true;
      node.close(); if (origin?.isConnected) origin.focus({preventScroll: true}); await entry.run();
    };
    field.addEventListener('input', () => { active = 0; search(); });
    field.addEventListener('keydown', event => {
      if (event.isComposing) return;
      if (event.key === 'ArrowDown' || event.key === 'ArrowUp') { event.preventDefault(); mark(active + (event.key === 'ArrowDown' ? 1 : -1)); }
      else if (event.key === 'PageDown' || event.key === 'PageUp') { event.preventDefault(); mark(active + (event.key === 'PageDown' ? 8 : -8)); }
      else if (event.key === 'Enter') { event.preventDefault(); void choose(active).catch(report); }
    });
    node.addEventListener('click', event => { if (event.target === node) node.close(); });
    node.addEventListener('close', () => {
      controller.abort(); node.remove(); if (this.node === node) this.node = null;
      if (!chosen && origin?.isConnected) origin.focus({preventScroll: true});
    });
    node.showModal(); field.focus(); field.select(); search();
    node.animate({opacity: [0, 1], transform: ['translateY(-4px)', 'translateY(0)']}, motion('fast'));
    return node;
  }
  close() { this.node?.close(); }
}
