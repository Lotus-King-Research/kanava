import {api, button, el, input, report, retryRead} from './client';
import {timestamp} from './dates';
import {editionCounts, interacting, LibraryDetails, n, pair, selected, type Summary} from './library_details';
import {iconButton, setIcon} from './navigation_icons';
import {describe, type TextStatus} from './processing_status';
import {ProjectReady} from './project_ready';
import type {Project} from './types';

type Show = 'active' | 'waiting' | 'archived' | 'all';
type Order = 'activity' | 'title' | 'notes';
interface Page {
  entries: Project[];
  total: number;
  next_offset: number | null;
  counts: Partial<Record<Show, number>>;
  open_notes: number;
  order: Order;
  show: Show;
}
/** One text and edition with passages that are yours to settle (GET /api/library/waiting). */
interface WaitingText {
  project_id: string;
  title: string;
  title_en: string | null;
  translation_edition_id: string;
  edition_name: string;
  target_language: string;
  count: number;
  segment_id: number;
}
interface Waiting {
  texts: WaitingText[];
  complete: boolean;
  passages: number;
  projects: number;
}
interface Place extends TextStatus {
  place: {translation_edition_id: string | null; view: 'editor' | 'reader'; segment_id: number | null};
}
export interface LibraryHost {
  /** Opens a text where the translator left it. */
  open(id: string, reopen?: boolean): Promise<void>;
  /** Restores native focus after a successful import closes its nested dialogs. */
  focusOpened?(): void;
  /** Starts a new project. */
  create(): unknown;
  /** Opens one project's settings. */
  settings(id: string): unknown;
  /** Texts opened most recently first, for Continue. */
  recent(): string[];
  /** Opens a text at a passage in an edition, at its Review: where Waiting for you sends the translator. */
  openPassage?(project: string, edition: string, segment: number): Promise<void>;
}
interface Row {
  project: Project;
  node: HTMLTableRowElement;
  editions: HTMLTableRowElement[];
  detail: HTMLTableRowElement;
  details: LibraryDetails;
  plus: HTMLButtonElement;
  chevron: HTMLButtonElement;
  open: HTMLButtonElement;
  approval: ProjectReady;
  summary: Summary | null;
  signature: string;
}
const SHOWS: [Show, string][] = [
  ['active', 'Active'],
  ['waiting', 'Waiting for you'],
  ['archived', 'Archived'],
  ['all', 'All']
];
const ORDERS: [Order, string][] = [
  ['activity', 'Last activity'],
  ['title', 'Title'],
  ['notes', 'Open notes']
];
/** Editions, project, translated, accepted, Ready, waiting, open notes, processing & attention, last activity, actions. */
const COLUMNS = 10;
const short = (name: string) => (/^(readable|word) translation$/i.test(name) ? name.split(' ')[0] : name);
const tibetan = (text: string) => /[ༀ-࿿]/u.test(text);
const share = (value: number, total: number) =>
  total ? `${Math.round((value / total) * 1000) / 10}%` : '0%';
/** Ready, accepted and with text in one bar, in that order; the numbers beside it say the same. */
function meter(ready: number, accepted: number, withText: number, total: number) {
  const bar = el('span', 'ledger-meter');
  bar.setAttribute('aria-hidden', 'true');
  bar.style.setProperty('--ready', share(ready, total));
  bar.style.setProperty('--accepted', share(accepted, total));
  bar.style.setProperty('--text', share(withText, total));
  return bar;
}
const cells = () => Array.from({length: COLUMNS}, () => el('td'));
/** What waits for you, by its unit (#421): an edition's passages, or a project's translations, one for each passage in
 * each current edition, so a passage is never counted twice as "passages". */
const waits = (count: number, unit: 'passage' | 'translation' = 'passage') =>
  `${n(count)} ${unit}${count === 1 ? ' waits' : 's wait'} for you`;

/** The Library (one view, 5 Dec 2026): a ledger of every project, summed across its current editions, with each
 * edition a + away and the project's details behind its chevron. The backend pages, orders, filters and counts
 * (GET /api/library) and supplies every number (GET /api/library/desk?overview=true); this view only lays them out. */
