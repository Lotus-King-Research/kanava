import type {Workbench} from '../main';
import {recoveryStorage} from '../account';
import {processingControls} from '../processing_controls';
import {pipelineControls, pipelineDefaults, wordMatchingControl, wordMatchingHint} from '../project_pipeline';
import {LibraryBrowser} from '../library_browser';
import {completedImportForm} from '../completed_import';
import {dictionaryChoices, type DictionaryAccess} from '../dictionary_access';
import {api, button, dialog, dialogActions, el, field, input, select} from '../client';
import {insertPlainText, readText} from '../text';
import type {Project} from '../types';

// The Library place: one ledger of every project, and New project. Its code loads when the Library first opens (#438).
/** The three ways to start a project, in the New project dialog. */
export type NewWay = 'text' | 'golden' | 'import';
/** Opens a project chosen in the Library; choosing the project already open closes the Library, as Close does. */
async function openFromLibrary(this: Workbench, id: string, reopen = false) {
  if (reopen || id !== this.project?.project.project_id) await this.goToText(id);
  if (this.fullscreen?.name === 'library') await this.closePlace();
}
/** The Library: one ledger of every project, at home and over an open text (one view, 5 Dec 2026). */
export async function libraryPlace(this: Workbench, body: HTMLElement, actions: HTMLElement) {
  // The List/Table choice is gone; forget the layout an earlier version remembered.
  try {
    recoveryStorage.removeItem('kanava-library-layout');
  } catch {
    /* Nothing to forget. */
  }
  this.libraryBrowser?.dispose();
  const content = el('div', 'library-ledger-place');
  body.replaceChildren(content);
  body.dataset.layout = 'ledger';
  // The ledger takes the Library's own measure, wide enough for its columns; the header follows (places.css).
  const frame = body.closest<HTMLElement>('.fullscreen-view, .library-home');
  if (frame) frame.dataset.width = 'ledger';
  // New project is the Library's own action: a Tibetan text, a Golden Edition or completed work.
  const create = this.commands.bind(
    button('New project', () => newProject.call(this, 'text'), 'primary library-new-project'),
    'new'
  );
  actions.prepend(create);
  const browser = new LibraryBrowser(
    content,
    this.project?.project.project_id ?? null,
    libraryHost.call(this, (id, reopen) =>
      this.project ? openFromLibrary.call(this, id, reopen) : this.goToText(id)
    )
  );
  this.libraryBrowser = browser;
  await browser.mount();
  if (body.isConnected && !body.closest('[inert]') && this.libraryBrowser === browser) browser.focus();
}
function libraryHost(this: Workbench, open: (id: string, reopen?: boolean) => Promise<void>) {
  return {
    open,
    focusOpened: () => this.appbar.querySelector<HTMLElement>('.bar-title')?.focus({preventScroll: true}),
    create: () => newProject.call(this, 'text'),
    settings: (id: string) => this.openSettings('general', id),
    recent: () => this.recent(),
    openPassage: (project: string, edition: string, segment: number) =>
      this.jump(async () => {
        await this.closeFullscreen(false);
        await this.openBookmark({project, edition, view: 'editor', passage: segment});
        // Where the findings that wait for you are: the passage's Review.
        if (
          this.project?.project.project_id === project &&
          this.edition?.translation_edition_id === edition &&
          this.active === segment
        )
          await this.showFindings(segment, edition);
      })
  };
}
/** New project: the one way in for every project, started from a Tibetan text to translate, a Golden Edition to prepare
 * from witnesses, or completed work to import. */
