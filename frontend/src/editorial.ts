import {recoveryStorage} from './account';
import {autosave, type Autosave} from './autosave';
import {
  api,
  ApiError,
  button,
  clientId,
  dialog,
  el,
  emptyState,
  field,
  input,
  notify,
  operation,
  report,
  select
} from './client';
import {stamped} from './dates';
import {readText} from './text';
import type {SourceDraftState} from './source_editor';
import type {Mark} from './types';
import type {VoiceClip} from './voice_notes';

export interface Citation {
  title: string;
  author: string;
  url: string;
  locator: string;
  passage: string;
  passage_marks?: Mark[];
}
export interface Reading {
  witness: string;
  witness_id?: string | null;
  reading: string;
  locator: string;
}
export interface NoteInput {
  type: 'research' | 'editorial' | 'pedurma';
  body: string;
  anchor_side: 'source' | 'target';
  body_marks?: Mark[];
  additional_segments?: number[];
  draft_sequence: number | null;
  text_version_id: string | null;
  segment_id: number | null;
  translation_edition_id: string | null;
  revision: number | null;
  start: number | null;
  end: number | null;
  anchor_text: string;
  reference: Citation | null;
  reference_ids: string[];
  tags: string[];
  lemma: string;
  original_marker: string;
  raw_apparatus: string;
  variants: Reading[];
  parent_annotation_id: string | null;
  state: 'open' | 'resolved' | 'completed' | 'closed';
  assigned_to?: 'reviewer' | 'translator' | 'unassigned';
  closure_reason?: string;
  reattachment_reason: string;
}
export interface Note extends NoteInput {
  anchor_text_sha256: string | null;
  annotation_id: string;
  entity_version: number;
  anchor_status: string;
  updated_at: string;
  actor?: string;
  /** Who wrote it, when that was another person of a shared project: their username, or null once they can no longer
   * open the project (#400). Absent for your own notes and in local Kanava. */ author_username?:
    | string
    | null;
  imported_note_id?: string;
  package_id?: string;
  assets?: {path: string; media_type: string}[];
  /** A voice note's recording (voice_notes.ts). */
  voice?: VoiceClip;
  project_id?: string;
}
interface Resource {
  reference_id?: string;
  witness_id?: string;
  reference?: Citation;
  siglum?: string;
  description?: string;
  active: boolean;
  entity_version: number;
}
interface Page<T> {
  entries: T[];
  next_before: number | null;
  total?: number;
}
export interface NoteHost {
  projectId: string;
  sourceId: string;
  libraryId: string;
  anchor(): Promise<Partial<NoteInput>>;
  openDraft(draft: SourceDraftState, passage?: number): Promise<void>;
  navigate(note: Note): Promise<void>;
  /** A note or a reference changed: the lists that show them read them again. */
  changed(): Promise<void>;
}
/** The three kinds of note, as every surface names them. Publish's Include notes uses the same names. */
export const noteTypes: Record<NoteInput['type'], string> = {
  editorial: 'Editorial comment',
  research: 'Research reference',
  pedurma: 'Pedurma apparatus'
};
const empty = (): NoteInput => ({
  type: 'research',
  body: '',
  body_marks: [],
  additional_segments: [],
  anchor_side: 'source',
  draft_sequence: null,
  text_version_id: null,
  segment_id: null,
  translation_edition_id: null,
  revision: null,
  start: null,
  end: null,
  anchor_text: '',
  reference: null,
  reference_ids: [],
  tags: [],
  lemma: '',
  original_marker: '',
  raw_apparatus: '',
  variants: [],
  parent_annotation_id: null,
  state: 'open',
  assigned_to: 'reviewer',
  closure_reason: '',
  reattachment_reason: ''
});
const noteInput = (note: Partial<NoteInput>): NoteInput => {
  const result = empty();
  for (const key of Object.keys(result) as (keyof NoteInput)[])
    if (key in note) Object.assign(result, {[key]: note[key]});
  return result;
};
function prose(text: string, label: string, className = '') {
  const node = el('div', 'note-editor editable completion-prose ' + className);
  node.contentEditable = 'plaintext-only';
  node.role = 'textbox';
  node.ariaMultiLine = 'true';
  node.setAttribute('aria-label', label);
  node.textContent = text;
  return node;
}

