import {api, button, details, el, report} from './client';
import {iconButton} from './navigation_icons';
import {PairDisclosure} from './surface_motion';
import {renderText} from './text';
import {timestamp} from './dates';
import {eventNode, type HistoryEvent} from './passage_history';
import {revisionAuthor} from './labels';
import type {Mark} from './types';

interface Version {
  record_id: string;
  cursor: number;
  version: number;
  kind: 'draft' | 'accepted';
  text: string;
  text_sha256: string;
  timestamp: string;
  author: string;
  saved_by: string;
  /** Another person who wrote or saved it, in a shared project: their username, or null once they can no longer open the project (#400). */
  author_username?: string | null;
  saved_by_username?: string | null;
  activity: string;
  text_changed: boolean;
  current: boolean;
  marks: Mark[];
  accepted_revision?: number | null;
}
interface Page {
  items: Version[];
  total: number;
  current_id: string | null;
  edition_name: string;
  next_before: number | null;
}
/** What the History tab can do beyond reading: restore an accepted revision as a new draft (main.ts). */
export interface HistoryHost {
  restore?: (revision: number) => Promise<void>;
}

/** The passage inspector's History tab: one timeline, newest first, of every saved version (drafts, autosaves and
 * accepted revisions) with the review rounds, carried wording, settled suggestions and Ready placed among them by time.
 * Viewing and copying never touch translation or Ready state; restoring makes a new draft. */