export async function newProject(this: Workbench, way: NewWay = 'text') {
  const dictionaryAccess = await api<DictionaryAccess>('/dictionaries/access');
  const dictionaries = dictionaryChoices(dictionaryAccess);
  const modal = dialog('New project', true);
  const ways: [NewWay, string, string][] = [
    [
      'text',
      'Tibetan text',
      'Paste a Tibetan text or give a Lotsawa House link. Kanava divides it into passages and starts translating.'
    ],
    [
      'golden',
      'Golden Edition',
      'Collate witnesses of a Tibetan text into one edited source first. Kanava makes the translation project when the edition is ready.'
    ],
    ['import', 'Completed work', 'Bring in a finished translation from a Kanava completed-work file.']
  ];
  const choices = el('div', 'segmented new-project-ways'),
    lead = el('p', 'muted new-project-lead');
  choices.setAttribute('role', 'group');
  choices.setAttribute('aria-label', 'Start from');
  const title = input('', 'Text title'),
    author = input('', 'Author');
  const metadata = el('div', 'form-columns');
  metadata.append(field('Title', title), field('Author', author));
  // A Tibetan text to translate.
  const mode = select(
    [
      {label: 'Paste Tibetan text', value: 'paste'},
      {label: 'Lotsawa House URL', value: 'url'}
    ],
    'paste'
  );
  const text = el('div', 'source-import tibetan editable');
  text.contentEditable = 'true';
  text.role = 'textbox';
  text.ariaMultiLine = 'true';
  text.dataset.placeholder = 'Paste the Tibetan source here…';
  text.setAttribute('aria-label', 'Tibetan source');
  text.addEventListener('paste', e => {
    e.preventDefault();
    insertPlainText(text, e.clipboardData?.getData('text/plain') ?? '');
  });
  const keepLines = el('input');
  keepLines.type = 'checkbox';
  const lineBreaks = field(
    'Keep source line breaks',
    keepLines,
    'Each nonblank line becomes one passage. Kanava identifies titles, headings, and verse.'
  );
  const url = input('', 'https://www.lotsawahouse.org/bo/…');
  url.type = 'url';
  url.hidden = true;
  mode.onchange = () => {
    text.hidden = lineBreaks.hidden = mode.value !== 'paste';
    url.hidden = mode.value !== 'url';
  };
  const processing = processingControls(),
    pipeline = pipelineDefaults(),
    controls = pipelineControls(pipeline);
  const includeWord = el('input');
  includeWord.type = 'checkbox';
  // Word matching as Settings has it (cohesion C22): its own switch, after the pipeline's.
  let choseMatching = false;
  const wordMatching = wordMatchingControl(
    includeWord.checked,
    enabled => {
      choseMatching = true;
      return enabled;
    },
    false,
    wordMatchingHint + ' You can change this later in Settings.'
  );
  includeWord.onchange = () => {
    if (!choseMatching) wordMatching.setDefault(includeWord.checked);
  };
  const create = button(
    'Create project',
    async () => {
      create.disabled = true;
      try {
        const stages = controls.fullyAutomatic
          ? {fully_automatic: true}
          : {
              auto_translate: pipeline.auto_translate,
              auto_review: pipeline.auto_review,
              final_edit: pipeline.final_edit
            };
        const result = await api<{project: Project}>('/projects', 'POST', {
          title: title.value,
          author: author.value,
          text: mode.value === 'paste' ? readText(text) : null,
          url: mode.value === 'url' ? url.value : null,
          preserve_source_lines: mode.value === 'paste' && keepLines.checked,
          target_language: 'en',
          include_word_translation: includeWord.checked,
          word_matching: wordMatching.enabled,
          processing: processing.value(),
          ...stages,
          prepare_signoff: pipeline.prepare_signoff,
          auto_fix: {enabled: pipeline.auto_fix, rounds: Number(controls.rounds.value)},
          reference_dictionaries: dictionaries.value()
        });
        modal.close();
        await this.reloadLibrary();
        await this.openProject(result.project.project_id);
      } finally {
        create.disabled = false;
      }
    },
    'primary'
  );
  const textPart = el('div', 'new-project-part');
  textPart.dataset.way = 'text';
  textPart.append(
    field('Source', mode),
    text,
    url,
    lineBreaks,
    field('Include Word translation', includeWord, 'This choice is available only during project setup.'),
    processing.container,
    controls.section,
    wordMatching.section,
    dictionaries.root
  );
  // A Golden Edition: its place takes the witnesses and lists the preparations already started.
  const goldenPart = el('div', 'new-project-part');
  goldenPart.dataset.way = 'golden';
  goldenPart.append(
    el(
      'p',
      '',
      'Golden Edition opens with this title and author. Add the witnesses there, then prepare the edition. Preparations already started are listed there to resume.'
    )
  );
  const golden = button(
    'Continue to Golden Edition',
    async () => {
      modal.close();
      await this.openFullscreen('golden', {golden: {title: title.value, author: author.value}});
    },
    'primary'
  );
  // Completed work, from a Kanava file.
  const importPart = el('div', 'new-project-part');
  importPart.dataset.way = 'import';
  completedImportForm(
    modal,
    importPart,
    libraryHost.call(this, (id, reopen) =>
      this.project ? openFromLibrary.call(this, id, reopen) : this.goToText(id)
    )
  );
  let footer: HTMLElement = el('div');
  const choose = (next: NewWay, focus = true) => {
    for (const choice of choices.querySelectorAll<HTMLElement>('[data-way]'))
      choice.setAttribute('aria-pressed', String(choice.dataset.way === next));
    lead.textContent = ways.find(([key]) => key === next)![2];
    textPart.hidden = next !== 'text';
    goldenPart.hidden = next !== 'golden';
    importPart.hidden = next !== 'import';
    metadata.hidden = next === 'import';
    const actions =
      next === 'text'
        ? dialogActions(create)
        : next === 'golden'
          ? dialogActions(golden)
          : el('div', 'new-project-actions');
    footer.replaceWith(actions);
    footer = actions;
    if (focus)
      (next === 'text'
        ? text
        : next === 'golden'
          ? title
          : importPart.querySelector<HTMLElement>('input[type=file]')
      )?.focus();
  };
  for (const [value, label] of ways) {
    const choice = button(label, () => choose(value), 'segment');
    choice.dataset.way = value;
    choices.append(choice);
  }
  // The Tibetan is what a new translation starts from, so it takes focus rather than the title.
  text.autofocus = way === 'text';
  title.autofocus = way === 'golden';
  modal.append(choices, lead, metadata, textPart, goldenPart, importPart, footer);
  choose(way, false);
}