/** What every note can do, wherever it shows (a passage's Review tab or Notes): its full details, its history, a new
 * anchor, a variant reading applied to a source draft, and the project's References (bibliography and witnesses). Notes
 * of every kind live in one store and one list; these are the tools the list does not draw itself. */
export class NoteTools {
  constructor(private host: NoteHost) {}
  /** Moves a note to the text selected now, after a review of where it was and where it goes. */
  async reattach(note: Note) {
    const anchor = await this.host.anchor();
    if (anchor.start === null || anchor.start === undefined)
      throw new Error('Select the replacement text first.');
    const modal = dialog('Review note reattachment', true);
    const reason = input('', 'Reason for the new anchor');
    modal.append(
      el('h3', '', 'Where it is now'),
      el('blockquote', '', note.anchor_text),
      el('h3', '', 'New selection'),
      el('blockquote', '', anchor.anchor_text ?? ''),
      field('Reattachment reason', reason),
      button(
        'Confirm reattachment',
        async () => {
          await api(`/projects/${this.host.projectId}/annotations/${note.annotation_id}/reattach`, 'POST', {
            operation_id: operation(),
            expected_revision: note.entity_version,
            anchor: {...noteInput(note), ...anchor},
            reason: reason.value
          });
          modal.close();
          await this.host.changed();
        },
        'primary'
      )
    );
  }
  private save(id: string, version: number, value: NoteInput, op: string = operation()) {
    return api<Note>(`/projects/${this.host.projectId}/annotations/${id}`, 'PUT', {
      operation_id: op,
      expected_revision: version,
      annotation: value
    });
  }
  /** A note's full details, in a dialog: its kind, anchor, text, tags, apparatus and references. A new note starts from
   * the selection, or from what was typed in a composer. */
  async edit(note?: Note, parent?: Note, initial: Partial<NoteInput> = {}) {
    const anchor = note ? {} : parent ? noteInput(parent) : await this.host.anchor();
    let draft = noteInput(
      note ?? {
        ...empty(),
        ...anchor,
        ...initial,
        ...(parent
          ? {
              body: '',
              body_marks: [],
              parent_annotation_id: parent.annotation_id,
              assigned_to: 'reviewer',
              state: 'open',
              closure_reason: ''
            }
          : {})
      }
    );
    const modal = dialog(note ? 'Edit note' : parent ? 'Reply to note' : 'New note', true);
    let id = note?.annotation_id ?? operation(),
      version = note?.entity_version ?? 0;
    const legacyKey = `kanava-note:${this.host.libraryId}:${this.host.projectId}:${note?.annotation_id ?? 'new'}`;
    let journalKey = `${legacyKey}:${clientId}`,
      recoveredLegacy: string | null = null;
    let pending: {op: string; version: number; value: NoteInput} | null = null;
    const type = select(
      (['editorial', 'research', 'pedurma'] as const).map(value => ({value, label: noteTypes[value]})),
      draft.type
    );
    type.disabled = !!parent;
    const body = prose(draft.body, 'Note text'),
      tags = input(draft.tags.join(', '));
    const scope = select(
      [
        {value: 'captured', label: 'This passage or selection'},
        {value: 'project', label: 'The whole text'}
      ],
      draft.segment_id ? 'captured' : 'project'
    );
    scope.disabled = !!note || !!parent;
    const lemma = input(draft.lemma),
      marker = input(draft.original_marker),
      raw = prose(draft.raw_apparatus, 'Raw apparatus', 'tibetan');
    const variants = el('div'),
      apparatus = el('section');
    const collect = (): NoteInput => ({
      ...draft,
      type: type.value as NoteInput['type'],
      body: readText(body),
      body_marks: readText(body) === draft.body ? draft.body_marks : [],
      tags: tags.value
        .split(',')
        .map(v => v.trim())
        .filter(Boolean),
      ...(scope.value === 'project' && !note && !parent
        ? {
            anchor_side: 'source' as const,
            text_version_id: null,
            segment_id: null,
            translation_edition_id: null,
            revision: null,
            draft_sequence: null,
            start: null,
            end: null,
            anchor_text: ''
          }
        : {}),
      lemma: type.value === 'pedurma' ? lemma.value : '',
      original_marker: type.value === 'pedurma' ? marker.value : '',
      raw_apparatus: type.value === 'pedurma' ? readText(raw) : '',
      variants: type.value === 'pedurma' ? draft.variants : []
    });
    const journal = () => {
      try {
        recoveryStorage.setItem(journalKey, JSON.stringify({id, base: version, value: collect(), pending}));
      } catch {
        notify('The local note recovery copy could not be saved.', true);
      }
    };
    // An existing note saves as you type (H2); a change made by a button, not typing, says so here.
    let saver: Autosave | null = null;
    const edited = () => {
      journal();
      saver?.changed();
    };
    const renderVariants = () => {
      variants.replaceChildren();
      for (const [index, v] of draft.variants.entries()) {
        const box = el('div', 'completion-card'),
          witness = input(v.witness),
          reading = prose(v.reading, 'Variant reading', 'tibetan'),
          locator = input(v.locator);
        witness.disabled = !!v.witness_id;
        witness.oninput = () => {
          v.witness = witness.value;
          journal();
        };
        reading.oninput = () => {
          v.reading = readText(reading);
          journal();
        };
        locator.oninput = () => {
          v.locator = locator.value;
          journal();
        };
        box.append(
          field('Witness siglum', witness),
          field('Reading', reading),
          field('Locator', locator),
          button(
            'Remove variant',
            () => {
              draft.variants.splice(index, 1);
              renderVariants();
              edited();
            },
            'quiet'
          )
        );
        variants.append(box);
      }
    };
    const chooseWitness = async () => {
      await this.pickResource('witness', item => {
        draft.variants.push({witness_id: item.witness_id, witness: item.siglum!, reading: '', locator: ''});
        renderVariants();
        edited();
      });
    };
    apparatus.append(
      field('Lemma', lemma),
      field('Original marker', marker),
      field('Raw apparatus', raw),
      variants,
      button('Add witness reading', chooseWitness, 'quiet'),
      button(
        'Add unregistered witness reading',
        () => {
          draft.variants.push({witness: '', reading: '', locator: ''});
          renderVariants();
          edited();
        },
        'quiet'
      )
    );
    apparatus.hidden = type.value !== 'pedurma';
    type.onchange = () => {
      apparatus.hidden = type.value !== 'pedurma';
      journal();
    };
    renderVariants();
    const references = el('div');
    const renderReferences = () => {
      references.replaceChildren();
      for (const rid of draft.reference_ids)
        references.append(
          el('p', 'muted', rid),
          button(
            'Remove reference',
            () => {
              draft.reference_ids = draft.reference_ids.filter(x => x !== rid);
              renderReferences();
              edited();
            },
            'quiet'
          )
        );
    };
    renderReferences();
    // One save: the operation is retained until the library acknowledges it, so a retry never saves twice.
    const commit = async () => {
      pending ??= {op: operation(), version, value: structuredClone(collect())};
      const sent = pending;
      journal();
      scope.disabled = true;
      try {
        const saved = await this.save(id, sent.version, sent.value, sent.op);
        version = saved.entity_version;
        pending = null;
        if (recoveredLegacy !== null && recoveryStorage.getItem(legacyKey) === recoveredLegacy)
          recoveryStorage.removeItem(legacyKey);
        recoveredLegacy = null;
        const oldKey = journalKey;
        journalKey = `kanava-note:${this.host.libraryId}:${this.host.projectId}:${id}:${clientId}`;
        if (oldKey !== journalKey) recoveryStorage.removeItem(oldKey);
        if (JSON.stringify(collect()) !== JSON.stringify(sent.value)) journal();
        else recoveryStorage.removeItem(journalKey);
      } catch (error) {
        if (error instanceof ApiError && error.status >= 400 && error.status < 500) {
          pending = null;
          journal();
        }
        throw error;
      } finally {
        scope.disabled = version > 0 || !!parent;
      }
    };
    // A new note or reply is added on purpose; an existing note saves as you type and on closing.
    const add = note
      ? null
      : button(
          parent ? 'Add reply' : 'Add note',
          async () => {
            add!.disabled = true;
            try {
              await commit();
              // Text typed while the note was being added stays here, and adding again saves it to the same note.
              if (recoveryStorage.getItem(journalKey) !== null) {
                notify('Note added. Add it again to save newer edits.');
                return;
              }
              modal.close();
              await this.host.changed();
            } finally {
              add!.disabled = false;
            }
          },
          'primary'
        );
    if (note) {
      saver = autosave([modal], commit, {
        delay: 1500,
        valid: () => !!readText(body).trim() || draft.type === 'pedurma',
        invalid: 'a note needs text.',
        within: modal
      });
      modal.addEventListener(
        'close',
        () =>
          void saver
            ?.flush()
            .then(() => this.host.changed())
            .catch(report)
      );
    }
    modal.append(
      field('Note type', type),
      field('Attached to', scope),
      el(
        'blockquote',
        '',
        draft.anchor_text || 'No text selected; the note is attached to the passage, or to the whole text.'
      ),
      field('Note body', body),
      field('Tags, comma separated', tags),
      apparatus,
      references,
      button(
        'Attach bibliography reference',
        () =>
          this.pickResource('bibliography', item => {
            if (!draft.reference_ids.includes(item.reference_id!))
              draft.reference_ids.push(item.reference_id!);
            renderReferences();
            edited();
          }),
        'quiet'
      ),
      el(
        'p',
        'muted',
        note ? 'Changes autosave to note history.' : 'Draft stored in this browser until the note is added.'
      ),
      ...(add ? [add] : [])
    );
    modal.addEventListener('input', journal);
    try {
      const localRaw = recoveryStorage.getItem(journalKey),
        legacyRaw = localRaw === null ? recoveryStorage.getItem(legacyKey) : null;
      const recovered = JSON.parse(localRaw ?? legacyRaw ?? 'null') as {
        id?: string;
        base: number;
        value: NoteInput;
        pending?: {op: string; version: number; value: NoteInput} | null;
      } | null;
      if (recovered)
        modal.append(
          button(
            'Review recovered note draft',
            () => {
              const compare = dialog('Recovered note draft', true);
              compare.append(
                el(
                  'p',
                  'muted',
                  `Recovery base ${recovered.base}; current note ${version}. Review differences before saving.`
                ),
                el('div', 'completion-prose', recovered.value.body),
                button(
                  'Use recovered note content',
                  () => {
                    recoveredLegacy = legacyRaw;
                    if (recovered.pending && recovered.id && (!note || recovered.id === note.annotation_id)) {
                      id = recovered.id;
                      pending = recovered.pending;
                    }
                    draft = {
                      ...noteInput(recovered.value),
                      ...Object.fromEntries(
                        [
                          'anchor_side',
                          'draft_sequence',
                          'text_version_id',
                          'segment_id',
                          'translation_edition_id',
                          'revision',
                          'start',
                          'end',
                          'anchor_text'
                        ]
                          .map(key => [key, (note ?? anchor)[key as keyof typeof anchor]])
                          .filter(([, v]) => v !== undefined)
                      )
                    };
                    body.textContent = draft.body;
                    tags.value = draft.tags.join(', ');
                    lemma.value = draft.lemma;
                    marker.value = draft.original_marker;
                    raw.textContent = draft.raw_apparatus;
                    type.value = draft.type;
                    apparatus.hidden = draft.type !== 'pedurma';
                    renderVariants();
                    renderReferences();
                    journal();
                    compare.close();
                  },
                  'primary'
                )
              );
            },
            'recovery'
          )
        );
    } catch {
      notify('Local note draft could not be read.', true);
    }
    body.focus();
  }
  /** A note's saved revisions, newest first; any can be restored as a new revision. */
  async history(note: Note) {
    const modal = dialog('Note history', true),
      rows = el('div'),
      nav = el('div', 'panel-actions');
    modal.append(rows, nav);
    const load = async (before = 0) => {
      const page = await api<Page<{entity_version: number; created_at: string; value: Note}>>(
        `/projects/${this.host.projectId}/editorial/${note.annotation_id}/history?before=${before}`
      );
      rows.replaceChildren();
      nav.replaceChildren();
      for (const entry of page.entries) {
        const card = el('article', 'completion-card');
        card.append(
          el('h3', '', `Note revision ${entry.entity_version}`),
          el('blockquote', '', entry.value.anchor_text),
          el('div', 'completion-prose', entry.value.body),
          stamped(el('small', 'muted', `${entry.value.state} · `), entry.created_at)
        );
        card.append(
          button(
            'Restore content as new note revision',
            async () => {
              const value = {
                ...noteInput(entry.value),
                reattachment_reason: 'Explicit restoration of note revision ' + entry.entity_version
              };
              await this.save(note.annotation_id, note.entity_version, value);
              modal.close();
              await this.host.changed();
            },
            'quiet'
          )
        );
        rows.append(card);
      }
      if (before) nav.append(button('Newest revisions', () => load(), 'quiet'));
      if (page.next_before !== null)
        nav.append(button('Earlier revisions', () => load(page.next_before!), 'quiet'));
    };
    await load();
  }
  private async pickResource(kind: 'bibliography' | 'witness', pick: (item: Resource) => void) {
    const modal = dialog(kind === 'bibliography' ? 'Choose bibliography reference' : 'Choose witness'),
      list = el('div'),
      nav = el('div');
    modal.append(list, nav);
    const load = async (before = 0) => {
      const page = await api<Page<Resource>>(
        `/projects/${this.host.projectId}/editorial/resources/${kind}?before=${before}`
      );
      list.replaceChildren();
      nav.replaceChildren();
      for (const item of page.entries)
        list.append(
          button(
            (item.siglum ?? item.reference!.title) + (item.active ? '' : ' · retired'),
            () => {
              pick(item);
              modal.close();
            },
            'quiet'
          )
        );
      if (page.next_before !== null)
        nav.append(button('More resources', () => load(page.next_before!), 'quiet'));
      if (!page.entries.length)
        list.append(el('p', 'muted', 'Create a bibliography reference or witness first.'));
    };
    await load();
  }
  /** References: the project's bibliography or its witnesses, listed in a place, each editable and retirable. */
  async mountResources(root: HTMLElement, kind: 'bibliography' | 'witness') {
    const list = el('div', 'references-entries'),
      nav = el('div', 'panel-actions');
    const edit = (item?: Resource) => {
      const form = dialog(
        item
          ? kind === 'bibliography'
            ? 'Edit reference'
            : 'Edit witness'
          : kind === 'bibliography'
            ? 'New reference'
            : 'New witness',
        true
      );
      const rid = item?.reference_id ?? null,
        wid = item?.witness_id ?? operation();
      let version = item?.entity_version ?? 0;
      const title = input(item?.reference?.title ?? item?.siglum ?? ''),
        author = input(item?.reference?.author ?? ''),
        url = input(item?.reference?.url ?? ''),
        locator = input(item?.reference?.locator ?? ''),
        passage = prose(
          item?.reference?.passage ?? item?.description ?? '',
          kind === 'bibliography' ? 'Reference passage' : 'Witness description'
        );
      let referenceId: string | null = kind === 'witness' ? rid : null;
      form.append(field(kind === 'bibliography' ? 'Reference title' : 'Witness siglum', title));
      if (kind === 'bibliography')
        form.append(field('Author', author), field('URL or local reference', url), field('Locator', locator));
      else
        form.append(
          button(
            'Choose witness bibliography reference',
            () =>
              this.pickResource('bibliography', selected => {
                referenceId = selected.reference_id!;
                notify('Reference selected: ' + selected.reference!.title);
                form.dispatchEvent(new Event('kanava:resource-chosen'));
              }),
            'quiet'
          )
        );
      const put = async () => {
        const base = {operation_id: operation(), expected_version: version, active: item?.active ?? true};
        const saved =
          kind === 'bibliography'
            ? await api<Resource>(`/projects/${this.host.projectId}/bibliography/${rid ?? wid}`, 'PUT', {
                ...base,
                reference: {
                  title: title.value,
                  author: author.value,
                  url: url.value,
                  locator: locator.value,
                  passage: readText(passage),
                  passage_marks:
                    readText(passage) === item?.reference?.passage ? (item.reference.passage_marks ?? []) : []
                }
              })
            : await api<Resource>(`/projects/${this.host.projectId}/witnesses/${wid}`, 'PUT', {
                ...base,
                siglum: title.value,
                description: readText(passage),
                reference_id: referenceId
              });
        version = saved.entity_version;
      };
      form.append(field(kind === 'bibliography' ? 'Supplied passage' : 'Description', passage));
      // A new reference or witness is added on purpose; an existing one saves as you type (H2).
      if (!item)
        form.append(
          button(
            kind === 'bibliography' ? 'Add reference' : 'Add witness',
            async () => {
              await put();
              form.close();
              await load();
              await this.host.changed();
            },
            'primary'
          )
        );
      else {
        const saver = autosave([form], put, {
          valid: () => !!title.value.trim(),
          invalid: kind === 'bibliography' ? 'a reference needs a title.' : 'a witness needs a siglum.',
          within: form
        });
        form.addEventListener('kanava:resource-chosen', () => saver.changed(true));
        form.addEventListener('close', () => void load().catch(report));
      }
    };
    // One action adds to the list: the header's New reference, or the empty list's own while there is nothing yet (E4).
    const create = button(
      kind === 'bibliography' ? 'New reference' : 'New witness',
      () => edit(),
      'primary references-new'
    );
    const load = async (before = 0) => {
      const page = await api<Page<Resource>>(
        `/projects/${this.host.projectId}/editorial/resources/${kind}?before=${before}`
      );
      list.replaceChildren();
      nav.replaceChildren();
      create.hidden = !page.entries.length && !before;
      for (const item of page.entries) {
        const card = el('article', 'completion-card references-entry');
        card.append(
          el('h3', '', item.siglum ?? item.reference!.title),
          el('p', 'completion-prose', item.description ?? item.reference!.passage),
          el('small', 'muted', `Revision ${item.entity_version} · ${item.active ? 'active' : 'retired'}`),
          button(kind === 'bibliography' ? 'Edit reference' : 'Edit witness', () => edit(item), 'quiet')
        );
        card.append(
          button(
            item.active
              ? kind === 'bibliography'
                ? 'Retire reference'
                : 'Retire witness'
              : kind === 'bibliography'
                ? 'Reactivate reference'
                : 'Reactivate witness',
            async () => {
              const base = {
                operation_id: operation(),
                expected_version: item.entity_version,
                active: !item.active
              };
              if (kind === 'bibliography')
                await api(`/projects/${this.host.projectId}/bibliography/${item.reference_id}`, 'PUT', {
                  ...base,
                  reference: item.reference
                });
              else
                await api(`/projects/${this.host.projectId}/witnesses/${item.witness_id}`, 'PUT', {
                  ...base,
                  siglum: item.siglum,
                  description: item.description,
                  reference_id: item.reference_id ?? null
                });
              await load(before);
            },
            'quiet'
          )
        );
        list.append(card);
      }
      if (before)
        nav.append(
          button(kind === 'bibliography' ? 'Newest references' : 'Newest witnesses', () => load(), 'quiet')
        );
      if (page.next_before !== null)
        nav.append(
          button(
            kind === 'bibliography' ? 'Older references' : 'Older witnesses',
            () => load(page.next_before!),
            'quiet'
          )
        );
      if (!page.entries.length)
        list.append(
          emptyState(
            kind === 'bibliography'
              ? 'No references yet. Add the works your notes cite.'
              : 'No witnesses yet. Add the witnesses your apparatus readings cite.',
            button(kind === 'bibliography' ? 'Add the first reference' : 'Add the first witness', () =>
              edit()
            )
          )
        );
    };
    root.replaceChildren(create, list, nav);
    await load();
  }
  /** Applies a variant reading to a source draft, after a review of the original and the variant. */
  async variant(note: Note, index: number) {
    const modal = dialog('Review source variant', true),
      variant = note.variants[index];
    const drafts = await api<SourceDraftState[]>(`/projects/${this.host.projectId}/source-drafts`);
    const existing = drafts.find(
      d =>
        d.state === 'editing' &&
        [d.parent_source_edition_id, d.working_source_edition_id].includes(this.host.sourceId)
    );
    modal.append(
      el('h3', '', 'Original reading'),
      el('blockquote', 'tibetan', note.anchor_text),
      el('h3', '', variant.witness + ' · ' + variant.locator),
      el('blockquote', 'tibetan', variant.reading),
      el(
        'p',
        'muted',
        existing
          ? 'Add the variant to the source draft. Conflicting edits block the change.'
          : 'Create a source draft from this variant.'
      ),
      button(
        'Create reviewed variant draft',
        async () => {
          const draft = await api<SourceDraftState>(
            `/projects/${this.host.projectId}/annotations/${note.annotation_id}/variant-draft`,
            'POST',
            {
              operation_id: operation(),
              client_id: clientId,
              expected_annotation_revision: note.entity_version,
              source_edition_id: this.host.sourceId,
              variant_index: index,
              expected_source_draft_id: existing?.source_draft_id ?? null,
              expected_source_draft_revision: existing?.entity_version ?? 0
            }
          );
          modal.close();
          await this.host.openDraft(draft, note.segment_id ?? undefined);
        },
        'primary'
      )
    );
  }
}
