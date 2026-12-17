import {
  ApiError,
  actionBar,
  api,
  button,
  clientId,
  dialog,
  dialogActions,
  el,
  field,
  input,
  notify,
  operation,
  report,
  select
} from './client';
import {hostedAccount} from './account';
import {autosave, formSave, type Autosave} from './autosave';
import {mountConcordanceSources} from './concordance_sources';
import {mountDictionaryAccess} from './dictionary_access';
import {processingControls} from './processing_controls';
import {pipelineControls, type PipelineSetting, wordMatchingControl} from './project_pipeline';
import type {SourceDraftState} from './source_editor';
import type {Edition, Project, ProjectDetail, SourceEdition} from './types';
/** An edition's purpose, as the translator says it. */
const purposes: Record<string, string> = {
  readable: 'readable translation',
  close: 'word-for-word translation',
  custom: 'own purpose'
};
interface ManagedEdition extends Edition {
  archived: boolean;
  entity_version: number;
}
interface Summary {
  edition: ManagedEdition;
  content_hash: string;
  accepted: number;
  drafts: number;
}
type PolicyContext = {effective: {collections: {name: string; revision: number}[]}};
type LineagePage = {
  entries: {parent_segment_ids: number[]; child_segment_ids: number[]; relation: string}[];
  total: number;
  next_after: number | null;
};

/** A project's settings, in order. Settings shows them one section at a time: General (with Archive), Access, Processing, Sources, Editions. */
export const projectSections = [
  ['project', 'General'],
  ['access', 'Access'],
  ['processing', 'Processing'],
  ['sources', 'Sources'],
  ['editions', 'Editions'],
  ['archive', 'Archive']
] as const;
export type ProjectSection = (typeof projectSections)[number][0];

interface Host {
  /** The project was archived or restored, or an edition was added, archived or duplicated: show what should be open now. */
  changed(projectId: string, archived?: boolean): Promise<void>;
  /** A title, author, description or edition or source name changed: show the new names. */
  renamed(projectId: string): Promise<void>;
  /** A pipeline stage was switched: the bar and the palette show the new state. */
  pipeline(projectId: string, saved: Pick<ProjectDetail, 'project' | 'pipeline'>): void;
  /** Open a source draft over the text; `fresh` when it was just started rather than resumed. */
  editSource(projectId: string, draft: SourceDraftState, fresh: boolean): Promise<void>;
  /** The project now reads from this source edition: show its text at this source version. */
  showSource(projectId: string, sourceId: string, textVersionId: string): Promise<void>;
  /** Open the Glossary or Guidelines place for one edition. */
  policies(projectId: string, editionId: string, place: 'glossary' | 'guidelines'): Promise<void>;
  /** The edition open in the workbench, when it belongs to this project. */
  current(projectId: string): Edition | null;
}

/** The one roster read in flight, whichever Access section asked: a section replaced while its read is pending cancels
 * it, so a late failure of a read nobody shows never says the library is offline. */
let rosterRead: AbortController | null = null;
/** A name as the library keeps it: Python's str.strip(), which also removes U+001C-U+001F and U+0085 but, unlike
 * JavaScript's trim(), keeps U+FEFF (#285). */
const libraryName = (name: string) =>
  name.replace(
    // biome-ignore lint/suspicious/noControlCharactersInRegex: str.strip() removes U+001C-U+001F as well.
    /^[\t\n\v\f\r\x1c-\x1f \x85\xa0\u1680\u2000-\u200a\u2028\u2029\u202f\u205f\u3000]+|[\t\n\v\f\r\x1c-\x1f \x85\xa0\u1680\u2000-\u200a\u2028\u2029\u202f\u205f\u3000]+$/g,
    ''
  );

/** One project's settings, the one place for how a project is configured: its names, its processing, its sources and
 * editions, and archiving. The workbench's other surfaces show this state and link here. */
