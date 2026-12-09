import {recoveryStorage} from './account';
import {
  api,
  ApiError,
  button,
  dialog,
  dialogActions,
  el,
  field,
  notify,
  operation,
  report,
  select
} from './client';
import {count, passageLabel} from './labels';
import {stamped} from './dates';
import {iconButton} from './navigation_icons';
import type {Appearance} from './appearance';
import type {Edition, ProjectDetail, Values} from './types';

type ExportTask = {
  task_id: string;
  state: string;
  entity_version: number;
  title: string;
  formats: string[];
  publication_id: string | null;
  publication_removed?: boolean;
  error: string | null;
  attempts: number;
};
type Format = 'html' | 'pdf' | 'docx' | 'text' | 'markdown';
type Layout = 'target' | 'target_phonetics' | 'target_phonetics_source' | 'source' | 'target_source';
type Finding = {code: string; path: string; message: string};
type Snapshot = {
  publication_id: string;
  created_at: string;
  outputs: {format: Format; byte_count: number; content_ref: string}[];
};
type ReaderPublication = {pull_request_url: string; reader_url: string};
type History = {
  snapshot: Snapshot;
  document: {
    document_id: string;
    title: string;
    source_name: string;
    translation_edition_id?: string | null;
    edition_name: string | null;
    target_language: string | null;
    layout: Layout;
    mode: 'draft' | 'final';
    created_at: string;
  };
  unit_count: number;
  ready_count: number;
  annotation_count: number;
  diagnostics: Finding[];
  reader_publication: ReaderPublication | null;
};
type Preview = {
  html: string;
  total_units: number;
  shown_units: number;
  next_start: number | null;
  diagnostics: Finding[];
};
/** Every problem that keeps the whole text from a final publication with the setup (publication-problems). */
type Problems = {total_units: number; diagnostics: Finding[]};
/** Passages named on each line of the problems before "and N more". */
const named = 12;
const layouts: Record<Layout, string> = {
  target: 'Translation',
  target_phonetics: 'Translation + phonetics',
  target_phonetics_source: 'Translation + phonetics + Tibetan',
  source: 'Tibetan',
  target_source: 'Translation + Tibetan'
};
const formats: Record<Format, string> = {
  pdf: 'PDF',
  docx: 'Word',
  html: 'HTML',
  text: 'Text',
  markdown: 'Markdown'
};
/** Passages the live preview asks for at a time: it shows the first at once and adds the next as the reader nears them. */
const page = 30;
/** How near the end of what the preview holds, in screens, the reader comes before the next passages are added. */
const ahead = 3;
/** Whether Typography was left open, so Publish opens it again. */
const typographyOpen = 'kanava-publish-typography-open';
/** The registry's faces, by the kind of text each sets. */
const faces = ['bo-family', 'target-family', 'phonetic-family', 'heading-family', 'rubric-family'];
/** A problem, as one problem: a note shown on two pages brings its problem with each. */
const problem = (finding: Finding) => `${finding.code} ${finding.path}`;
/** A value for an HTML attribute. */
const attribute = (text: string) =>
  text.replaceAll('&', '&amp;').replaceAll('"', '&quot;').replaceAll('<', '&lt;');

/** Publish, the mode beside Translate and Read. The setup is on the left with Create publication always in view,
 * then the exports it started and the publications it saved; the preview is on the right. There is one view for
 * the open project and it outlives switching modes: an export keeps running and its progress is here on return. */
export class Publications {
  readonly root = el('section', 'publish-view');
  /** Whether Publish is the mode on screen. */
  shown = false;
  private disposed = false;
  private poll = 0;
  private previewTimer = 0;
  private pending = false;
  private sought = new Set<string>();
  private history = el('div', 'publication-history');
  private historyEpoch = 0;
  private taskList = el('div', 'publication-tasks');
  private taskCursor = 0;
  private result = el('div', 'publication-result');
  private frame = el('iframe', 'publication-preview');
  private previewLabel = el('p', 'muted publication-preview-label');
  private liveStatus = el('p', 'muted publication-live-status');
  private status = el('p', 'publish-status');
  private findings = el('div', 'publish-findings');
  /** The whole text's problems for a final publication, counted once for each setup rather than for each page (E2). */
  private problems = el('div', 'publication-problems');
  private problemsFor = '';
  private problemsEpoch = 0;
  private controls = el('fieldset', 'publication-controls');
  private notes = el('fieldset', 'publication-checks');
  private files = el('fieldset', 'publication-checks');
  private includeMetadata = el('input');
  private printFriendly = el('input');
  private typography = el('details', 'publish-typography');
  private typographyBody = el('div', 'publish-typography-body');
  private source: HTMLSelectElement;
  private edition: HTMLSelectElement;
  private layout: HTMLSelectElement;
  private mode: HTMLSelectElement;
  private create: HTMLButtonElement;
  /** The preview shows the current text with the current setup (live), or a saved publication (selected). */
  private live = true;
  private selected: string | null = null;
  private previewEpoch = 0;
  /** How far the live preview reaches: the passages it holds from the first, where the next start, of how many, and the
   * problems those it holds have, each once. */
  private reached = {loaded: 0, next: null as number | null, total: 0, problems: new Set<string>()};
  /** The next passages on their way into the live preview: whether they were added. */
  private extending: Promise<boolean> | null = null;
  /** Where the frame was scrolled when Publish was last hidden: a hidden frame forgets it. */
  private frameScroll = 0;
  /** Another edition was chosen since the preview was drawn: it starts again at the beginning, not where the reader was. */
  private restart = false;
  /** The typography on the live preview's page, by custom property, as it was drawn or last changed. */
  private applied = new Map<string, string>();
  /** The frame that holds the passage being read in place while the page glides to a new typography. */
  private holding = 0;
  /** A stylesheet drawn again for faces the preview lacks: its turn, and the faces it is for. */
  private facesEpoch = 0;
  private facing = '';
  private unwatch: () => void;