export class LibraryBrowser {
  private search = input('', 'Search projects by title, author or text…');
  private shows = el('div', 'segmented library-show');
  private order = el('select', 'library-order');
  private strip = el('div', 'library-strip');
  private continued = el('section', 'library-continue');
  private waiting = el('section', 'library-waiting');
  private waitingList = el('div', 'library-waiting-list');
  private waitingRead: Waiting | null = null;
  private count = el('span', 'library-count');
  private totals = el('span', 'library-totals');
  private error = el('div', 'library-error');
  private list = el('div', 'library-texts');
  private table = el('table', 'library-ledger');
  private body = el('tbody');
  private heads = new Map<Order, HTMLTableCellElement>();
  private footer = el('div', 'library-paging');
  private rows = new Map<string, Row>();
  private openEditions = new Set<string>();
  private openDetails = new Set<string>();
  private show: Show = 'active';
  private sort: Order = 'activity';
  private page: Page | null = null;
  private asOf: string | null = null;
  private ticket = 0;
  private timer = 0;
  private refreshTimer = 0;
  private refreshing = false;
  private selecting = false;
  constructor(
    private root: HTMLElement,
    private current: string | null,
    private host: LibraryHost
  ) {}

  async mount() {
    this.search.type = 'search';
    this.search.setAttribute('aria-label', 'Search projects');
    this.search.autocomplete = 'off';
    this.count.setAttribute('role', 'status');
    this.error.setAttribute('role', 'alert');
    this.continued.setAttribute('aria-label', 'Continue');
    this.waiting.setAttribute('aria-label', 'Waiting for you');
    this.waitingList.id = 'library-waiting-list';
    this.waitingList.hidden = true;
    this.strip.append(this.continued, this.waiting);
    this.strip.hidden = true;
    this.shows.setAttribute('role', 'group');
    this.shows.setAttribute('aria-label', 'Show');
    for (const [value] of SHOWS) {
      const choice = button('', () => this.choose(value), 'segment');
      choice.dataset.show = value;
      this.shows.append(choice);
    }
    this.order.setAttribute('aria-label', 'Order');
    for (const [value, label] of ORDERS) {
      const option = el('option', '', `Order: ${label}`);
      option.value = value;
      this.order.append(option);
    }
    this.order.onchange = () => this.ordered(this.order.value as Order);
    const find = el('div', 'library-find');
    find.append(
      this.search,
      this.shows,
      this.order,
      button(
        'Refresh',
        () => {
          void this.loadWaiting().catch(() => {});
          return this.load();
        },
        'quiet library-refresh'
      )
    );
    this.table.setAttribute('aria-label', 'Projects');
    const head = el('tr');
    // Each head says what it counts where you point at it, so the ledger needs no footnote (weak spots E5).
    const heading = (label: string, className: string, order?: Order, name?: string, about?: string) => {
      const th = el('th', className);
      th.scope = 'col';
      if (name) th.setAttribute('aria-label', name);
      if (about) th.dataset.tooltip = about;
      if (order) {
        th.append(button(label, () => this.ordered(order), 'quiet ledger-sort'));
        this.heads.set(order, th);
      } else th.textContent = label;
      head.append(th);
    };
    heading('', 'ledger-plus', undefined, 'Editions');
    heading('Project', 'ledger-project', 'title');
    // A project's numbers count translations, one for each passage in each current edition (#421); + counts each
    // edition's passages.
    heading(
      'Translated',
      'col-text num',
      undefined,
      undefined,
      'Translations written, of one for each passage in each current edition. + shows each edition.'
    );
    heading('Accepted', 'col-accepted num', undefined, undefined, 'Translations with an accepted revision.');
    heading('Ready', 'col-ready num', undefined, undefined, 'Translations you marked Ready.');
    heading(
      'Waiting',
      'col-waiting num',
      undefined,
      undefined,
      'Translations waiting for you. The number opens the first.'
    );
    heading(
      'Open notes',
      'col-notes num',
      'notes',
      undefined,
      'Open notes on the project, on any version of its source. Replies are not counted.'
    );
    heading(
      'Processing & attention',
      'col-status',
      undefined,
      undefined,
      'What processing is doing, and the first thing that needs attention.'
    );
    heading('Last activity', 'col-last', 'activity');
    heading('', 'ledger-actions', undefined, 'Actions');
    const thead = el('thead');
    thead.append(head);
    this.table.append(thead, this.body);
    this.list.append(this.table);
    this.root.classList.add('library-browser');
    const line = el('p', 'library-line muted');
    line.append(this.count, this.totals);
    this.root.replaceChildren(this.strip, find, line, this.error, this.list, this.footer);
    this.sync();
    this.search.oninput = () => {
      clearTimeout(this.timer);
      this.ticket++;
      this.list.inert = true;
      this.footer.replaceChildren();
      this.footer.inert = true;
      this.root.setAttribute('aria-busy', 'true');
      this.timer = window.setTimeout(() => void this.load().catch(report), 180);
    };
    this.search.onkeydown = event => {
      if (event.isComposing) return;
      if (event.key === 'ArrowDown') {
        event.preventDefault();
        this.body.querySelector<HTMLButtonElement>('.project-link')?.focus();
      } else if (event.key === 'Enter') {
        event.preventDefault();
        clearTimeout(this.timer);
        const query = this.search.value;
        void this.load()
          .then(() => {
            if (this.search.value === query && !this.list.inert && this.root.isConnected)
              this.body.querySelector<HTMLButtonElement>('.project-link')?.click();
          })
          .catch(report);
      }
    };
    this.list.onkeydown = event => this.keys(event);
    this.strip.onkeydown = event => {
      if (event.key === 'Escape' && !this.waitingList.hidden) {
        event.preventDefault();
        event.stopPropagation();
        this.waitingOpen(false, true);
      }
    };
    void this.loadWaiting().catch(report);
    await this.load();
    if (this.root.isConnected)
      this.refreshTimer = window.setInterval(() => {
        if (!this.root.isConnected) {
          this.dispose();
          return;
        }
        if (!document.hidden && !this.list.inert && !this.root.closest('[inert]'))
          void this.refreshSummaries();
      }, 15000);
  }
  focus() {
    this.search.focus({preventScroll: true});
  }