export class ProjectSettings {
  private saves: Autosave[] = [];
  private sections = new Map<ProjectSection, HTMLElement>();
  /** Pipeline switches write one after another, so each response carries the newest project version (#146). */
  private stages: Promise<unknown> = Promise.resolve();
  /** The pipeline write in flight, until its answer is applied: the project's other settings wait for it, so they send
   * the version and the Auto-fix switch it returns (#152). */
  private stageWrite: Promise<unknown> | null = null;
  constructor(
    private root: HTMLElement,
    private detail: ProjectDetail,
    private host: Host
  ) {}
  async mount() {
    const detail = this.detail,
      project = detail.project,
      root = this.root;
    root.classList.add('project-settings');
    root.replaceChildren();
    root.dataset.project = project.project_id;
    if (project.archived) {
      const notice = el('section', 'settings-notice');
      notice.append(el('p', '', 'Archived. Hidden from the Library until restored.'));
      if (!detail.shared_by) notice.append(button('Restore project', () => this.archive(false), 'primary'));
      root.append(notice);
    }
    const title = input(project.title),
      author = input(project.author),
      description = input(project.description);
    const processing = processingControls(project.processing);
    const state = {...detail.pipeline};
    let saving: Autosave | null = null;
    const pipeline = pipelineControls(
      state,
      (stage, enabled) => this.setStage(stage, enabled, () => saving?.flush()),
      {rounds: project.auto_fix?.rounds, disabled: project.archived}
    );
    const words = wordMatchingControl(
      detail.pipeline.word_matching !== false,
      enabled => this.setStage('word_matching', enabled, () => saving?.flush()),
      project.archived
    );
    const titled = () => !!title.value.trim();
    const general = formSave(`kanava-settings:project:${project.project_id}`, {
      values: () => ({
        title: title.value,
        author: author.value,
        description: description.value,
        processing: processing.value(),
        rounds: Number(pipeline.rounds.value)
      }),
      version: () => project.entity_version,
      // Auto-fix on or off is the saved pipeline's, which a switch's write has applied by now; the switch follows it.
      request: values => ({
        expected_version: project.entity_version,
        title: values.title,
        author: values.author,
        description: values.description,
        archived: project.archived,
        processing: values.processing,
        auto_fix: {enabled: detail.pipeline.auto_fix, rounds: values.rounds}
      }),
      send: (request, operation_id) =>
        api<Project>(`/projects/${project.project_id}/management`, 'PATCH', {operation_id, ...request}),
      // An answer sent again can be older than the project shown, which archiving would then send with the newer version.
      saved: saved => {
        if (saved.entity_version >= project.entity_version)
          Object.assign(project, {
            title: saved.title,
            author: saved.author,
            description: saved.description,
            processing: saved.processing,
            auto_fix: saved.auto_fix,
            entity_version: saved.entity_version
          });
      },
      labels: {
        title: 'Title',
        author: 'Author',
        description: 'Description',
        processing: 'Processing mode',
        rounds: 'Auto-fix rounds'
      },
      valid: titled
    });
    const recovered = await general.restore();
    if (recovered) {
      title.value = recovered.title;
      author.value = recovered.author;
      description.value = recovered.description;
      processing.set(recovered.processing);
      pipeline.rounds.value = String(recovered.rounds);
    }
    saving = this.save(
      autosave(
        [title, author, description, ...processing.fields, pipeline.rounds],
        async () => {
          await this.stageWrite?.catch(() => {});
          await general.save();
          await this.host.renamed(project.project_id);
        },
        {valid: titled, invalid: 'a project needs a title.', within: root, edited: general.keep}
      )
    );
    if (recovered) saving.changed(true);

    const about = this.section('project', 'Changes save as you type.');
    about.append(field('Title', title), field('Author', author), field('Description', description));
    if (hostedAccount) this.mountAccess();

    const run = this.section(
      'processing',
      project.archived
        ? 'Restore the project to switch its pipeline stages.'
        : 'Processing settings apply to new runs. Pipeline switches take effect at once.'
    );
    run.append(processing.container, pipeline.section, words.section);
    if (detail.processing_priority && !project.archived && !detail.shared_by) {
      const priority = detail.processing_priority,
        control = el('input');
      control.type = 'checkbox';
      control.checked = priority.enabled;
      control.onchange = async () => {
        control.disabled = true;
        const path = `/projects/${project.project_id}`;
        try {
          Object.assign(
            priority,
            await api<typeof priority>(path + '/processing-priority', 'PUT', {
              enabled: control.checked,
              expected_version: priority.version
            })
          );
        } catch (error) {
          report(error);
          if (error instanceof ApiError && error.code === 'REVISION_CONFLICT') {
            const latest = await api<ProjectDetail>(path).catch(() => undefined);
            Object.assign(priority, latest?.processing_priority);
          }
        } finally {
          control.checked = priority.enabled;
          control.disabled = false;
        }
      };
      run.append(
        field(
          'Prioritize this project',
          control,
          'Give this project the next available processing turn. One project per library can have priority.'
        )
      );
    }
    await mountDictionaryAccess(run, project.project_id);

    await this.sources(
      this.section(
        'sources',
        project.archived
          ? 'Restore the project to edit its sources.'
          : 'The Tibetan each edition translates. Source edits save as a draft.'
      )
    );
    await this.editions(
      this.section(
        'editions',
        'Each edition is one translation of a source, with its own glossary and guidelines.'
      )
    );
    if (!project.archived && !detail.shared_by)
      this.section(
        'archive',
        'Archived projects are hidden from the Library. Its Archived filter lists them, to restore.'
      ).append(button('Archive project…', () => this.archive(true), 'quiet'));
  }
  private mountAccess() {
    const sharedBy = this.detail.shared_by;
    const section = this.section(
      'access',
      sharedBy
        ? `${sharedBy} owns this project. You are a collaborator.`
        : 'Add an existing Kanava account by username as a collaborator.'
    );
    if (sharedBy) return;
    const path = `/projects/${this.detail.project.project_id}/access`;
    const people = el('div'),
      status = el('p', 'muted'),
      form = el('form', 'settings-actions');
    status.setAttribute('role', 'status');
    const username = input();
    username.required = true;
    username.autocomplete = 'off';
    // The server allows 100 characters; maxLength would count UTF-16 units and stop shorter valid names.
    username.addEventListener('input', () =>
      username.setCustomValidity(
        [...username.value.trim()].length > 100 ? 'Use a username of up to 100 characters.' : ''
      )
    );
    const add = el('button', 'primary', 'Add collaborator');
    add.type = 'submit';
    let loading = 0;
    rosterRead?.abort();
    rosterRead = null;
    /** Shows the current roster. False when a newer refresh replaced this one, so its change or failure is not reported.
     * A newer refresh cancels the older request, so a late failure of the older one never says the library is offline. */
    const load = async () => {
      const request = ++loading,
        current = () => request === loading && section.isConnected;
      rosterRead?.abort();
      const controller = (rosterRead = new AbortController());
      let roster: {owner: string; editors: {id: string; username: string; enabled: number}[]};
      try {
        roster = await api<typeof roster>(path, 'GET', undefined, undefined, controller.signal);
      } catch (error) {
        if (!current()) return false;
        throw error;
      }
      if (!current()) return false;
      const {owner, editors} = roster;
      people.replaceChildren(el('p', '', `${owner} · Owner`));
      for (const editor of editors) {
        const row = el('div', 'settings-item settings-actions');
        const remove = button(
          'Remove',
          async () => {
            remove.disabled = true;
            try {
              await api(`${path}/${encodeURIComponent(editor.id)}`, 'DELETE');
              if (await load()) status.textContent = `Removed access for ${editor.username}.`;
            } finally {
              remove.disabled = false;
            }
          },
          'quiet'
        );
        remove.setAttribute('aria-label', `Remove access for ${editor.username}`);
        row.append(
          el('span', '', `${editor.username} · Collaborator${editor.enabled ? '' : ' · Disabled'}`),
          remove
        );
        people.append(row);
      }
      return true;
    };
    form.append(field('Username', username), add);
    form.addEventListener('submit', event => {
      event.preventDefault();
      if (add.disabled || !username.value.trim()) return;
      add.disabled = true;
      void (async () => {
        try {
          const name = username.value.trim();
          await api(path, 'PUT', {username: name});
          // A name typed while this grant was pending is kept for the next one.
          if (username.value.trim() === name) username.value = '';
          if (await load()) status.textContent = `Granted access to ${name}.`;
        } finally {
          add.disabled = false;
        }
      })().catch(report);
    });
    section.append(people, form, status);
    void load().catch(report);
  }
  /** Shows only these parts, as Settings shows one of its sections; the archived notice belongs to General. */
  only(parts: readonly ProjectSection[]) {
    for (const [key, node] of this.sections) node.hidden = !parts.includes(key);
    const notice = this.root.querySelector<HTMLElement>('.settings-notice');
    if (notice) notice.hidden = !parts.includes('project');
  }
  /** Saves what is waiting, then stops listening. */
  dispose() {
    const saves = this.saves;
    this.saves = [];
    void Promise.all(saves.map(save => save.close())).catch(report);
  }
  private save(handle: Autosave) {
    this.saves.push(handle);
    return handle;
  }
  /** A pipeline switch in flight and the edits waiting to save land first, so an action sends the names and version they leave. */
  private async settle() {
    await this.stages.catch(() => {});
    await Promise.all(this.saves.map(save => save.flush()));
  }
  private section(key: ProjectSection, lead: string) {
    const node = el('section', 'settings-section'),
      title = projectSections.find(([name]) => name === key)![1],
      heading = el('h3', 'settings-heading', title);
    heading.id = `project-section-${key}`;
    heading.tabIndex = -1;
    node.dataset.section = key;
    node.setAttribute('aria-labelledby', heading.id);
    node.append(heading, el('p', 'muted settings-lead', lead));
    this.root.append(node);
    this.sections.set(key, node);
    return node;
  }
  private setStage(stage: PipelineSetting, enabled: boolean, settle: () => Promise<void> | undefined) {
    const write = this.stages.catch(() => {}).then(() => this.writeStage(stage, enabled, settle));
    this.stages = write;
    return write;
  }
  private async writeStage(
    stage: PipelineSetting,
    enabled: boolean,
    settle: () => Promise<void> | undefined
  ) {
    const detail = this.detail,
      project = detail.project;
    // The project's other settings save first, so both writes see the same version.
    await settle();
    const write = (async () => {
      const saved = await api<Pick<ProjectDetail, 'project' | 'pipeline'>>(
        `/projects/${project.project_id}/pipeline`,
        'PATCH',
        {operation_id: operation(), stage, enabled}
      );
      detail.pipeline = saved.pipeline;
      Object.assign(project, {
        auto_fix: saved.project.auto_fix,
        entity_version: saved.project.entity_version
      });
      this.host.pipeline(project.project_id, saved);
      return saved;
    })();
    this.stageWrite = write;
    try {
      return (await write).pipeline[stage] !== false;
    } finally {
      if (this.stageWrite === write) this.stageWrite = null;
    }
  }