  constructor(
    private project: ProjectDetail,
    private current: Edition,
    private flush: () => Promise<void>,
    private appearance: Appearance,
    private openPassage: (edition: string | null, id: number) => Promise<void>
  ) {
    this.source = select(
      project.source_editions.map(s => ({label: s.name, value: s.source_edition_id})),
      current.source_edition_id
    );
    this.edition = select([], current.translation_edition_id);
    this.layout = select(
      Object.entries(layouts).map(([value, label]) => ({value, label})),
      'target_source'
    );
    this.mode = select(
      [
        {value: 'draft', label: 'Draft'},
        {value: 'final', label: 'Final · reviewed'}
      ],
      'draft'
    );
    this.create = button('Create publication', () => this.publish(), 'primary');
    this.build();
    // The live preview follows the publication's typography as it is set, saved or not.
    this.unwatch = appearance.watchPublication(values => this.restyle(values));
  }
  get projectId() {
    return this.project.project.project_id;
  }

  private build() {
    const root = this.root;
    root.setAttribute('role', 'region');
    root.setAttribute('aria-label', 'Publish');
    root.tabIndex = -1;
    root.hidden = true;
    this.source.onchange = () => this.editions();
    this.editions();
    this.layout.addEventListener('change', () => this.syncEdition());
    this.notes.append(el('legend', '', 'Include notes'));
    for (const [value, label] of [
      ['research', 'Research references'],
      ['editorial', 'Editorial comments'],
      ['pedurma', 'Pedurma apparatus']
    ]) {
      const check = el('input');
      check.type = 'checkbox';
      check.value = value;
      const row = el('label');
      row.append(check, document.createTextNode(label));
      this.notes.append(row);
    }
    this.files.append(el('legend', '', 'Files'));
    for (const [value, label] of Object.entries(formats)) {
      const check = el('input');
      check.type = 'checkbox';
      check.value = value;
      check.checked = value === 'pdf';
      const row = el('label');
      row.append(check, document.createTextNode(label));
      this.files.append(row);
    }
    this.includeMetadata.type = this.printFriendly.type = 'checkbox';
    this.printFriendly.checked = true;
    this.controls.append(
      field('Source edition', this.source),
      field('Translation edition', this.edition),
      field('Layout', this.layout),
      field('Publication status', this.mode),
      field('Include project title and edition details', this.includeMetadata),
      this.notes,
      this.files,
      field('Print-friendly PDF', this.printFriendly, 'White pages with dark text.')
    );
    this.files.addEventListener('change', () => this.syncFiles());
    this.syncFiles();
    // Every choice that changes the publication refreshes its preview; the files to make do not.
    for (const control of [
      this.source,
      this.edition,
      this.layout,
      this.mode,
      this.includeMetadata,
      this.notes
    ])
      control.addEventListener('change', () => this.schedulePreview());
    // Publication typography has one home, here beside its preview; Settings › Appearance points to it. It opens as it was left.
    const summary = el('summary', '', 'Typography');
    let reveal = false;
    // Opened by hand, the section comes into view, its controls with it.
    summary.addEventListener('click', () => {
      reveal = !this.typography.open;
    });
    this.typography.append(
      summary,
      el(
        'p',
        'muted publish-typography-lead',
        'The preview follows each change as you make it. Saved publications keep the typography they were made with.'
      ),
      this.typographyBody
    );
    this.typography.open = recoveryStorage.getItem(typographyOpen) === 'true';
    this.typography.addEventListener('toggle', () => {
      try {
        recoveryStorage.setItem(typographyOpen, String(this.typography.open));
      } catch {
        /* It opens closed next time. */
      }
      if (this.typography.open && this.shown)
        void this.appearance.publicationPanel(this.typographyBody).catch(report);
      if (this.typography.open && reveal) requestAnimationFrame(() => this.reveal(this.typography));
      reveal = false;
    });
    // A typography change while a saved publication is shown brings back the live preview, which then follows each change.
    const changed = (event: Event) => {
      if (
        !this.live &&
        (event.type === 'click'
          ? (event.target as HTMLElement).closest('button')
          : (event.target as HTMLElement).matches('input, select'))
      )
        this.schedulePreview(0);
    };
    for (const type of ['input', 'change', 'click']) this.typographyBody.addEventListener(type, changed);
    const tasks = el('details', 'publish-section publish-export-tasks'),
      saved = el('section', 'publish-section');
    tasks.append(el('summary', '', 'Export tasks'), this.taskList);
    saved.append(el('h3', '', 'Saved publications'), this.history);
    const heading = el('h2', 'pane-title publish-title', 'Publish');
    const setup = el('section', 'publish-setup'),
      body = el('div', 'publish-setup-body'),
      actions = el('footer', 'publish-actions');
    setup.setAttribute('aria-label', 'Publication setup');
    this.status.setAttribute('role', 'status');
    this.findings.setAttribute('role', 'alert');
    body.append(heading, this.controls, this.typography, saved, tasks);
    actions.append(this.status, this.findings, this.create);
    setup.append(body, actions);
    const output = el('section', 'publish-preview'),
      header = el('header', 'publish-preview-header'),
      titles = el('div', 'publish-preview-titles'),
      tools = el('div', 'publish-preview-tools');
    output.setAttribute('aria-label', 'Preview');
    this.result.append(el('h3', '', 'Preview'));
    titles.append(this.result, this.previewLabel, this.liveStatus);
    tools.append(
      button('Refresh preview', () => {
        this.problemsFor = '';
        return this.live ? this.preview(true) : this.preview();
      })
    );
    header.append(titles, tools);
    this.frame.title = 'Publication preview';
    this.frame.sandbox.add('allow-same-origin');
    this.frame.hidden = true;
    this.frame.addEventListener('load', () => {
      // Scrolling the preview yourself lets go of the passage held in place.
      const view = this.frame.contentWindow;
      if (!view) return;
      for (const type of ['wheel', 'touchmove', 'keydown', 'pointerdown'])
        view.addEventListener(type, () => cancelAnimationFrame(this.holding), {passive: true});
      // A change made while the page loaded is taken up at once.
      const values = this.typographyHere();
      if (values) this.restyle(values);
    });
    output.append(header, this.frame);
    root.append(setup, output);
  }