export class TranslationVersionsPane {
  readonly root = el('section', 'pane-section version-inspector');
  private scroll = el('div', 'version-scroll');
  private list = el('div', 'version-list');
  private status = el('p', 'version-status');
  private context = el('p', 'pane-context version-context');
  private more = button('Older versions', () => this.loadOlder(), 'quiet version-more');
  private fresh = button('New versions · show latest', () => this.refresh(), 'quiet version-fresh');
  private items = new Map<string, {value: Version; node: HTMLElement; comparison: PairDisclosure}>();
  private events: HistoryEvent[] = [];
  private eventNodes = new Map<string, HTMLElement>();
  private help = new PairDisclosure('version-help');
  private alive = true;
  private ticket = 0;
  private loading = false;
  private timer = 0;
  private before: number | null = null;
  private total = 0;
  private latest = 0;
  private endpoint: string;
  constructor(
    readonly editionId: string,
    readonly segmentId: number,
    private host: HistoryHost = {}
  ) {
    this.endpoint = `/editions/${editionId}/segments/${segmentId}/versions`;
    this.root.id = 'translation-versions';
    this.root.setAttribute('aria-label', 'Translation versions');
    const heading = el('div', 'pane-section-header version-pane-header'),
      title = el('h3', 'pane-section-label', 'Timeline'),
      tools = el('div', 'pane-actions version-pane-tools');
    tools.role = 'group';
    tools.setAttribute('aria-label', 'Version history actions');
    const info = iconButton('info', 'About versions', async () => {
      const open = !this.help.open;
      info.setAttribute('aria-expanded', String(open));
      await this.help.set(open);
    });
    info.setAttribute('aria-controls', this.help.node.id);
    info.setAttribute('aria-expanded', 'false');
    tools.append(info);
    heading.append(title, tools);
    this.help.content.append(
      el(
        'p',
        '',
        'History includes saved edits, undo, AI changes, accepted revisions and review rounds, newest first.'
      ),
      el('p', '', 'Authorship, saving, and acceptance are recorded separately.'),
      el('p', '', 'Details show the text fingerprint. Hover a timestamp for the exact time.')
    );
    this.status.role = 'status';
    this.status.textContent = 'Loading saved versions…';
    this.fresh.hidden = true;
    this.more.hidden = true;
    this.scroll.append(this.help.node, this.context, this.status, this.fresh, this.list, this.more);
    this.root.append(heading, this.scroll);
  }
  async mount() {
    try {
      await this.refresh();
    } finally {
      this.poll();
    }
  }
  private clear() {
    for (const item of this.items.values()) item.comparison.dispose();
    this.items.clear();
    this.eventNodes.clear();
    this.list.replaceChildren();
  }
  /** The passage's other events, placed among the versions by time once the versions around them are shown. */
  setEvents(events: HistoryEvent[]) {
    this.events = events;
    this.arrange();
  }
  private arrange() {
    const versions = [...this.items.values()].sort((a, b) => b.value.cursor - a.value.cursor),
      oldest = versions.at(-1)?.value.timestamp ?? '';
    const events = this.events
      .filter(event => this.before === null || !oldest || event.time >= oldest)
      .sort((a, b) => (a.time > b.time ? -1 : a.time < b.time ? 1 : 0));
    const nodes: HTMLElement[] = [];
    let next = 0;
    const place = (event: HistoryEvent) => {
      let node = this.eventNodes.get(event.key);
      if (!node) {
        node = eventNode(event, time => timestamp(time, 'conv-time'));
        this.eventNodes.set(event.key, node);
      }
      nodes.push(node);
    };
    for (const item of versions) {
      while (next < events.length && events[next].time > item.value.timestamp) place(events[next++]);
      nodes.push(item.node);
    }
    while (next < events.length) place(events[next++]);
    const shown = new Set(nodes);
    for (const [key, node] of this.eventNodes)
      if (!shown.has(node)) {
        node.remove();
        this.eventNodes.delete(key);
      }
    nodes.forEach((node, position) => {
      if (this.list.children[position] !== node)
        this.list.insertBefore(node, this.list.children[position] ?? null);
    });
  }
  private async copy(text: string, label: string) {
    await navigator.clipboard.writeText(text);
    this.status.textContent = label + ' copied';
  }
  private card(value: Version) {
    const node = el('article', 'pane-section version-entry');
    node.dataset.version = value.record_id;
    node.dataset.ordinal = String(value.version);
    const heading = el('div', 'version-entry-heading'),
      name = el('h3', '', `Version ${value.version}`),
      badge = el('span', 'version-current', 'Current');
    badge.hidden = !value.current;
    heading.append(name, badge);
    const time = timestamp(value.timestamp, 'version-time');
    const author = revisionAuthor(value.author, value.author_username),
      saver = revisionAuthor(value.saved_by, value.saved_by_username);
    const attribution = el('p', 'version-author', author);
    attribution.dataset.role = value.author;
    // An accepted revision says its number, as the review events among the versions do.
    const named =
      value.kind === 'accepted' && value.accepted_revision && value.activity === 'Accepted revision'
        ? `Accepted revision ${value.accepted_revision}`
        : value.activity;
    const activity = el('p', 'version-activity', named + (value.text_changed ? '' : ' · text unchanged'));
    if (saver !== author) activity.append(document.createTextNode(` · saved by ${saver}`));
    const text = el('div', 'version-text');
    renderText(text, value.text, value.marks);
    if (!value.text) text.append(el('span', 'version-empty', 'Empty translation'));
    // The fingerprint is there for checking, behind Details, not at eye level (S5).
    const code = el('code', '', value.text_sha256);
    code.setAttribute('aria-label', `SHA-256 of version ${value.version}`);
    const hashText = el('div', 'version-hash-text');
    hashText.append(el('span', 'version-hash-label', 'SHA-256'), code);
    const fingerprint = el('div', 'version-hash');
    fingerprint.append(
      hashText,
      iconButton('copy', 'Copy version hash', () => this.copy(value.text_sha256, 'Hash'))
    );
    const hash = details([fingerprint]);
    hash.classList.add('version-details');
    const actions = el('div', 'version-entry-actions');
    actions.role = 'group';
    actions.setAttribute('aria-label', `Version ${value.version} actions`);
    const comparison = new PairDisclosure('version-compare-' + value.record_id);
    let fetched = false;
    const compare = iconButton('history', 'Compare with previous version', async () => {
      const open = !comparison.open;
      compare.setAttribute('aria-expanded', String(open));
      const moving = comparison.set(open);
      if (open && !fetched) {
        comparison.content.replaceChildren(el('p', 'muted', 'Loading previous version…'));
        try {
          const result = await api<{previous: Version | null}>(
            this.endpoint + '/' + value.record_id + '/comparison'
          );
          if (!this.alive || !node.isConnected) return;
          const old = result.previous;
          comparison.content.replaceChildren();
          if (old) {
            comparison.content.append(
              el('p', 'version-compare-label', `Previous · version ${old.version}`),
              el('div', 'version-text', old.text || 'Empty translation')
            );
            comparison.content.append(
              el('p', 'version-compare-label', old.text === value.text ? 'Text unchanged' : 'This version'),
              el('div', 'version-text', value.text || 'Empty translation')
            );
          }
          fetched = true;
        } catch (error) {
          comparison.content.replaceChildren(
            el('p', 'muted', 'Could not load the comparison. Close and reopen to retry.')
          );
          report(error);
        }
      }
      await moving;
    });
    compare.disabled = value.version === 1;
    compare.setAttribute('aria-expanded', 'false');
    compare.setAttribute('aria-controls', comparison.node.id);
    actions.append(
      compare,
      iconButton('copy', 'Copy version text', () => this.copy(value.text, 'Translation'))
    );
    // An earlier accepted revision can come back as a new draft; nothing it replaced is lost. The current version is
    // already the text, so it offers no restore (cohesion C6).
    const restore = this.host.restore,
      revision = value.accepted_revision;
    if (value.kind === 'accepted' && restore && revision) {
      const back = button(
        'Restore as a new draft',
        async () => {
          await restore(revision);
        },
        'quiet version-restore'
      );
      back.hidden = !!value.current;
      actions.append(back);
    }
    node.append(heading, time, attribution, activity, text, hash, actions, comparison.node);
    return {value, node, comparison};
  }
  private insert(page: Page) {
    for (const value of page.items)
      if (!this.items.has(value.record_id)) {
        const item = this.card(value);
        this.items.set(value.record_id, item);
      }
    const ordered = [...this.items.values()].sort((a, b) => b.value.cursor - a.value.cursor);
    for (const item of ordered) {
      const current = item.value.record_id === page.current_id;
      item.node.querySelector<HTMLElement>('.version-current')!.hidden = !current;
      const back = item.node.querySelector<HTMLElement>('.version-restore');
      if (back) back.hidden = current;
    }
    this.total = page.total;
    this.latest = ordered[0]?.value.cursor ?? 0;
    this.context.textContent = page.edition_name;
    this.status.textContent = `${page.total} saved ${page.total === 1 ? 'version' : 'versions'} · autosaves included`;
  }
  async refresh() {
    const ticket = ++this.ticket;
    this.loading = true;
    this.more.disabled = true;
    this.root.setAttribute('aria-busy', 'true');
    try {
      const page = await api<Page>(this.endpoint);
      if (!this.alive || ticket !== this.ticket) return;
      this.clear();
      this.insert(page);
      this.before = page.next_before;
      this.arrange();
      this.more.hidden = this.before === null;
      this.fresh.hidden = true;
      if (!page.total)
        this.list.append(el('p', 'pane-empty version-empty', 'No saved translation for this passage.'));
    } catch (error) {
      if (this.alive && ticket === this.ticket)
        this.status.textContent = 'Could not load versions. Kanava tries again shortly.';
      throw error;
    } finally {
      if (ticket === this.ticket) {
        this.loading = false;
        this.more.disabled = false;
        this.root.removeAttribute('aria-busy');
      }
    }
  }
  private async loadOlder() {
    // Busy while the older page loads, as on a refresh: what is shown is about to grow.
    if (this.loading || this.before === null) return;
    const ticket = ++this.ticket;
    this.loading = true;
    this.more.disabled = true;
    this.root.setAttribute('aria-busy', 'true');
    try {
      const page = await api<Page>(this.endpoint + '?before=' + this.before);
      if (!this.alive || ticket !== this.ticket) return;
      this.insert(page);
      this.before = page.next_before;
      this.arrange();
      this.more.hidden = this.before === null;
    } finally {
      if (ticket === this.ticket) {
        this.loading = false;
        this.more.disabled = false;
        this.root.removeAttribute('aria-busy');
      }
    }
  }
  private poll() {
    clearTimeout(this.timer);
    this.timer = window.setTimeout(async () => {
      if (!this.alive || !this.root.isConnected || this.root.closest('[hidden]')) return;
      try {
        if (!this.loading) {
          const ticket = this.ticket;
          const page = await api<Page>(this.endpoint + '?limit=1');
          if (!this.alive) return;
          if (
            ticket === this.ticket &&
            !this.loading &&
            page.items[0]?.cursor !== this.latest &&
            page.total !== this.total
          ) {
            const selection = getSelection();
            const selecting =
              !!selection &&
              !selection.isCollapsed &&
              !!selection.anchorNode &&
              this.root.contains(selection.anchorNode);
            if (
              (this.root.closest('.pane-body')?.scrollTop ?? 0) < 4 &&
              !this.list.contains(document.activeElement) &&
              !selecting &&
              !this.help.open &&
              ![...this.items.values()].some(item => item.comparison.open)
            )
              await this.refresh();
            else {
              this.fresh.textContent = `${Math.max(1, page.total - this.total)} newer ${page.total - this.total === 1 ? 'version' : 'versions'} · show latest`;
              this.fresh.hidden = false;
            }
          }
        }
      } catch {
        /* A transient polling failure does not replace the visible history. */
      }
      this.poll();
    }, 1800);
  }
  dispose() {
    this.alive = false;
    this.ticket++;
    clearTimeout(this.timer);
    this.help.dispose();
    this.clear();
    this.root.remove();
  }
}