  /** The Show choices with the backend's counts, the order, and which column the order follows. */
  private sync(counts?: Partial<Record<Show, number>>) {
    for (const choice of this.shows.querySelectorAll<HTMLButtonElement>('[data-show]')) {
      const value = choice.dataset.show as Show,
        label = SHOWS.find(([key]) => key === value)![1];
      const total = counts?.[value] ?? (value === 'waiting' ? this.waitingRead?.projects : undefined);
      choice.replaceChildren(label);
      if (total !== undefined) choice.append(el('span', 'library-show-count', n(total)));
      choice.setAttribute('aria-pressed', String(value === this.show));
    }
    this.order.value = this.sort;
    for (const [key, th] of this.heads) {
      if (key === this.sort) th.setAttribute('aria-sort', key === 'title' ? 'ascending' : 'descending');
      else th.removeAttribute('aria-sort');
    }
  }
  private choose(show: Show) {
    this.waitingOpen(false);
    if (show === this.show) return;
    this.show = show;
    this.sync(this.page?.counts);
    void this.load().catch(report);
  }
  private ordered(order: Order) {
    if (order === this.sort) return;
    this.sort = order;
    this.sync(this.page?.counts);
    void this.load().catch(report);
  }

  private async open(control: HTMLButtonElement, id: string) {
    if (this.selecting) return;
    this.selecting = true;
    control.setAttribute('aria-busy', 'true');
    try {
      await this.host.open(id);
    } finally {
      this.selecting = false;
      control.removeAttribute('aria-busy');
    }
  }