  /** Publish is on screen: exports and saved publications are read again, and a live preview follows the text. */
  async show() {
    if (this.disposed || this.shown) return;
    this.shown = true;
    this.root.hidden = false;
    const scroll = this.restart ? 0 : this.frameScroll;
    if (scroll) requestAnimationFrame(() => this.frame.contentWindow?.scrollTo(0, scroll));
    clearInterval(this.poll);
    this.poll = window.setInterval(() => {
      if (this.shown) void this.loadTasks(this.taskCursor).catch(() => {});
    }, 1000);
    // Settings may have drawn the appearance controls since; they come back on the publication layer.
    if (this.typography.open) await this.appearance.publicationPanel(this.typographyBody).catch(report);
    // The text may have changed meanwhile: its problems are counted again.
    if (this.live && !this.pending && this.shown) {
      this.problemsFor = '';
      this.schedulePreview(0, true);
    }
    try {
      await this.refresh();
      await this.loadTasks(this.taskCursor);
    } catch (error) {
      this.status.textContent = error instanceof Error ? error.message : 'History is unavailable.';
    }
  }
  /** Another mode is on screen: what Publish holds stays, and an export it started keeps running. */
  hide() {
    if (!this.shown) return;
    try {
      this.frameScroll = this.frame.contentWindow?.scrollY ?? 0;
    } catch {
      this.frameScroll = 0;
    }
    this.shown = false;
    this.root.hidden = true;
    clearInterval(this.poll);
    clearTimeout(this.previewTimer);
    this.previewEpoch++;
    this.liveStatus.textContent = '';
  }
  /** The project was read again, or another edition was chosen in the bar: the setup follows a new edition. */
  follow(project: ProjectDetail, edition: Edition) {
    const moved = edition.translation_edition_id !== this.current.translation_edition_id;
    this.project = project;
    this.current = edition;
    const source = moved ? edition.source_edition_id : this.source.value;
    this.source.replaceChildren();
    for (const item of project.source_editions) {
      const option = el('option', '', item.name);
      option.value = item.source_edition_id;
      this.source.append(option);
    }
    this.source.value = [...this.source.options].some(o => o.value === source)
      ? source
      : edition.source_edition_id;
    if (moved) this.edition.value = '';
    this.editions(moved ? edition.translation_edition_id : undefined);
    if (moved) {
      this.restart = true;
      if (this.live) this.schedulePreview();
    }
  }
  /** Opens the typography section, as Settings › Appearance does for a publication. */
  async openTypography() {
    if (!this.typography.open) this.typography.open = true;
    else await this.appearance.publicationPanel(this.typographyBody);
    this.typography.querySelector('summary')?.focus({preventScroll: true});
    this.reveal(this.typography, false);
  }
  /** Brings a section to the top of the setup, which scrolls on its own (or with the preview, when the two stack); the
   * window round it stays where it is. */
  private reveal(node: HTMLElement, smooth = true) {
    const setup = node.closest<HTMLElement>('.publish-setup-body');
    if (!setup) return;
    const box = setup.scrollHeight > setup.clientHeight + 1 ? setup : this.root;
    box.scrollTo({
      top: node.getBoundingClientRect().top - box.getBoundingClientRect().top + box.scrollTop,
      behavior: smooth ? 'smooth' : 'auto'
    });
  }
  dispose() {
    this.hide();
    this.unwatch();
    this.disposed = true;
    this.root.remove();
  }