  private selectSource(sourceId: string, version: string) {
    const change = this.stages
      .catch(() => {})
      .then(async () => {
        const project = this.detail.project;
        await Promise.all(this.saves.map(save => save.flush()));
        const write = (async () => {
          const saved = await api<Project>(`/projects/${project.project_id}`, 'PATCH', {
            expected_version: project.entity_version,
            title: project.title,
            author: project.author,
            description: project.description,
            archived: project.archived,
            selected_source_edition_id: sourceId
          });
          Object.assign(project, saved);
        })();
        this.stageWrite = write;
        try {
          await write;
        } finally {
          if (this.stageWrite === write) this.stageWrite = null;
        }
        await Promise.all(this.saves.map(save => save.flush()));
        await this.host.showSource(project.project_id, sourceId, version);
      });
    this.stages = change;
    return change;
  }

  private async sources(container: HTMLElement) {
    const detail = this.detail,
      project = detail.project;
    const drafts = project.archived
      ? []
      : await api<SourceDraftState[]>(`/projects/${project.project_id}/source-drafts`);
    for (const source of detail.source_editions.filter(s => !s.archived)) {
      const item = el('article', 'settings-item source-edition-entry'),
        name = input(source.name);
      const heading = el(
        'h4',
        '',
        source.name + (source.source_edition_id === project.selected_source_edition_id ? ' · in use' : '')
      );
      name.disabled = project.archived;
      const renaming = formSave(`kanava-settings:source:${source.source_edition_id}`, {
        values: () => ({name: name.value}),
        version: () => source.entity_version,
        request: values => ({expected_revision: source.entity_version, name: values.name}),
        send: (request, operation_id) =>
          api<SourceEdition>(`/source-editions/${source.source_edition_id}`, 'PATCH', {
            operation_id,
            ...request
          }),
        saved: saved => {
          if (saved.entity_version < source.entity_version) return;
          source.name = saved.name;
          source.entity_version = saved.entity_version;
          heading.textContent =
            saved.name + (source.source_edition_id === project.selected_source_edition_id ? ' · in use' : '');
        },
        stored: values => ({name: libraryName(values.name)}),
        labels: {name: 'Source name'},
        valid: () => !!name.value.trim()
      });
      const recovered = project.archived ? null : await renaming.restore();
      if (recovered) name.value = recovered.name;
      const saver = this.save(
        autosave(
          [name],
          async () => {
            await renaming.save();
            await this.host.renamed(project.project_id);
          },
          {
            valid: () => !!name.value.trim(),
            invalid: 'a source edition needs a name.',
            within: this.root,
            edited: renaming.keep
          }
        )
      );
      if (recovered) saver.changed(true);
      // Named as Editions name theirs (cohesion C14): the heading says which source is in use.
      item.append(heading, field('Source name', name));
      // The source's actions in one bar: comparing and choosing first, quiet, then editing it, the main action, last. The
      // original source has no ancestor to compare with or correspond to (cohesion C15).
      const actions = actionBar();
      actions.classList.add('settings-actions');
      if (!source.is_original)
        actions.append(
          button(
            'Compare with ancestor',
            () => compareSource(project.project_id, source.active_text_version_id),
            'quiet'
          )
        );
      if (!project.archived) {
        const pending = drafts.find(
          d =>
            d.state === 'editing' &&
            [d.parent_source_edition_id, d.working_source_edition_id].includes(source.source_edition_id)
        );
        // Only versions an unarchived edition translates can be shown; an archived edition is restored under Editions first (#146).
        const editions = detail.editions.filter(
            e => e.source_edition_id === source.source_edition_id && !e.archived
          ),
          versions = [...new Set(editions.map(e => e.text_version_id))];
        // The edition already in use is shown again, not chosen again (coherence review B6).
        const inUse = source.source_edition_id === project.selected_source_edition_id;
        for (const [index, version] of versions.entries())
          actions.append(
            button(
              version === source.active_text_version_id
                ? inUse
                  ? 'Show this source'
                  : 'Use this source edition'
                : `Open earlier source · ${index + 1}`,
              () => this.selectSource(source.source_edition_id, version),
              'quiet'
            )
          );
        actions.append(
          button(
            pending ? 'Resume source draft' : 'Edit source',
            async () => {
              const draft =
                pending ??
                (await api<SourceDraftState>(
                  `/source-editions/${source.source_edition_id}/drafts/open`,
                  'POST',
                  {operation_id: operation(), base_text_version_id: source.active_text_version_id}
                ));
              await this.host.editSource(project.project_id, draft, !pending);
            },
            'primary'
          )
        );
      }
      if (actions.childElementCount) item.append(actions);
      if (!source.is_original) item.append(this.lineage(source.active_text_version_id));
      container.append(item);
    }
    mountConcordanceSources(container, project.project_id, project.archived);
  }
  /** How this source version's passages descend from its parent's, read when opened. */
  private lineage(version: string) {
    const details = el('details', 'source-lineage'),
      body = el('div'),
      nav = el('div', 'panel-actions'),
      path = `/sources/${version}/lineage`;
    details.append(el('summary', '', 'Source correspondence'), body, nav);
    const render = (page: LineagePage, first: LineagePage) => {
      body.replaceChildren(
        ...page.entries.map(entry =>
          el(
            'p',
            'muted',
            `${entry.parent_segment_ids.join(', ')} → ${entry.child_segment_ids.join(', ') || 'removed'} · ${entry.relation.replaceAll('_', ' ')}`
          )
        )
      );
      nav.replaceChildren(button('First correspondences', () => render(first, first), 'quiet'));
      if (page.next_after !== null)
        nav.append(
          button(
            'More correspondences',
            async () => render(await api<LineagePage>(`${path}?after=${page.next_after}`), first),
            'quiet'
          )
        );
    };
    let loaded = false;
    details.addEventListener('toggle', () => {
      if (!details.open || loaded) return;
      loaded = true;
      body.replaceChildren(el('p', 'muted', 'Loading…'));
      void api<LineagePage | null>(`${path}?after=0`)
        .then(first => {
          if (first) render(first, first);
          else {
            body.replaceChildren(el('p', 'muted', 'Original Tibetan text: no earlier source.'));
            nav.replaceChildren();
          }
        })
        .catch(error => {
          loaded = false;
          body.replaceChildren();
          report(error);
        });
    });
    return details;
  }