  private async load(offset = 0) {
    const ticket = ++this.ticket,
      query = this.search.value;
    this.root.setAttribute('aria-busy', 'true');
    this.list.inert = true;
    this.footer.inert = true;
    // A search shows only what it finds.
    this.stripShown();
    try {
      const page = await retryRead<Page>(
        '/library?' +
          new URLSearchParams({query, offset: String(offset), limit: '40', order: this.sort, show: this.show})
      );
      if (ticket !== this.ticket || !this.root.isConnected) return;
      this.page = page;
      this.sync(page.counts);
      if (!offset) {
        this.body.replaceChildren();
        this.rows.clear();
      }
      this.footer.replaceChildren();
      const added: Row[] = [];
      for (const project of page.entries) {
        const row = this.row(project);
        this.rows.set(project.project_id, row);
        added.push(row);
        this.body.append(row.node, row.detail);
      }
      if (!page.total) {
        const empty = el('tr', 'library-empty'),
          cell = el(
            'td',
            'muted',
            query
              ? 'No projects match this search. Try a title, author, or a phrase from the source or translation.'
              : this.show === 'archived'
                ? 'No archived projects.'
                : this.show === 'waiting'
                  ? 'Nothing waits for you.'
                  : 'No projects yet. Select New project to start one.'
          );
        cell.colSpan = COLUMNS;
        empty.append(cell);
        this.body.append(empty);
      }
      if (page.next_offset !== null)
        this.footer.append(button('More projects', () => this.load(page.next_offset!), 'quiet'));
      this.status(query);
      void this.summarise(added, ticket, !offset && !query).catch(() => {});
    } catch (error) {
      if (ticket !== this.ticket || !this.root.isConnected) return;
      this.body.replaceChildren();
      this.rows.clear();
      this.totals.replaceChildren();
      this.count.textContent = error instanceof Error ? error.message : 'Library could not load.';
      this.footer.replaceChildren(button('Retry library', () => this.load(), 'quiet'));
    } finally {
      if (ticket === this.ticket) {
        this.root.removeAttribute('aria-busy');
        this.list.inert = false;
        this.footer.inert = false;
      }
    }
  }

  /** How many projects the choice shows, their open notes, and when the numbers were read. */
  private status(query = this.search.value) {
    const page = this.page;
    if (!page) return;
    this.count.textContent = `${n(page.total)} ${page.total === 1 ? 'project' : 'projects'}${query ? ' found' : ''}`;
    // Only what is there (cohesion C2): no open notes, no count of them.
    this.totals.replaceChildren(
      page.open_notes ? ` · ${n(page.open_notes)} open ${page.open_notes === 1 ? 'note' : 'notes'}` : ''
    );
    if (this.asOf) this.totals.append(' · Updated ', timestamp(this.asOf));
  }

  private row(project: Project): Row {
    const id = project.project_id,
      node = el('tr', 'ledger-row'),
      parts = cells();
    node.dataset.project = id;
    node.append(...parts);
    const open = button('', () => this.open(open, id), 'project-link library-text');
    open.dataset.project = id;
    open.setAttribute('aria-label', project.title + (project.author ? ' · ' + project.author : ''));
    if (id === this.current) {
      node.classList.add('selected');
      open.setAttribute('aria-current', 'page');
    }
    const title = el('span', 'project-title', project.title);
    title.id = `library-title-${id}`;
    if (tibetan(project.title)) title.lang = 'bo';
    open.append(title);
    if (project.author) {
      const author = el('small', 'library-author', project.author);
      if (tibetan(project.author)) author.lang = 'bo';
      open.append(author);
    }
    const project_cell = el('th', 'ledger-project');
    project_cell.scope = 'row';
    const names = el('div', 'ledger-names');
    names.append(open);
    const tags = el('div', 'ledger-tags');
    if (project.archived) tags.append(el('span', 'ledger-archived', 'Archived'));
    if (project.shared_by) tags.append(el('small', 'library-author muted', `Shared by ${project.shared_by}`));
    if (project.description) tags.append(el('small', 'library-description muted', project.description));
    if (tags.childElementCount) names.append(tags);
    project_cell.append(names);
    parts[1].replaceWith(project_cell);
    const plus = button(
      '+',
      () => this.editions(row, !this.openEditions.has(id)),
      'quiet ledger-plus-toggle'
    );
    plus.setAttribute('aria-expanded', 'false');
    plus.setAttribute('aria-label', `Editions of ${project.title}`);
    plus.disabled = true;
    parts[0].className = 'ledger-plus';
    parts[0].append(plus);
    for (const [index, name] of [
      [2, 'col-text num'],
      [3, 'col-accepted num'],
      [4, 'col-ready num'],
      [5, 'col-waiting num'],
      [6, 'col-notes num'],
      [7, 'col-status'],
      [8, 'col-last']
    ] as [number, string][])
      parts[index].className = name;
    const detail = el('tr', 'ledger-details'),
      cell = el('td');
    cell.colSpan = COLUMNS;
    cell.id = `project-detail-${id}`;
    detail.append(cell);
    detail.hidden = true;
    const chevron = iconButton('down', `Details of ${project.title}`, () => this.details(row, detail.hidden));
    chevron.classList.add('ledger-chevron');
    chevron.setAttribute('aria-expanded', 'false');
    chevron.setAttribute('aria-controls', cell.id);
    const settings = iconButton('settings', 'Project settings', () => {
      void this.host.settings(id);
    });
    settings.classList.add('library-settings');
    for (const control of [chevron, settings]) control.setAttribute('aria-describedby', title.id);
    const approval = new ProjectReady(id, project.title, () => this.summarise([row], this.ticket, false));
    parts[9].className = 'ledger-actions';
    parts[9].append(approval.root, chevron, settings);
    const row: Row = {
      project,
      node,
      editions: [],
      detail,
      details: new LibraryDetails(cell, id),
      plus,
      chevron,
      open,
      approval,
      summary: null,
      signature: ''
    };
    if (this.openDetails.has(id)) this.details(row, true);
    return row;
  }