  private editions(prefer?: string) {
    const previous = prefer ?? (this.edition.value || this.current.translation_edition_id);
    this.edition.replaceChildren();
    for (const item of this.project.editions.filter(e => e.source_edition_id === this.source.value)) {
      const option = el('option', '', `${item.name} · ${item.target_language}`);
      option.value = item.translation_edition_id;
      this.edition.append(option);
    }
    if ([...this.edition.options].some(o => o.value === previous)) this.edition.value = previous;
    this.syncEdition();
  }
  private syncEdition() {
    this.edition.disabled = this.layout.value === 'source';
  }
  private selectedFiles() {
    return [...this.files.querySelectorAll<HTMLInputElement>('input:checked')].map(
      input => input.value as Format
    );
  }
  private syncFiles() {
    const chosen = this.selectedFiles();
    this.create.disabled = this.pending || !chosen.length;
    this.printFriendly.disabled = !chosen.includes('pdf');
  }
  private request() {
    return {
      source_edition_id: this.source.value,
      translation_edition_id: this.layout.value === 'source' ? null : this.edition.value,
      layout: this.layout.value as Layout,
      mode: this.mode.value as 'draft' | 'final',
      annotation_types: [...this.notes.querySelectorAll<HTMLInputElement>('input:checked')].map(n => n.value),
      include_metadata: this.includeMetadata.checked,
      print_friendly_pdf: this.printFriendly.checked
    };
  }

  /** Create publication: the current text and typography, frozen, then the chosen files made from them. */
  private async publish() {
    if (this.pending) return;
    this.previewEpoch++;
    clearTimeout(this.previewTimer);
    this.pending = true;
    this.controls.disabled = this.create.disabled = true;
    this.findings.replaceChildren();
    this.status.textContent = 'Saving current text and typography…';
    this.root.setAttribute('aria-busy', 'true');
    const request = this.request(),
      project = this.projectId;
    try {
      await this.flush();
      this.status.textContent = 'Capturing the complete text…';
      const document = await api<{document_id: string}>(
        `/projects/${project}/publication-documents`,
        'POST',
        request
      );
      const chosen = this.selectedFiles();
      this.status.textContent = 'Preparing files… Completed files appear in Saved publications.';
      let task = await api<ExportTask>(`/projects/${project}/publication-tasks`, 'POST', {
        operation_id: operation(),
        render: {document_id: document.document_id, formats: chosen}
      });
      await this.loadTasks();
      while (!this.disposed && ['queued', 'running'].includes(task.state)) {
        await new Promise(resolve => setTimeout(resolve, 200));
        task = await api<ExportTask>(`/publication-tasks/${task.task_id}`);
      }
      if (this.disposed) return;
      if (task.state !== 'completed')
        throw new Error(task.error ?? `Publication ${task.state}. Retry from export tasks.`);
      this.live = false;
      this.selected = task.publication_id;
      await this.refresh();
      this.status.textContent = 'Publication saved.';
      if (!this.shown) notify('Publication saved. Its files are in Publish.');
    } catch (error) {
      if (this.disposed) return;
      this.status.textContent = error instanceof Error ? error.message : 'Publication could not finish.';
      if (error instanceof ApiError)
        this.renderProblems(
          this.findings,
          (error.diagnostics ?? []) as Finding[],
          request.translation_edition_id
        );
      if (!this.shown) notify(this.status.textContent, true);
    } finally {
      this.pending = false;
      this.controls.disabled = false;
      this.syncEdition();
      this.syncFiles();
      this.root.removeAttribute('aria-busy');
    }
  }