  private async editions(container: HTMLElement) {
    const detail = this.detail,
      project = detail.project,
      editions = detail.editions as ManagedEdition[];
    const contexts = await Promise.all(
      editions.map(e =>
        api<PolicyContext>(`/editions/${e.translation_edition_id}/policy-context?summary=true`).catch(
          () => null
        )
      )
    );
    const sourceName = (id: string) =>
      detail.source_editions.length > 1
        ? detail.source_editions.find(s => s.source_edition_id === id)?.name
        : undefined;
    for (const [index, edition] of editions.entries()) {
      const item = el('article', 'settings-item'),
        name = input(edition.name),
        heading = el('h4', '', edition.name);
      item.dataset.edition = edition.translation_edition_id;
      const renaming = formSave(`kanava-settings:edition:${edition.translation_edition_id}`, {
        values: () => ({name: name.value}),
        version: () => edition.entity_version,
        request: values => ({
          expected_version: edition.entity_version,
          name: values.name,
          archived: edition.archived
        }),
        send: (request, operation_id) =>
          api<ManagedEdition>(`/editions/${edition.translation_edition_id}`, 'PATCH', {
            operation_id,
            ...request
          }),
        // An answer sent again can be older than the edition shown, whose name Archive edition sends with its version.
        saved: saved => {
          if (saved.entity_version < edition.entity_version) return;
          edition.name = saved.name;
          edition.entity_version = saved.entity_version;
          heading.textContent = saved.name;
        },
        stored: values => ({name: libraryName(values.name)}),
        labels: {name: 'Edition name'},
        valid: () => !!name.value.trim()
      });
      const recovered = await renaming.restore();
      if (recovered) name.value = recovered.name;
      const saver = this.save(
        autosave(
          [name],
          async () => {
            await renaming.save();
            await this.host.renamed(project.project_id);
          },
          {
            valid: () => !!name.value.trim(),
            invalid: 'an edition needs a name.',
            within: this.root,
            edited: renaming.keep
          }
        )
      );
      if (recovered) saver.changed(true);
      const meta = [
        edition.target_language,
        purposes[edition.purpose] ?? edition.purpose,
        sourceName(edition.source_edition_id),
        edition.archived ? 'archived' : ''
      ]
        .filter(Boolean)
        .join(' · ');
      const context = contexts[index],
        collections = context
          ? context.effective.collections.map(p => `${p.name} · revision ${p.revision}`).join(' · ') ||
            'None in use'
          : 'Unavailable';
      const policies = el('p', 'settings-policies');
      policies.append(el('span', 'field-label', 'Glossary & guidelines'), el('span', 'muted', collections));
      const actions = el('div', 'settings-actions');
      if (!project.archived && !edition.archived)
        actions.append(
          button(
            'Edit glossary',
            () => this.host.policies(project.project_id, edition.translation_edition_id, 'glossary'),
            'quiet'
          ),
          button(
            this.detail.shared_by ? 'View guidelines' : 'Edit guidelines',
            () => this.host.policies(project.project_id, edition.translation_edition_id, 'guidelines'),
            'quiet'
          )
        );
      actions.append(
        button(
          edition.archived ? 'Restore edition' : 'Archive edition',
          async () => {
            const confirm = dialog(edition.archived ? 'Restore this edition?' : 'Archive this edition?');
            confirm.append(
              el('p', '', edition.name),
              dialogActions(
                button(
                  edition.archived ? 'Restore edition' : 'Archive edition',
                  async () => {
                    await this.settle();
                    await api(`/editions/${edition.translation_edition_id}`, 'PATCH', {
                      operation_id: operation(),
                      expected_version: edition.entity_version,
                      name: edition.name,
                      archived: !edition.archived
                    });
                    confirm.close();
                    await this.host.changed(project.project_id);
                  },
                  'primary'
                )
              )
            );
          },
          'quiet'
        ),
        button('Duplicate edition…', () => this.duplicate(edition), 'quiet')
      );
      item.append(heading, field('Edition name', name), el('p', 'muted', meta), policies, actions);
      container.append(item);
    }
    if (project.archived) return;
    const add = el('div', 'settings-actions settings-add');
    add.append(
      button('Add edition…', () => this.addEdition(), 'quiet'),
      button('Add language…', () => this.addLanguage(), 'quiet')
    );
    container.append(
      add,
      el(
        'p',
        'muted',
        'Add edition adds one more translation in a language the project has, with its own name and purpose. Add language starts a new target language with its standard editions. Both queue translation.'
      )
    );
  }
  private archive(archived: boolean) {
    const project = this.detail.project,
      confirmation = dialog(archived ? 'Archive this project?' : 'Restore this project?');
    confirmation.append(
      el('p', '', project.title),
      dialogActions(
        button(
          archived ? 'Archive project' : 'Restore project',
          async () => {
            await this.settle();
            await api(`/projects/${project.project_id}/management`, 'PATCH', {
              operation_id: operation(),
              expected_version: project.entity_version,
              title: project.title,
              author: project.author,
              description: project.description,
              archived
            });
            confirmation.close();
            await this.host.changed(project.project_id, archived);
          },
          'primary'
        )
      )
    );
  }
  private async duplicate(edition: ManagedEdition) {
    const summary = await api<Summary>(`/editions/${edition.translation_edition_id}/summary`),
      modal = dialog('Duplicate translation edition');
    const name = input(edition.name + ' copy'),
      mode = select(
        [
          {value: 'drafts', label: 'Copy current text into independent drafts'},
          {value: 'blank', label: 'Create a blank edition'}
        ],
        'drafts'
      );
    modal.append(
      field('New edition name', name),
      field('Initial content', mode),
      el(
        'p',
        'muted',
        `${summary.accepted} accepted passages; ${summary.drafts} current drafts. Copied text starts as drafts and requires alignment and review.`
      ),
      dialogActions(
        button(
          'Create independent edition',
          async () => {
            const result = await api<{copied_drafts: number}>(
              `/editions/${edition.translation_edition_id}/duplicate`,
              'POST',
              {
                operation_id: operation(),
                client_id: clientId,
                expected_version: summary.edition.entity_version,
                expected_content_hash: summary.content_hash,
                name: name.value,
                mode: mode.value
              }
            );
            notify(`${result.copied_drafts} drafts created.`);
            modal.close();
            await this.host.changed(edition.project_id);
          },
          'primary'
        )
      )
    );
  }
  /** The project's current source editions, the open edition's first. */
  private sourceChoice() {
    const detail = this.detail,
      current = this.host.current(detail.project.project_id),
      sources = detail.source_editions.filter(s => !s.archived);
    const chosen = current?.source_edition_id ?? detail.project.selected_source_edition_id;
    return {
      sources,
      current,
      control: select(
        sources.map(s => ({value: s.source_edition_id, label: s.name})),
        sources.some(s => s.source_edition_id === chosen) ? chosen : (sources[0]?.source_edition_id ?? '')
      )
    };
  }
  /** One more edition of a source, in a language of the translator's choosing, with its own name and purpose. */
  addEdition() {
    const project = this.detail.project;
    if (project.archived) return;
    const {sources, current, control} = this.sourceChoice(),
      modal = dialog('Add edition');
    const name = input('', 'Edition name'),
      language = input(current?.target_language ?? 'en');
    const choices =
      project.include_word_translation === false ? ['readable', 'custom'] : ['close', 'readable', 'custom'];
    const purpose = select(
      choices.map(value => ({value, label: purposes[value][0].toUpperCase() + purposes[value].slice(1)})),
      'custom'
    );
    name.autofocus = true;
    modal.append(
      field('Name', name),
      field('Language tag', language, 'For example en, fr, de or zh.'),
      field('Editorial purpose', purpose),
      field('Source edition', control),
      el('p', 'muted', 'Adds one edition and queues its translation.'),
      dialogActions(
        button(
          'Create edition',
          async () => {
            const source = sources.find(s => s.source_edition_id === control.value)!;
            // The open edition's source keeps the version it reads; any other source gives its current text.
            const version =
              current?.source_edition_id === source.source_edition_id
                ? current.text_version_id
                : source.active_text_version_id;
            await api(`/projects/${project.project_id}/editions`, 'POST', {
              name: name.value,
              language: language.value,
              purpose: purpose.value,
              source_edition_id: source.source_edition_id,
              text_version_id: version,
              parent_edition_id: null
            });
            modal.close();
            await this.host.changed(project.project_id);
          },
          'primary'
        )
      )
    );
  }
  /** A new target language: its standard editions, translated from the chosen source. */
  addLanguage() {
    const project = this.detail.project;
    if (project.archived) return;
    const {sources, control} = this.sourceChoice(),
      modal = dialog('Add language'),
      language = input('', 'fr, de, zh…');
    const editions =
      project.include_word_translation === false ? 'a Readable edition' : 'Word and Readable editions';
    modal.append(
      field('Language tag', language),
      field('Source edition', control),
      el(
        'p',
        'muted',
        `Creates ${editions} in this language and queues their translation from the selected source.`
      ),
      dialogActions(
        button(
          'Add language',
          async () => {
            const selected = sources.find(s => s.source_edition_id === control.value)!;
            await api(`/projects/${project.project_id}/languages`, 'POST', {
              operation_id: operation(),
              language: language.value,
              source_edition_id: selected.source_edition_id,
              expected_text_version_id: selected.active_text_version_id
            });
            modal.close();
            await this.host.changed(project.project_id);
          },
          'primary'
        )
      )
    );
  }
}