  /** Shows or hides a project's editions, one row each in the project's columns. */
  private editions(row: Row, shown: boolean) {
    if (shown) this.openEditions.add(row.project.project_id);
    else this.openEditions.delete(row.project.project_id);
    this.editionsShown(row);
  }
  /** The + control and the edition rows follow whether the project's editions are open, also when a row is made again. */
  private editionsShown(row: Row) {
    const shown = this.openEditions.has(row.project.project_id) && row.editions.length > 0;
    row.plus.setAttribute('aria-expanded', String(shown));
    row.plus.textContent = shown ? '−' : '+';
    for (const edition of row.editions) edition.hidden = !shown;
  }

  /** Shows or hides a project's details, read when they open. */
  private details(row: Row, shown: boolean) {
    const id = row.project.project_id;
    if (shown) this.openDetails.add(id);
    else this.openDetails.delete(id);
    row.detail.hidden = !shown;
    row.chevron.setAttribute('aria-expanded', String(shown));
    setIcon(row.chevron, shown ? 'up' : 'down');
    if (shown && row.summary) void row.details.load(row.summary);
    else if (shown) row.details.cell.replaceChildren(el('p', 'muted', 'Loading project details…'));
  }

  private async refreshSummaries() {
    if (this.refreshing) return;
    this.refreshing = true;
    try {
      await Promise.all([
        this.summarise([...this.rows.values()], this.ticket, false, true),
        this.loadWaiting()
      ]);
    } catch {
      /* The next refresh reads the desk again. */
    } finally {
      this.refreshing = false;
    }
  }

  /** Each row's numbers, 40 projects per read, and Continue on the first page. A background refresh changes numbers in place and never moves rows. */
  private async summarise(rows: Row[], ticket: number, first: boolean, background = false) {
    if (ticket !== this.ticket || !this.root.isConnected) return;
    if (!rows.length) {
      if (first) {
        this.continued.replaceChildren();
        this.stripShown();
      }
      return;
    }
    const all: Record<string, Summary> = {};
    try {
      for (let offset = 0; offset < rows.length; offset += 40) {
        const slice = rows.slice(offset, offset + 40);
        const {projects, as_of} = await api<{projects: Record<string, Summary>; as_of: string}>(
          '/library/desk?' +
            new URLSearchParams({ids: slice.map(row => row.project.project_id).join(','), overview: 'true'})
        );
        if (ticket !== this.ticket || !this.root.isConnected) return;
        Object.assign(all, projects);
        this.asOf = as_of;
        for (const row of slice) {
          const summary = projects[row.project.project_id];
          if (summary && row.node.isConnected) this.describe(row, summary, background);
        }
        this.status();
      }
      this.error.replaceChildren();
    } catch (error) {
      // The rows stay as they were; the numbers can be read again.
      if (ticket === this.ticket && this.root.isConnected)
        this.error.replaceChildren(
          el('p', '', `Could not refresh projects. ${error instanceof Error ? error.message : ''}`),
          button(
            'Retry',
            () => {
              this.error.replaceChildren();
              void this.summarise([...this.rows.values()], this.ticket, false).catch(() => {});
            },
            'quiet'
          )
        );
      throw error;
    }
    if (!first) return;
    // The text last opened here, or else the one last edited.
    const recent =
      this.host.recent().find(id => id in all) ??
      this.host.recent()[0] ??
      Object.values(all)
        .filter(item => item.last_edited_at)
        .sort((a, b) => b.last_edited_at!.localeCompare(a.last_edited_at!))[0]?.project_id;
    if (!recent) {
      this.stripShown();
      return;
    }
    const place = await api<Place>(`/projects/${recent}/place`).catch(() => null);
    if (ticket !== this.ticket || !this.root.isConnected || !place) return;
    this.renderContinue(place);
  }