  /** A change of what is published starts the preview at the beginning of the text; returning to Publish, Refresh or a
   * typography change keeps the place in it. */
  private schedulePreview(delay = 300, keep = false) {
    clearTimeout(this.previewTimer);
    if (this.shown) this.previewTimer = window.setTimeout(() => void this.preview(keep), delay);
  }
  /** One page of the live preview's passages, from `start`. */
  private previewPage(request: unknown, start: number, limit = page) {
    return api<Preview>(
      `/projects/${this.projectId}/publication-preview?start=${start}&limit=${limit}&workbench_fonts=true`,
      'POST',
      request
    );
  }
  /** The live preview: the current text as it would be published now, saving nothing. It shows the first passages at once
   * and adds the next as the reader nears them, so the text runs on to its end in one page. */
  private async preview(keep = false) {
    clearTimeout(this.previewTimer);
    if (this.pending || this.disposed || !this.shown) return;
    const ticket = ++this.previewEpoch,
      request = this.request(),
      returning = !this.live;
    this.live = true;
    this.selected = null;
    this.markSelected();
    this.liveStatus.textContent = 'Preparing preview…';
    try {
      await this.flush();
      const setup = JSON.stringify(request);
      if (setup !== this.problemsFor) void this.countProblems(request, setup);
      const result = await this.previewPage(request, 0);
      if (ticket !== this.previewEpoch || this.pending || this.disposed || !this.live) return;
      // Drawn again, the preview keeps its place in the text: it reaches as far as it did, then scrolls back there.
      let place = 0;
      try {
        place =
          keep && !returning && !this.restart ? this.frame.contentWindow?.scrollY || this.frameScroll : 0;
      } catch {
        place = 0;
      }
      this.frame.addEventListener('load', () => void this.reach(ticket, request, place), {once: true});
      // The page is drawn in the typography as it stands here, saved or not, so it never shows an older one first.
      const values = this.typographyHere(),
        bindings = values ? this.bindings(values) : [];
      this.applied = new Map(bindings);
      const html = bindings.length
        ? result.html.replace(
            '<html ',
            `<html style="${attribute(bindings.map(([name, value]) => `${name}:${value}`).join(';'))}" `
          )
        : result.html;
      this.frame.removeAttribute('src');
      this.frame.srcdoc = html;
      this.frameScroll = 0;
      this.restart = false;
      this.frame.hidden = false;
      this.result.replaceChildren(
        el('h3', '', `${request.mode === 'final' ? 'Final' : 'Draft'} preview · ${layouts[request.layout]}`)
      );
      this.result.append(this.problems);
      this.extending = null;
      this.reached = {
        loaded: result.shown_units,
        next: result.next_start,
        total: result.total_units,
        problems: new Set(result.diagnostics.map(problem))
      };
      this.tellReach();
      this.liveStatus.textContent = '';
    } catch (error) {
      if (ticket === this.previewEpoch)
        this.liveStatus.textContent = error instanceof Error ? error.message : 'Preview failed.';
    }
  }
  /** Once the page is drawn, the preview follows the reader: it reaches back to where they were, then adds the next
   * passages before they come into view. */
  private async reach(ticket: number, request: unknown, place: number) {
    const view = this.frame.contentWindow,
      document = this.frameDocument();
    if (!view || !document || ticket !== this.previewEpoch) return;
    while (
      place &&
      ticket === this.previewEpoch &&
      this.reached.next !== null &&
      document.documentElement.scrollHeight < place + view.innerHeight
    )
      if (!(await this.extend(ticket, request))) break;
    if (ticket !== this.previewEpoch) return;
    if (place) view.scrollTo(0, place);
    for (const event of ['scroll', 'resize'])
      view.addEventListener(event, () => this.onward(ticket, request), {passive: true});
    this.onward(ticket, request);
  }
  /** Adds the next passages when the reader comes within a few screens of the last the preview holds. */
  private onward(ticket: number, request: unknown) {
    const view = this.frame.contentWindow,
      document = this.frameDocument();
    if (!view || !document || ticket !== this.previewEpoch || this.extending || this.reached.next === null)
      return;
    if (view.scrollY + view.innerHeight * (1 + ahead) < document.documentElement.scrollHeight) return;
    void this.extend(ticket, request).then(added => {
      if (added) this.onward(ticket, request);
    });
  }
  /** Adds the next page of passages to the end of the preview, in place: its passages after the last, and its notes among
   * the notes in their numbers' order (notes are numbered over the whole text; a note on the whole project comes with
   * every page, and is kept once). Says how far the preview now reaches, and whether it added them. */
  private extend(ticket: number, request: unknown): Promise<boolean> {
    const start = this.reached.next;
    // A hidden Publish draws nothing: it draws the preview again when it is back.
    if (this.extending || start === null || !this.shown) return Promise.resolve(false);
    const added = (async () => {
      try {
        const result = await this.previewPage(request, start),
          document = this.frameDocument();
        if (ticket !== this.previewEpoch || !this.live || !document || start !== this.reached.next)
          return false;
        const incoming = new DOMParser().parseFromString(result.html, 'text/html'),
          article = document.querySelector('article')!,
          notes = article.querySelector(':scope > .notes'),
          provenance = article.querySelector(':scope > .provenance');
        for (const node of incoming.querySelectorAll('article > .source-wrapper-heading, article > .unit'))
          article.insertBefore(document.importNode(node, true), notes ?? provenance);
        const more = incoming.querySelector('article > .notes'),
          list = notes?.querySelector('ol');
        if (more && list)
          for (const item of more.querySelectorAll<HTMLLIElement>('ol > li')) {
            if (document.getElementById(item.id)) continue;
            const after = [...list.children].find(held => Number(held.getAttribute('value')) > item.value);
            list.insertBefore(document.importNode(item, true), after ?? null);
          }
        else if (more) article.insertBefore(document.importNode(more, true), provenance);
        for (const finding of result.diagnostics) this.reached.problems.add(problem(finding));
        this.reached.loaded += result.shown_units;
        this.reached.next = result.next_start;
        this.reached.total = result.total_units;
        this.tellReach(document);
        // A page that failed earlier has come now: its error is gone.
        this.liveStatus.textContent = '';
        return true;
      } catch (error) {
        if (ticket === this.previewEpoch)
          this.liveStatus.textContent = error instanceof Error ? error.message : 'Preview failed.';
        return false;
      }
    })();
    this.extending = added;
    void added.finally(() => {
      if (this.extending === added) this.extending = null;
    });
    return added;
  }
  /** Says how far the live preview reaches, above it and, once it holds more than its first passages, in its draft line
   * (draft_status() in publication_content.py words the first). */
  private tellReach(document?: Document) {
    const {loaded, total} = this.reached,
      problems = this.reached.problems.size;
    this.previewLabel.textContent = `Unsaved · passages 1–${loaded} of ${total}`;
    const line = document?.querySelector('article > .draft-status');
    if (line)
      line.textContent =
        'Draft publication · ' +
        (problems ? `${problems} problem${problems === 1 ? '' : 's'}` : 'no problems') +
        ` for a final publication in passages 1–${loaded}.`;
  }