export async function compareSource(projectId: string, versionId: string) {
  const modal = dialog('Compare Tibetan versions', true),
    content = el('div'),
    nav = el('div', 'panel-actions');
  modal.append(content, nav);
  interface Entry {
    relation: string;
    parent?: {segment_id: number; source_text: string}[];
    child?: {segment_id: number; source_text: string}[];
    parent_text?: string;
    child_text?: string;
  }
  const load = async (after = 0) => {
    const result = await api<{
      parent_text_version_id: string | null;
      entries: Entry[];
      next_after: number | null;
    }>(`/projects/${projectId}/sources/${versionId}/comparison?after=${after}`);
    content.replaceChildren();
    nav.replaceChildren();
    if (!result.parent_text_version_id) {
      content.append(el('p', 'muted', 'Original Tibetan text.'));
      return;
    }
    content.append(
      el(
        'p',
        'muted',
        'Earlier version on the left. Selected version on the right. Passages are paired by source lineage.'
      )
    );
    for (const entry of result.entries) {
      const card = el('article', 'completion-card'),
        pair = el('div', 'completion-comparison');
      pair.append(
        el(
          'div',
          'tibetan completion-prose',
          entry.parent_text ??
            entry.parent?.map(s => `${s.segment_id}. ${s.source_text}`).join(String.fromCharCode(10)) ??
            ''
        ),
        el(
          'div',
          'tibetan completion-prose',
          entry.child_text ??
            entry.child?.map(s => `${s.segment_id}. ${s.source_text}`).join(String.fromCharCode(10)) ??
            ''
        )
      );
      card.append(el('p', 'eyebrow', entry.relation.replaceAll('_', ' ')), pair);
      content.append(card);
    }
    if (after) nav.append(button('First correspondences', () => load(), 'quiet'));
    if (result.next_after !== null)
      nav.append(button('More correspondences', () => load(result.next_after!), 'quiet'));
  };
  await load();
}