  /** Fills a row from its summary: the sums, the editions under +, processing and attention, and Ready approval. */
  private describe(row: Row, summary: Summary, background = false) {
    // A background refresh leaves a row alone while the reader's selection reaches into it.
    if (background && [row.node, ...row.editions].some(selected)) return;
    const o = summary.overview,
      parts = row.node.cells,
      total = o.total;
    row.open.querySelector('.library-english')?.remove();
    if (summary.english_title)
      row.open.querySelector('.project-title')!.after(el('span', 'library-english', summary.english_title));
    parts[2].replaceChildren(pair(o.with_text, total));
    if (total) parts[2].append(meter(o.ready, o.accepted, o.with_text, total));
    parts[3].replaceChildren(total === null ? '—' : n(o.accepted));
    parts[4].replaceChildren(...this.ready(o.ready, o.accepted, o.with_text, total));
    const first = summary.editions.find(edition => edition.waiting?.count);
    parts[5].replaceChildren(
      summary.pipeline.prepare_signoff
        ? '—'
        : this.waits(row, o.waiting ?? 0, first?.translation_edition_id, first?.waiting?.first, 'translation')
    );
    parts[6].replaceChildren(n(o.open_threads));
    parts[6].classList.toggle('muted', !o.open_threads);
    parts[7].replaceChildren(...this.attention(summary));
    parts[8].replaceChildren(o.last_activity_at ? timestamp(o.last_activity_at) : '—');
    // Editions, one row each under +; a refresh keeps them shown or hidden as they were.
    for (const edition of row.editions) edition.remove();
    row.editions = summary.editions.map(edition => {
      const line = el('tr', 'ledger-edition'),
        parts = cells();
      line.append(...parts);
      line.hidden = true;
      const all = edition.total,
        withText = all === null ? 0 : all - edition.counts.untranslated;
      parts[1].className = 'ledger-edition-name';
      parts[1].textContent = `${edition.name} · ${edition.target_language}`;
      parts[2].className = 'col-text num';
      parts[2].append(pair(withText, all));
      if (all) parts[2].append(meter(edition.ready, edition.accepted, withText, all));
      parts[3].className = 'col-accepted num';
      parts[3].textContent = all === null ? '—' : n(edition.accepted);
      parts[4].className = 'col-ready num';
      parts[4].append(...this.ready(edition.ready, edition.accepted, withText, all));
      parts[5].className = 'col-waiting num';
      parts[5].append(
        summary.pipeline.prepare_signoff
          ? '—'
          : this.waits(
              row,
              edition.waiting?.count ?? 0,
              edition.translation_edition_id,
              edition.waiting?.first
            )
      );
      parts[6].className = 'col-notes num';
      parts[7].className = 'col-status muted';
      parts[7].textContent = all === null ? 'Not divided into passages yet' : editionCounts(edition.counts);
      parts[8].className = 'col-last';
      if (edition.last_edited_at) parts[8].append(timestamp(edition.last_edited_at));
      return line;
    });
    row.node.after(...row.editions);
    row.plus.disabled = !row.editions.length;
    this.editionsShown(row);
    row.approval.update(summary.project_ready, summary.pipeline.prepare_signoff);
    const signature = JSON.stringify([summary.overview, summary.editions, summary.processing]);
    const changed = signature !== row.signature;
    row.summary = summary;
    row.signature = signature;
    if (!row.detail.hidden) {
      if (!background) void row.details.load(summary, true);
      else if ((changed || !row.details.loaded) && !interacting(row.details.cell))
        void row.details.load(summary, true, true);
      else row.details.summarised(summary);
    }
  }