  /** The publication typography of this project as Typography holds it, or nothing while appearance follows another project. */
  private typographyHere() {
    return this.appearance.projectId === this.projectId ? this.appearance.publicationValues() : null;
  }
  /** Each value as the publication's stylesheet binds it to its custom property (binding() in publication_render.py). */
  private bindings(values: Values): [string, string][] {
    return this.appearance.parameters.map(p => [
      p.css,
      p.type === 'number'
        ? `${values[p.key]}${p.unit}`
        : p.type === 'select' && !p.keyword
          ? `"${values[p.key]}"`
          : String(values[p.key])
    ]);
  }
  /** The live preview's page, once it is drawn. */
  private frameDocument() {
    try {
      const page = this.frame.contentDocument;
      return page?.querySelector('article') ? page : null;
    } catch {
      return null;
    }
  }
  /** A typography change, taken by the live preview where it stands: the page's custom properties change and each kind of text
   * glides to its new size and spacing, with the passage being read held in place. Nothing is fetched or drawn again. */
  private restyle(values: Values) {
    if (!this.shown || !this.live || this.frame.hidden || this.appearance.projectId !== this.projectId)
      return;
    const document = this.frameDocument();
    if (!document) return;
    const changed = this.bindings(values).filter(([name, value]) => this.applied.get(name) !== value);
    if (!changed.length) return;
    const keep = this.hold(document);
    for (const [name, value] of changed) {
      document.documentElement.style.setProperty(name, value);
      this.applied.set(name, value);
    }
    keep();
    if (this.lacksFaces(document, values)) void this.loadFaces(values);
  }
  /** Holds the passage at the top of the preview where it is while the page glides to its new typography: the passage, or the
   * share of it above the top edge, stays put for as long as the change takes. */
  private hold(document: Document) {
    const view = document.defaultView,
      anchor = [...document.querySelectorAll<HTMLElement>('article > *')].find(
        node => node.getBoundingClientRect().bottom > 1
      );
    if (!view || !anchor) return () => {};
    const before = anchor.getBoundingClientRect(),
      share = before.top < 0 ? -before.top / Math.max(1, before.height) : null;
    return () => {
      cancelAnimationFrame(this.holding);
      const until = performance.now() + 360;
      const step = () => {
        if (!anchor.isConnected) return;
        const now = anchor.getBoundingClientRect(),
          off = now.top - (share === null ? before.top : -share * now.height);
        if (Math.abs(off) >= 0.5) view.scrollBy(0, off);
        if (performance.now() < until) this.holding = requestAnimationFrame(step);
      };
      step();
    };
  }
  /** Whether the page lacks a face the typography names: a library whose fonts the preview embeds sends only the faces in use. */
  private lacksFaces(document: Document, values: Values) {
    const declared = new Set<string>();
    document.fonts.forEach(face => declared.add(face.family.replace(/^["']|["']$/g, '')));
    return faces.some(key => !declared.has(String(values[key])));
  }
  /** Draws the stylesheet again for faces the page lacks, and puts it in place of the old one, so nothing else is drawn. */
  private async loadFaces(values: Values) {
    const wanted = faces.map(key => values[key]).join('|');
    if (this.facing === wanted) return;
    const ticket = ++this.facesEpoch,
      drawn = this.previewEpoch,
      request = this.request();
    this.facing = wanted;
    try {
      await this.flush();
      // Only the stylesheet is wanted, and every page carries the whole of it.
      const result = await this.previewPage(request, 0, 1);
      const current = this.frameDocument(),
        sheet = new DOMParser().parseFromString(result.html, 'text/html').querySelector('head > style');
      if (ticket !== this.facesEpoch || drawn !== this.previewEpoch || !this.live || !current || !sheet)
        return;
      const style = current.querySelector('head > style');
      if (style) style.textContent = sheet.textContent;
    } catch {
      /* The preview keeps the faces it has until it is drawn again. */
    } finally {
      if (this.facing === wanted) this.facing = '';
    }
  }

  private async loadTasks(before = 0) {
    this.taskCursor = before;
    const result = await api<{items: ExportTask[]; next_before: number | null}>(
      `/projects/${this.projectId}/publication-tasks?before=${before}`
    );
    if (this.disposed) return;
    // A finished export appears in the saved publications on its own (C5).
    const known = new Set(
      [...this.history.querySelectorAll<HTMLElement>('[data-publication]')].map(
        node => node.dataset.publication
      )
    );
    const finished = result.items.flatMap(task =>
      task.publication_id &&
      !task.publication_removed &&
      !known.has(task.publication_id) &&
      !this.sought.has(task.publication_id)
        ? [task.publication_id]
        : []
    );
    if (
      finished.length ||
      result.items.some(task => task.publication_removed && known.has(task.publication_id ?? undefined))
    ) {
      finished.forEach(id => this.sought.add(id));
      void this.refresh().catch(() => {});
    }
    this.taskList.replaceChildren();
    for (const task of result.items) {
      const card = el('section', 'completion-card');
      card.append(el('p', '', `${task.state} · ${task.formats.join(', ')} · attempt ${task.attempts}`));
      if (task.error) card.append(el('p', 'finding', task.error));
      const actions = el('div', 'panel-actions');
      if (['queued', 'running', 'paused'].includes(task.state))
        actions.append(
          button(
            'Cancel export',
            async () => {
              await api(`/publication-tasks/${task.task_id}/control`, 'POST', {
                operation_id: operation(),
                expected_version: task.entity_version,
                action: 'cancel'
              });
              await this.loadTasks(before);
            },
            'quiet'
          )
        );
      if (['failed', 'cancelled', 'paused'].includes(task.state))
        actions.append(
          button(
            'Retry export',
            async () => {
              await api(`/publication-tasks/${task.task_id}/control`, 'POST', {
                operation_id: operation(),
                expected_version: task.entity_version,
                action: 'retry'
              });
              await this.loadTasks(before);
            },
            'quiet'
          )
        );
      if (task.publication_id && !task.publication_removed)
        actions.append(
          button(
            'Open saved export',
            async () => {
              this.live = false;
              this.selected = task.publication_id;
              await this.refresh();
            },
            'quiet'
          )
        );
      if (actions.childElementCount) card.append(actions);
      this.taskList.append(card);
    }
    const more = el('div', 'panel-actions');
    if (before) more.append(button('Newest export tasks', () => this.loadTasks(), 'quiet'));
    if (result.next_before !== null)
      more.append(button('Older export tasks', () => this.loadTasks(result.next_before!), 'quiet'));
    if (more.childElementCount) this.taskList.append(more);
    if (!result.items.length) this.taskList.append(el('p', 'muted', 'No export tasks.'));
  }

  /** Counts the whole text's problems for a final publication with this setup, beside the preview's page. */
  private async countProblems(request: ReturnType<Publications['request']>, setup: string) {
    const ticket = ++this.problemsEpoch;
    this.problemsFor = setup;
    this.problems.setAttribute('aria-busy', 'true');
    if (!this.problems.childElementCount)
      this.problems.append(el('p', 'muted', 'Counting problems for a final publication…'));
    try {
      const result = await api<Problems>(`/projects/${this.projectId}/publication-problems`, 'POST', request);
      if (ticket !== this.problemsEpoch || this.disposed) return;
      this.renderProblems(this.problems, result.diagnostics, request.translation_edition_id);
      if (!result.diagnostics.length)
        this.problems.append(el('p', 'muted', 'No problems for a final publication.'));
    } catch (error) {
      if (ticket !== this.problemsEpoch) return;
      this.problemsFor = '';
      this.problems.replaceChildren(
        el('p', 'muted', error instanceof Error ? error.message : 'The problems could not be counted.')
      );
    } finally {
      if (ticket === this.problemsEpoch) this.problems.removeAttribute('aria-busy');
    }
  }

  /** What keeps a publication from being final, in one word: problems (E2). One line for each kind says how many
   * passages it holds and links to them; a problem with a note names no passage. */
  private renderProblems(container: HTMLElement, diagnostics: Finding[], edition: string | null | undefined) {
    container.replaceChildren();
    if (!diagnostics.length) return;
    const kinds = new Map<string, {message: string; passages: number[]; others: number}>();
    for (const item of diagnostics) {
      const kind = kinds.get(item.code) ?? {message: item.message, passages: [], others: 0};
      kinds.set(item.code, kind);
      const passage = /^segments\.(\d+)$/.exec(item.path)?.[1];
      if (passage) kind.passages.push(Number(passage));
      else kind.others++;
    }
    const list = el('ul', 'publication-findings');
    for (const kind of kinds.values()) {
      const row = el('li'),
        shown = kind.passages.slice(0, named);
      // Every problem of the kind counts: its passages, and the notes it names, which name no passage (#393).
      const passages = kind.passages.length ? count(kind.passages.length, 'passage') : '';
      const many =
        passages && kind.others
          ? `${passages} and ${count(kind.others, 'note')}`
          : passages || (kind.others > 1 ? `${kind.others}` : '');
      row.append(
        el(
          'span',
          'publication-finding-what',
          `${kind.message.replace(/\.$/, '')}${many ? ` · ${many}` : ''}`
        )
      );
      if (shown.length) {
        const links = el('span', 'publication-finding-passages');
        for (const id of shown) {
          const link = button(
            String(id),
            () => this.openPassage(edition ?? null, id).catch(report),
            'quiet publication-passage'
          );
          link.setAttribute('aria-label', passageLabel(id));
          link.dataset.tooltip = `Open ${passageLabel(id)} in Translate`;
          links.append(link);
        }
        if (kind.passages.length > shown.length)
          links.append(el('span', 'muted', `and ${kind.passages.length - shown.length} more`));
        row.append(links);
      }
      list.append(row);
    }
    // Each passage once, however many problems it has (#421), and the notes problems name apart from passages.
    const passages = new Set([...kinds.values()].flatMap(kind => kind.passages)).size,
      notes = [...kinds.values()].reduce((sum, kind) => sum + kind.others, 0);
    const where = [passages && count(passages, 'passage'), notes && count(notes, 'note')]
      .filter(Boolean)
      .join(' and ');
    const details = el('details');
    details.append(
      el(
        'summary',
        '',
        `${count(diagnostics.length, 'problem')}${where ? ` in ${where}` : ''} for a final publication`
      ),
      list
    );
    container.append(details);
  }

  /** Reads the saved publications again, and shows the selected one when the preview is showing a saved one. */
  private async refresh() {
    const ticket = ++this.historyEpoch;
    const rows = await api<History[]>(`/projects/${this.projectId}/publication-history`);
    if (this.disposed || ticket !== this.historyEpoch) return;
    this.history.replaceChildren();
    if (!rows.length) this.history.append(el('p', 'muted', 'No publications yet.'));
    for (const row of rows) {
      const item = button(
        '',
        () => {
          this.live = false;
          this.showSaved(row);
        },
        'publication-history-item'
      );
      item.dataset.publication = row.snapshot.publication_id;
      item.append(
        el(
          'strong',
          '',
          `${row.document.mode === 'final' ? 'Final' : 'Draft'} · ${row.document.edition_name || row.document.source_name}`
        ),
        el('span', '', layouts[row.document.layout]),
        stamped(el('small', 'muted'), row.snapshot.created_at)
      );
      const card = el('div', 'publication-history-card');
      const remove = iconButton('close', 'Delete saved publication', () => this.deleteSaved(row));
      remove.classList.add('publication-history-delete');
      card.append(item, remove);
      this.history.append(card);
    }
    this.markSelected();
    const chosen = !this.live
      ? (rows.find(r => r.snapshot.publication_id === this.selected) ?? rows[0])
      : undefined;
    if (chosen) this.showSaved(chosen);
    else if (!this.live) {
      this.live = true;
      this.selected = null;
      this.schedulePreview(0);
    }
  }
  private deleteSaved(row: History) {
    const id = row.snapshot.publication_id,
      confirmation = dialog('Delete this saved publication?');
    const remove = button(
      'Delete publication',
      async () => {
        remove.disabled = true;
        try {
          await api(`/publications/${id}`, 'DELETE');
          confirmation.close();
          await this.refresh();
          this.status.textContent = 'Publication deleted.';
        } finally {
          remove.disabled = false;
        }
      },
      'primary'
    );
    confirmation.append(
      el('p', '', row.document.title),
      dialogActions(
        button('Cancel', () => confirmation.close(), 'quiet'),
        remove
      )
    );
  }
  private markSelected() {
    for (const item of this.history.querySelectorAll<HTMLButtonElement>('[data-publication]')) {
      const selected = item.dataset.publication === this.selected;
      item.classList.toggle('selected', selected);
      item.setAttribute('aria-pressed', String(selected));
    }
  }
  private publishToReader(row: History) {
    const panel = dialog('Publish to Padma Reader'),
      token = el('input'),
      restricted = el('input');
    token.type = 'password';
    token.autocomplete = 'off';
    token.maxLength = 512;
    restricted.type = 'checkbox';
    const status = el('p', 'publish-status');
    status.setAttribute('role', 'status');
    const create = button(
      'Create Reader pull request',
      async () => {
        const credential = token.value.trim();
        if (!credential) return;
        token.value = '';
        token.disabled = restricted.disabled = create.disabled = true;
        status.textContent = 'Opening the Reader pull request…';
        try {
          await api<ReaderPublication>(`/publications/${row.snapshot.publication_id}/reader`, 'POST', {
            github_token: credential,
            restricted: restricted.checked
          });
          panel.close();
          await this.refresh();
          this.status.textContent = 'Reader pull request opened.';
        } catch (error) {
          status.textContent = error instanceof Error ? error.message : 'Reader publication failed.';
          token.disabled = restricted.disabled = false;
          token.focus();
        }
      },
      'primary'
    );
    create.disabled = true;
    token.addEventListener('input', () => {
      create.disabled = !token.value.trim();
    });
    panel.append(
      el(
        'p',
        '',
        'A pull request puts the Tibetan and English files in the public Reader repository. The text appears in Padma Reader after merge and deployment.'
      ),
      field(
        'GitHub token',
        token,
        'Use a token with Contents and Pull requests write access to Lotus-King-Research/Reader.'
      ),
      field(
        'Require reader acknowledgement',
        restricted,
        'Reader asks about authorization before opening the text. The files are public.'
      ),
      status,
      dialogActions(
        button('Cancel', () => panel.close(), 'quiet'),
        create
      )
    );
  }

  /** A saved publication: its fixed text in the frame, its files to download and its checks. */
  private showSaved(row: History) {
    this.previewEpoch++;
    clearTimeout(this.previewTimer);
    this.liveStatus.textContent = '';
    this.frameScroll = 0;
    this.frame.removeAttribute('srcdoc');
    this.previewLabel.textContent = 'Saved publication · fixed text, typography and fonts';
    this.selected = row.snapshot.publication_id;
    this.markSelected();
    this.result.replaceChildren();
    const title = el(
      'h3',
      '',
      `${row.document.mode === 'final' ? 'Final' : 'Draft'} · ${layouts[row.document.layout]}`
    );
    this.result.append(
      title,
      stamped(
        el(
          'p',
          'muted',
          `${row.document.edition_name || row.document.source_name} · ${row.unit_count} passages · ${row.annotation_count} notes · `
        ),
        row.snapshot.created_at
      )
    );
    const links = el('nav', 'publication-downloads');
    links.setAttribute('aria-label', 'Download publication');
    for (const output of row.snapshot.outputs) {
      const link = el('a', 'publication-download', formats[output.format]);
      link.href = `/api/publications/${row.snapshot.publication_id}/outputs/${output.format}`;
      link.download = '';
      link.title = `${formats[output.format]} · ${Math.ceil(output.byte_count / 1024)} KB`;
      links.append(link);
    }
    this.result.append(links);
    const details = el('div');
    this.renderProblems(details, row.diagnostics, row.document.translation_edition_id);
    this.result.append(details);
    if (row.reader_publication) {
      const link = el('a', 'publication-download', 'Reader pull request');
      link.href = row.reader_publication.pull_request_url;
      link.target = '_blank';
      link.rel = 'noopener noreferrer';
      links.append(link);
    } else if (
      row.document.mode === 'final' &&
      row.document.target_language === 'en' &&
      this.project.project.source_language === 'bo'
    ) {
      this.result.append(button('Publish to Padma Reader…', () => this.publishToReader(row), 'quiet'));
    }
    this.frame.hidden = false;
    const url = `/api/publications/${row.snapshot.publication_id}/preview`;
    if (this.frame.getAttribute('src') !== url) this.frame.src = url;
  }
}