  /** What waits for you: the number opens the first of it at its Review. */
  private waits(
    row: Row,
    count: number,
    edition?: string,
    segment?: number | null,
    unit: 'passage' | 'translation' = 'passage'
  ): Node {
    if (!count || !edition || !segment || !this.host.openPassage) return el('span', 'muted', n(count));
    const link = button(
      n(count),
      () => this.host.openPassage!(row.project.project_id, edition, segment),
      'quiet ledger-waits'
    );
    link.setAttribute('aria-label', `${row.project.title}: ${waits(count, unit)}`);
    return link;
  }
  /** The Ready count; where the Accepted and Translated columns fold away, the cell carries their share too. */
  private ready(ready: number, accepted: number, withText: number, total: number | null) {
    if (total === null) return [document.createTextNode('—')];
    const fold = el('span', 'ledger-fold');
    fold.append(
      el('span', '', ` / ${n(total)}`),
      meter(ready, accepted, withText, total),
      el('small', 'muted', `${n(accepted)} accepted`)
    );
    return [el('span', 'ledger-ready', n(ready)), fold];
  }

  /** What processing is doing, the first thing that needs attention, and the date where Last activity folds away. */
  private attention(summary: Summary) {
    const {text, tone} = describe(summary.processing),
      status = el('span', 'library-status', text);
    status.dataset.tone = tone;
    status.prepend(el('span', 'chip-dot'));
    const nodes: Node[] = [status],
      attention = summary.overview.attention;
    if (attention.length) {
      const line = el('span', 'ledger-attention', attention[0]);
      line.title = attention.join(' · ');
      if (attention.length > 1) line.append(el('span', 'ledger-more', ` +${attention.length - 1}`));
      nodes.push(line);
    }
    if (summary.overview.last_activity_at) {
      const when = el('span', 'ledger-fold ledger-when');
      when.append(timestamp(summary.overview.last_activity_at));
      nodes.push(when);
    }
    return nodes;
  }

  /** ↓ ↑ Home End move between projects; Enter opens one; → and ← open and close its details; + shows its editions. */
  private keys(event: KeyboardEvent) {
    const choices = [...this.body.querySelectorAll<HTMLButtonElement>('.project-link')];
    const at = choices.indexOf(document.activeElement as HTMLButtonElement);
    if (at < 0) return;
    const row = this.rows.get(choices[at].dataset.project!);
    if (event.key === 'ArrowDown' || event.key === 'ArrowUp') {
      event.preventDefault();
      const next = at + (event.key === 'ArrowDown' ? 1 : -1);
      if (next < 0) this.search.focus();
      else choices[Math.min(next, choices.length - 1)]?.focus();
    } else if (event.key === 'Home' || event.key === 'End') {
      event.preventDefault();
      choices[event.key === 'Home' ? 0 : choices.length - 1]?.focus();
    } else if (row && (event.key === 'ArrowRight' || event.key === 'ArrowLeft')) {
      event.preventDefault();
      this.details(row, event.key === 'ArrowRight');
    } else if (row && (event.key === '+' || event.key === '=') && !row.plus.disabled) {
      event.preventDefault();
      this.editions(row, !this.openEditions.has(row.project.project_id));
    }
  }

  /** Where the translator left off: the passage, the edition, and when the text was last edited. */
  private renderContinue(place: Place) {
    const edition =
      place.editions.find(item => item.translation_edition_id === place.place.translation_edition_id) ??
      place.editions[0];
    const card = button('', () => this.open(card, place.project_id), 'continue-card');
    card.dataset.project = place.project_id;
    const title = el('span', 'project-title', place.title);
    if (tibetan(place.title)) title.lang = 'bo';
    card.append(title);
    if (place.english_title) card.append(el('span', 'library-english', place.english_title));
    const where = el('span', 'continue-place'),
      parts: string[] = [];
    if (edition?.total && place.place.segment_id)
      parts.push(`Passage ${place.place.segment_id} of ${edition.total}`);
    else if (edition?.total) parts.push(`${edition.total} passages`);
    if (edition) parts.push(`${short(edition.name)} · ${edition.target_language}`);
    where.append(parts.join(' · '));
    if (place.last_edited_at) {
      where.append(parts.length ? ' · ' : '');
      where.append(timestamp(place.last_edited_at));
    }
    card.append(where);
    card.setAttribute(
      'aria-label',
      `Continue ${place.title}${parts.length ? ' · ' + parts.join(' · ') : ''}`
    );
    this.continued.replaceChildren(el('span', 'library-strip-label', 'Continue'), card);
    this.stripShown();
  }

  /** The strip shows while there is somewhere to continue or something waits, and never over a search's results. */
  private stripShown() {
    this.strip.hidden =
      !!this.search.value || (!this.continued.childElementCount && !this.waiting.childElementCount);
    if (this.strip.hidden) this.waitingOpen(false);
  }

  /** Waiting for you, in the strip: how many translations in how many projects are yours to settle, and a list of each
   * text and edition, most recently active first, that opens its first such passage at its Review. */
  private async loadWaiting() {
    if (!this.host.openPassage) return;
    const result = await retryRead<Waiting>('/library/waiting');
    if (!this.root.isConnected) return;
    this.waitingRead = result;
    this.sync(this.page?.counts);
    const open = !this.waitingList.hidden;
    if (!result.texts.length) {
      this.waiting.replaceChildren(
        el('span', 'library-strip-label', 'Waiting for you'),
        el('span', 'muted', 'Nothing waits'),
        this.waitingList
      );
    } else {
      const toggle = button(
        '',
        () => this.waitingOpen(this.waitingList.hidden),
        'quiet library-waiting-toggle'
      );
      toggle.setAttribute('aria-expanded', String(open));
      toggle.setAttribute('aria-controls', this.waitingList.id);
      // Summed over editions, so translations: a passage waiting in two editions is two (#421).
      const total = `${n(result.passages)} ${result.passages === 1 ? 'translation' : 'translations'} in ${n(result.projects)} ${result.projects === 1 ? 'project' : 'projects'}${result.complete ? '' : ' (most recent)'}`;
      toggle.append(
        el('span', 'library-strip-label', 'Waiting for you'),
        el('span', 'library-waiting-total', total)
      );
      toggle.setAttribute('aria-label', `Waiting for you: ${total}`);
      // The list opens below the strip, inside this region, so its texts belong to Waiting for you.
      this.waiting.replaceChildren(toggle, this.waitingList);
    }
    const items = result.texts.map(item => {
      const choice = button(
        '',
        async () => {
          this.waitingOpen(false);
          await this.host.openPassage!(item.project_id, item.translation_edition_id, item.segment_id);
        },
        'library-waiting-text'
      );
      const title = el('span', 'project-title', item.title);
      if (tibetan(item.title)) title.lang = 'bo';
      choice.append(
        title,
        el(
          'span',
          'library-waiting-detail',
          [item.title_en, `${short(item.edition_name)} · ${item.target_language}`, waits(item.count)]
            .filter(Boolean)
            .join(' · ')
        )
      );
      choice.setAttribute('aria-label', `${item.title}, ${short(item.edition_name)}: ${waits(item.count)}`);
      return choice;
    });
    const only = button('Show only these projects', () => this.choose('waiting'), 'quiet');
    this.waitingList.replaceChildren(...items, ...(items.length ? [el('div', 'library-waiting-foot')] : []));
    this.waitingList.querySelector('.library-waiting-foot')?.append(only);
    if (!items.length) this.waitingOpen(false);
    this.stripShown();
  }
  private waitingOpen(shown: boolean, focus = false) {
    const toggle = this.waiting.querySelector<HTMLButtonElement>('.library-waiting-toggle');
    this.waitingList.hidden = !shown || !toggle;
    toggle?.setAttribute('aria-expanded', String(!this.waitingList.hidden));
    if (focus) toggle?.focus();
  }

  dispose() {
    this.ticket++;
    clearTimeout(this.timer);
    clearInterval(this.refreshTimer);
  }
}
