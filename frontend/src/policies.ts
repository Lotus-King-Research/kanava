import {recoveryStorage} from './account';
import {compactPolicyActions} from './compact_policy_actions';
import {when} from './dates';
import {glossaryFields, type GridRow} from './glossary_data';
import {backgroundSummaries, backgroundJournal, type BackgroundSummary} from './policy_background';
import {
  exportCollection,
  guidelinePresets,
  policyRecoveryHistory,
  policyImpact,
  type PolicyImpact
} from './policy_extras';
import {
  actionBar,
  api,
  ApiError,
  apart,
  button,
  clientId,
  dialog,
  el,
  field,
  input,
  notify,
  operation,
  report,
  select
} from './client';
import {disclosure, fillSection, paneSection} from './page_kit';
import {importPolicies} from './policy_imports';
import {policyConflictLabel, policyValue} from './policy_display';
import {
  applyPolicyProseChoice,
  changePolicyFields,
  changePolicy,
  indexPolicyEntries,
  emptyPolicyHistory,
  movePolicyHistory,
  recordPolicy,
  type PolicyPath,
  type PolicyFocus,
  type PolicyAction
} from './policy_history';
import {bindPolicyText, policyProse, restorePolicyFocus} from './policy_text';
import {
  PolicyDraftSession,
  findBackgroundPolicyJournal,
  policyComposing,
  savedPolicyHistory,
  policyContent,
  policyJournals,
  retainPolicyJournal,
  type PolicyDraft,
  type PolicyJournal,
  type PolicyDraftSummary
} from './policy_drafts';
import type {Edition, GlossaryEntry, Policy} from './types';
/** Where a collection applies, in the translator's words. */
const scopes: Record<string, string> = {global: 'all texts', project: 'this text', edition: 'this edition'};

type Context = {
  selection: string[] | null;
  selection_version: number;
  effective: {collections: Policy[]; conflicts: {headword: string; message: string}[]};
};
type History = {
  current_revision: number;
  items: {revision: number; created_at: string; name: string; entry_count: number}[];
  next_before: number | null;
};
const policyCache = new Map<string, Policy>();
async function completePolicy(value: Policy): Promise<Policy> {
  const count = (value as Policy & {entry_count?: number}).entry_count;
  if (count === undefined || value.entries.length === count) return value;
  const key = `${value.policy_id}:${value.revision}`,
    cached = policyCache.get(key);
  if (cached) return cached;
  const result = await api<{policy: Policy}>(`/policies/${value.policy_id}/revisions/${value.revision}`);
  policyCache.set(key, result.policy);
  while (policyCache.size > 8) policyCache.delete(policyCache.keys().next().value!);
  return result.policy;
}
const sections = [
  ['translation', 'Translation instructions'],
  ['terminology', 'Terminology conventions'],
  ['style', 'Style and voice'],
  ['context', 'Project context']
] as const;

/** Shared collections for this project: which Library collections apply to it. Glossary and Guidelines both show it;
 * without `loaded`, it reads the collections each time it opens (a Library collection imported meanwhile becomes a
 * choice), unless its controls hold a selection that differs from the saved one. */
export function sharedCollections(
  projectId: string,
  edition: Edition,
  flush: () => Promise<void>,
  applied: (context: Context) => Promise<void> | void,
  loaded?: {policies: Policy[]; context: Context}
) {
  const shared = el('details', 'control-group shared-collections'),
    summary = el('summary', '', 'Shared collections for this project');
  shared.append(summary);
  // Whether the controls hold a selection not yet applied. One changed back, or saved, is not: the section reads again.
  // `reads` orders the section's reads. A read that lands while a selection is being applied waits for the outcome: once
  // that selection is saved, every read started before it holds the earlier one (`superseded`); an apply that fails leaves
  // them valid, so a selection another window saved still comes in.
  let unapplied = () => false,
    reads = 0,
    superseded = 0,
    applying: Promise<unknown> = Promise.resolve();
  const fill = (policies: Policy[], context: Context) => {
    const mode = select(
      [
        {value: 'all', label: 'All shared glossary collections'},
        {value: 'selected', label: 'Selected glossary collections only'}
      ],
      context.selection === null ? 'all' : 'selected'
    );
    const choices = el('div');
    const selected = new Set(
      context.selection ?? policies.filter(p => p.scope === 'global').map(p => p.policy_id)
    );
    unapplied = () => {
      if ((mode.value === 'all') !== (context.selection === null)) return true;
      const saved = new Set(context.selection ?? []);
      return (
        mode.value === 'selected' &&
        (selected.size !== saved.size || [...selected].some(id => !saved.has(id)))
      );
    };
    for (const policy of policies.filter(p => p.scope === 'global')) {
      const box = input();
      box.type = 'checkbox';
      box.checked = selected.has(policy.policy_id);
      box.onchange = () => (box.checked ? selected.add(policy.policy_id) : selected.delete(policy.policy_id));
      choices.append(field(policy.name + (policy.active ? '' : ' · retired'), box));
    }
    const updateChoices = () => {
      choices.hidden = mode.value === 'all';
    };
    mode.onchange = updateChoices;
    updateChoices();
    shared.append(
      field('Shared collection selection', mode),
      choices,
      button(
        'Apply shared collections',
        async () => {
          await flush();
          shared.inert = true;
          const started = reads;
          try {
            const saving = api<{selection: string[] | null; selection_version: number}>(
              `/projects/${projectId}/shared-policies`,
              'PUT',
              {
                expected_version: context.selection_version,
                collection_ids: mode.value === 'all' ? null : [...selected]
              }
            );
            applying = saving.then(
              () => {
                superseded = Math.max(superseded, started);
              },
              () => {}
            );
            const result = await saving;
            Object.assign(context, result);
            notify('Shared collections updated. Affected passages are flagged for review.');
            await applied(
              await api<Context>(`/editions/${edition.translation_edition_id}/policy-context?summary=true`)
            );
          } finally {
            shared.inert = false;
          }
        },
        'quiet'
      )
    );
  };
  if (loaded) fill(loaded.policies, loaded.context);
  else {
    // Each opening reads again, and only the latest read fills the section: one started before it was closed and opened
    // again could leave out a collection imported meanwhile, and one started before a selection was applied would bring
    // the earlier selection back.
    shared.addEventListener('toggle', () => {
      if (!shared.open || unapplied()) return;
      const read = ++reads;
      void Promise.all([
        api<Policy[]>('/policies?summary=true'),
        api<Context>(`/editions/${edition.translation_edition_id}/policy-context?summary=true`)
      ])
        .then(async ([policies, context]) => {
          await applying;
          if (read === reads && read > superseded && shared.isConnected && !unapplied()) {
            shared.replaceChildren(summary);
            fill(policies, context);
          }
        })
        // A read that a saved selection superseded, or a section no longer shown, has nothing to say about a failure.
        .catch(async error => {
          await applying;
          if (read === reads && read > superseded && shared.isConnected) report(error);
        });
    });
  }
  return shared;
}
/** Where Guidelines and the Glossary's editor share the collection and draft this window last worked on. */
export function policyChoiceKey(library: string, projectId: string, editionId: string) {
  return `kanava-policy-choice:${library}:${clientId}:${projectId}:${editionId}`;
}
/** The draft of a collection that this window continues, as its editor finds it: the shared draft while the two editors
 * are paired on the collection, otherwise this window's latest one; none once the shared draft was applied or discarded. */
export async function windowPolicyDraft(library: string, key: string, policyId: string, paired: boolean) {
  let draftChoice: string | null = null;
  if (paired)
    try {
      draftChoice = recoveryStorage.getItem(key + ':draft');
    } catch {
      /* Unpaired: this window's latest draft. */
    }
  if (draftChoice === '') return undefined;
  const local = (await policyJournals(library))
    .filter(
      j =>
        j.client_id === clientId &&
        j.policy.policy_id === policyId &&
        (!draftChoice || j.draft_id === draftChoice)
    )
    .sort((a, b) => b.updated_at.localeCompare(a.updated_at))[0];
  return local ?? (await findBackgroundPolicyJournal(library, clientId, policyId, draftChoice ?? undefined));
}
/** Used by: the editions that select a collection. */
export async function collectionUsage(policyId: string) {
  const result = await api<{
    active: boolean;
    editions: {project_title: string; edition_name: string; language: string}[];
  }>(`/policies/${policyId}/usage`);
  const modal = dialog('Collection usage');
  modal.append(
    el(
      'p',
      'muted',
      result.active
        ? 'Selected in these editions. Individual terms can be overridden.'
        : 'This collection is retired. These selections will apply if it is reactivated.'
    )
  );
  for (const edition of result.editions)
    modal.append(el('p', '', `${edition.project_title} · ${edition.edition_name} · ${edition.language}`));
  if (!result.editions.length) modal.append(el('p', '', 'No editions currently select this collection.'));
}
/** The Glossary place hosts this editor for the collection its menu shows. The Glossary chooses the collection and
 * carries the collection actions, so the editor keeps only the collection's settings, its terms and their draft. */
export interface PolicyHost {
  /** The collection the Glossary shows. */
  readonly collection: string;
  /** Whether All term fields is open; it stays as it was when the editor is drawn again. */
  termsOpen: boolean;
  /** Shows another collection, for a draft recovered into the editor; false when the Glossary cannot show it. */
  show(policyId: string): Promise<boolean>;
  /** A revision of the collection was saved here: applied or restored. */
  saved(policy: Policy): Promise<void>;
}

export class PolicyPane {
  private policies: Policy[] = [];
  private context!: Context;
  private choice = '';
  /** New collection was chosen: the editor starts one, not the collection in use. */
  private fresh = false;
  private dirty = false;
  private current: Policy | null = null;
  private draft: PolicyDraftSession | null = null;
  private editSequence = 0;
  private historyBusy = false;
  private openTerms = false;
  private updateHistoryStatus?: () => void;
  private termView = {search: '', lifecycle: 'all', order: 'stored', page: 0, open: new Set<string>()};
  private readonly content = el('div', 'policy-editor');
  private readonly status = el('p', 'muted policy-save-status');
  /** Guidelines' place shows where its draft stands in its header's save line (placeStatus). */
  private statusPlaced = false;
  /** Guidelines' Advanced: its groups, filled for the collection shown, its control, and whether it was left open. */
  private groups: {management: HTMLElement; history: HTMLElement; settings: HTMLElement} | null = null;
  private advanced: {
    panel: {open: boolean; set(open: boolean): Promise<void>};
    toggle: HTMLButtonElement;
  } | null = null;
  private advancedOpen = false;
  /** The collection not applied yet whose settings Advanced was opened for, once: closing it again is respected. */
  private settingsShown = '';
  private get contextKey() {
    return policyChoiceKey(this.library, this.projectId, this.edition.translation_edition_id);
  }
  /** Guidelines and the Glossary's editor share the collection and draft this window last worked on, so a draft and its
   * undo continue from one to the other. The Glossary's editor follows its own menu: it reads the shared draft only for
   * the same collection and takes the choice over only when it edits, so opening the Glossary changes nothing. */
  private get paired() {
    if (!this.host) return true;
    try {
      return recoveryStorage.getItem(this.contextKey) === this.choice;
    } catch {
      return false;
    }
  }
  private retainChoice(policyId: string, draftId: string) {
    try {
      recoveryStorage.setItem(this.contextKey, policyId);
      recoveryStorage.setItem(this.contextKey + ':draft', draftId);
    } catch {
      /* Durable drafts remain discoverable in the library. */
    }
  }
  private get termsOpen() {
    return this.host ? this.host.termsOpen : this.openTerms;
  }
  private set termsOpen(open: boolean) {
    if (this.host) this.host.termsOpen = open;
    else this.openTerms = open;
  }
  constructor(
    private root: HTMLElement,
    private mode: string,
    private projectId: string,
    private edition: Edition,
    private library: string,
    private navigate?: (mode: string, policyId?: string) => Promise<void>,
    private navigateImpact?: (impact: PolicyImpact) => Promise<void>,
    private host?: PolicyHost
  ) {}

  async mount() {
    if (this.mode === 'glossary') compactPolicyActions(this.root);
    [this.policies, this.context] = await Promise.all([
      api<Policy[]>('/policies?summary=true'),
      api<Context>(`/editions/${this.edition.translation_edition_id}/policy-context?summary=true`)
    ]);
    if (!this.root.isConnected) return;
    if (!this.host)
      try {
        this.choice = recoveryStorage.getItem(this.contextKey) ?? '';
      } catch {
        /* Saving will report unavailable storage. */
      }
    await this.migrateLegacy();
    this.render();
    // The Glossary shows its own link to the same recovery.
    if (this.host) return;
    const [retained, journals] = await Promise.all([
      api<{items: PolicyDraftSummary[]; next_before: number | null}>(
        `/editions/${this.edition.translation_edition_id}/policy-drafts`
      ),
      policyJournals(this.library)
    ]);
    if (this.root.isConnected) {
      const ids = new Set(retained.items.map(d => d.id));
      for (const j of journals)
        if (
          j.policy.scope === 'global' ||
          (j.project_id === this.projectId &&
            (j.policy.scope === 'project' || j.policy.scope_id === this.edition.translation_edition_id))
        )
          ids.add(j.draft_id);
      const more = retained.next_before ? '+' : '';
      if (ids.size)
        this.root.prepend(
          button(
            `${ids.size}${more} unfinished ${ids.size === 1 && !more ? 'draft' : 'drafts'} · Review and recover`,
            () => this.recoveries(),
            'quiet glossary-recovery-link'
          )
        );
    }
  }
  async openRecovery() {
    await this.recoveries();
  }
  /** Where the draft stands goes to the place's save line: the status takes the slot's place in the header. */
  placeStatus(slot: HTMLElement) {
    this.status.classList.add('place-save');
    slot.replaceWith(this.status);
    this.statusPlaced = true;
  }
  /** Advanced, open: where an undo returns focus to one of the collection's settings, or a test or a link asks for it. */
  async openAdvanced() {
    if (!this.advanced || this.advanced.panel.open) return;
    this.advancedOpen = true;
    this.advanced.toggle.setAttribute('aria-expanded', 'true');
    await this.advanced.panel.set(true);
  }
  async openHistory(id?: string) {
    const value = id ? this.relevant().find(p => p.policy_id === id) : this.current;
    if (value?.revision) await this.history(await completePolicy(value));
  }
  /** Whether this editor holds unapplied changes to the collection. Only Apply changes applies them. */
  pendingFor(policyId: string) {
    return !!this.draft && this.current?.policy_id === policyId;
  }
  private relevant() {
    return this.policies.filter(
      p =>
        p.scope === 'global' ||
        p.scope_id === this.projectId ||
        p.scope_id === this.edition.translation_edition_id
    );
  }
  /** The collection Guidelines opens on: the one this project has in use, then this edition's own. A shared collection
   * applies to every project, so it is chosen from the list and never opened by default: writing here never changes
   * every project's instructions, or starts their reviews again, unasked. */
  private inUse() {
    const applied = this.context.effective.collections;
    return (
      (
        applied.find(p => p.scope === 'project' && p.scope_id === this.projectId) ??
        applied.find(p => p.scope === 'edition' && p.scope_id === this.edition.translation_edition_id)
      )?.policy_id ?? null
    );
  }
  private render() {
    this.root.replaceChildren();
    if (this.host) this.choice = this.host.collection;
    else {
      // The collection in use opens first, as the Glossary's does (weak spots E4); New collection is an action, and a
      // collection not saved yet is listed as that.
      if (!this.choice && !this.fresh) this.choice = this.inUse() ?? '';
      const options = this.relevant().map(p => ({
        label: `${p.name} · ${scopes[p.scope] ?? p.scope} · revision ${p.revision}${p.active ? '' : ' · retired'}`,
        value: p.policy_id
      }));
      if (!options.some(p => p.value === this.choice))
        options.unshift({label: 'New collection · not saved yet', value: this.choice});
      const menu = select(options, this.choice);
      menu.onchange = () => {
        const selected = menu.value;
        void (async () => {
          await this.draft?.flush();
          this.choice = selected;
          recoveryStorage.removeItem(this.contextKey + ':draft');
          await this.edit();
        })().catch(report);
      };
      // Guidelines in the Glossary's frame (coherence review A4): the collection first, then its guidelines, then Advanced
      // with the Glossary's groups in the Glossary's order.
      const create = button(
        'New collection',
        () =>
          void (async () => {
            if (!this.relevant().some(p => p.policy_id === this.choice)) return;
            await this.draft?.flush();
            this.choice = '';
            this.fresh = true;
            recoveryStorage.removeItem(this.contextKey + ':draft');
            this.render();
          })().catch(report),
        'quiet'
      );
      // A collection not saved yet is new already.
      create.hidden = !this.relevant().some(p => p.policy_id === this.choice);
      // The section names the menu, as the Glossary's header does; the menu keeps the name for assistive technology (cohesion C10).
      const collection = paneSection('Collection', [create], 'policy-collection');
      menu.setAttribute('aria-label', 'Collection');
      collection.append(menu);
      this.root.append(collection);
    }
    if (!this.statusPlaced) this.root.append(this.status);
    this.root.append(this.content);
    const conflicts = el('div', 'policy-conflicts');
    for (const conflict of this.context.effective.conflicts)
      conflicts.append(el('p', 'finding', `${conflict.headword} — ${conflict.message}`));
    if (this.host) this.root.append(conflicts);
    else {
      const groups = {
        management: paneSection('Collection management'),
        history: paneSection('History and recovery'),
        settings: paneSection('Collection settings')
      };
      const body = el('div', 'collection-advanced-content');
      body.append(
        groups.management,
        groups.history,
        groups.settings,
        sharedCollections(
          this.projectId,
          this.edition,
          async () => {
            await this.draft?.flush();
          },
          context => {
            this.context = context;
            if (this.root.isConnected) this.render();
          },
          {policies: this.policies, context: this.context}
        ),
        conflicts
      );
      // Advanced stays as it was left when the pane is drawn again.
      const advanced = disclosure('Advanced', body, 'collection-advanced');
      advanced.toggle.addEventListener('click', () => {
        this.advancedOpen = !this.advancedOpen;
      });
      if (this.advancedOpen) {
        advanced.toggle.setAttribute('aria-expanded', 'true');
        void advanced.panel.set(true);
      }
      this.root.append(advanced.box);
      this.groups = groups;
      this.advanced = advanced;
    }
    void this.edit().catch(report);
  }
  private async edit(copy?: Policy, recovered?: PolicyDraftSession) {
    const sequence = ++this.editSequence;
    let summary = this.relevant().find(p => p.policy_id === this.choice);
    if (this.host && !summary && !copy) {
      // The Glossary may show a collection newer than this list, or one this editor does not edit.
      this.policies = await api<Policy[]>('/policies?summary=true');
      summary = this.relevant().find(p => p.policy_id === this.choice);
      if (sequence !== this.editSequence || !this.root.isConnected) return;
      if (!summary) {
        this.current = null;
        this.draft = null;
        this.status.textContent = '';
        this.content.replaceChildren();
        return;
      }
    }
    const old = summary ? await completePolicy(summary) : undefined;
    let value: Policy = structuredClone(
      copy ??
        old ?? {
          policy_id: operation(),
          name: 'Glossary and guidelines',
          scope: 'project',
          scope_id: this.projectId,
          revision: 0,
          entries: [],
          guidelines: {translation: '', terminology: '', style: '', context: ''},
          active: true
        }
    );
    const paired = this.paired,
      choice = this.choice,
      local = await windowPolicyDraft(this.library, this.contextKey, choice, paired);
    const found =
      recovered ??
      (!copy && local
        ? (PolicyDraftSession.existing(local) ??
          new PolicyDraftSession(
            this.library,
            this.projectId,
            this.edition.translation_edition_id,
            local.policy,
            local
          ))
        : null);
    const saved = found ? null : await savedPolicyHistory(this.library, value);
    if (sequence !== this.editSequence || !this.root.isConnected) return;
    // Typing in the fields still shown can start this window's draft of the collection while the reads above run, before
    // its journal is written. The edit continues that draft: drawing the saved collection over it would leave the typing
    // out of view and clear the window's draft choice, so a reload would open the saved collection without it.
    const editing =
      found ??
      (!copy &&
      this.draft?.policy.policy_id === choice &&
      PolicyDraftSession.existing(this.draft.journal) === this.draft
        ? this.draft
        : null);
    const history = editing ? (editing.journal.history ??= emptyPolicyHistory()) : saved!;
    this.draft = editing;
    this.content.inert = false;
    if (this.draft) value = this.draft.policy;
    if (value.revision) {
      const mutable = (action: PolicyAction) =>
        !action.patches.some(p => p.path[0] === 'scope' || p.path[0] === 'scope_id');
      history.undo = history.undo.filter(mutable);
      history.redo = history.redo.filter(mutable);
    }
    this.choice = value.policy_id;
    this.fresh = false;
    this.current = value;
    this.dirty = !!this.draft || !!copy || !old;
    indexPolicyEntries(value);
    const prepared =
      !editing && value.entries.length > 2000
        ? new PolicyDraftSession(
            this.library,
            this.projectId,
            this.edition.translation_edition_id,
            value,
            undefined,
            true
          )
        : null;
    const undo = button('Undo change', () => travel('undo'), 'quiet'),
      redo = button('Redo change', () => travel('redo'), 'quiet');
    const historyStatus = el('span', 'muted policy-undo-status');
    // The draft's actions show only where they apply (cohesion C8); they are made below, after the fields.
    let actions = () => {};
    const status = () => {
      if (this.root.isConnected && this.current === value) {
        undo.disabled = !history.undo.length || this.historyBusy;
        redo.disabled = !history.redo.length || this.historyBusy;
        undo.title = history.undo.at(-1)?.label ?? 'No changes to undo';
        redo.title = history.redo.at(-1)?.label ?? 'No changes to redo';
        historyStatus.textContent = history.undo.length ? `Undo: ${history.undo.at(-1)!.label}` : '';
        actions();
        this.status.textContent =
          this.draft?.status ?? (old ? `Saved revision ${old.revision}` : 'Not saved yet');
        if (this.draft && this.paired) {
          try {
            recoveryStorage.setItem(this.contextKey + ':draft', this.draft.journal.draft_id);
          } catch {
            /* Library recovery remains available. */
          }
        }
        if (this.draft?.error instanceof ApiError)
          for (const item of this.draft.error.diagnostics as {path: string; message: string}[])
            this.status.append(el('span', 'finding', ` ${item.path}: ${item.message}`));
      }
    };
    this.updateHistoryStatus = status;
    const remember = () => {
      this.dirty = true;
      if (!this.draft) {
        this.draft =
          prepared ??
          new PolicyDraftSession(this.library, this.projectId, this.edition.translation_edition_id, value);
        this.draft.journal.policy = value;
      }
      this.draft.journal.history = history;
      this.draft.onStatus = status;
      this.draft.changed();
      this.retainChoice(value.policy_id, this.draft.journal.draft_id);
    };
    if (this.draft) this.draft.onStatus = status;
    if (paired || recovered) this.retainChoice(value.policy_id, this.draft?.journal.draft_id ?? '');
    const change = (path: PolicyPath, after: unknown, label: string, options: Partial<PolicyAction> = {}) => {
      if (changePolicy(value, history, path, after, label, options)) remember();
    };
    const text = (
      node: HTMLElement,
      path: PolicyPath,
      label: string,
      convert: (text: string) => unknown = value => value
    ) => {
      const rich = node.classList.contains('policy-prose');
      const marksPath =
        path.at(-1) === 'passage'
          ? [...path.slice(0, -1), 'passage_marks']
          : [...path.slice(0, -1), 'prose_marks', path.at(-1)!];
      bindPolicyText(
        node,
        path,
        (content, beforeFocus, afterFocus, group, marks) => {
          const options = {beforeFocus, afterFocus, group};
          if (!rich) change(path, convert(content), label, options);
          else if (
            changePolicyFields(
              value,
              history,
              [
                {path, after: content},
                {path: marksPath, after: marks?.length ? marks : null}
              ],
              label,
              options
            )
          )
            remember();
        },
        () => void this.draft?.flush().catch(report),
        rich ? label : undefined
      );
    };
    const travel = async (direction: 'undo' | 'redo') => {
      if (this.historyBusy || policyComposing()) return;
      this.historyBusy = true;
      try {
        if (!movePolicyHistory(value, history, direction)) return;
        remember();
        let destination =
          history.focus?.path[0] === 'guidelines'
            ? 'guidelines'
            : history.focus?.path[0] === 'entries'
              ? 'glossary'
              : this.mode;
        // The Glossary edits saved collections only: a term of one not created yet stays in view here, under All term fields.
        if (destination === 'glossary' && !this.host && !value.revision) destination = this.mode;
        if (destination !== this.mode && this.navigate) await this.navigate(destination, value.policy_id);
        else {
          this.mode = destination;
          await this.edit(undefined, this.draft!);
        }
      } finally {
        this.historyBusy = false;
        this.updateHistoryStatus?.();
      }
    };
    // Undo and redo cover every field of the collection: in Guidelines its settings are under Advanced, outside the content.
    const keys = this.host ? this.content : this.root;
    keys.onkeydown = event => {
      if (!(event.metaKey || event.ctrlKey) || event.altKey || event.isComposing || policyComposing()) return;
      const key = event.key.toLowerCase();
      if (key === 'z' || (key === 'y' && !event.metaKey)) {
        event.preventDefault();
        event.stopPropagation();
        void travel(key === 'y' || event.shiftKey ? 'redo' : 'undo').catch(report);
      }
    };
    keys.onbeforeinput = event => {
      if (event.inputType === 'historyUndo' || event.inputType === 'historyRedo') {
        event.preventDefault();
        event.stopPropagation();
        if (!event.isComposing && !policyComposing())
          void travel(event.inputType === 'historyUndo' ? 'undo' : 'redo').catch(report);
      }
    };
    status();
    this.content.replaceChildren();
    const historyBar = el('div', 'panel-actions policy-undo');
    historyBar.append(undo, redo, historyStatus);
    // The collection's settings: in the Glossary's Collection settings they lead its column; in Guidelines they go to Advanced.
    const settings: Node[] = [];
    const name = input(value.name);
    text(name, ['name'], 'Collection name');
    settings.push(field('Collection name', name));
    const scope = select(
      [
        {value: 'global', label: 'Shared glossary · reusable in projects'},
        {value: 'project', label: 'This project'},
        {value: 'edition', label: 'This translation edition'}
      ],
      value.scope
    );
    scope.disabled = value.revision > 0;
    scope.dataset.policyField = JSON.stringify(['scope']);
    scope.onchange = () => {
      const scopeId =
        scope.value === 'global'
          ? null
          : scope.value === 'project'
            ? this.projectId
            : this.edition.translation_edition_id;
      recordPolicy(history, {
        label: 'Applies to',
        at: Date.now(),
        patches: [
          {path: ['scope'], before: value.scope, after: scope.value},
          {path: ['scope_id'], before: value.scope_id, after: scopeId}
        ],
        beforeFocus: {path: ['scope']},
        afterFocus: {path: ['scope']}
      });
      value.scope = scope.value;
      value.scope_id = scopeId;
      remember();
    };
    settings.push(field('Applies to', scope));
    const active = input();
    active.type = 'checkbox';
    active.checked = value.active;
    active.dataset.policyField = JSON.stringify(['active']);
    active.onchange = () =>
      change(['active'], active.checked, 'Collection active', {
        beforeFocus: {path: ['active']},
        afterFocus: {path: ['active']}
      });
    settings.push(field('Collection active', active));
    if (old)
      settings.push(
        el(
          'p',
          'muted',
          this.context.effective.collections.some(p => p.policy_id === old.policy_id)
            ? 'Applied to this edition. Edition overrides take precedence over project and shared terms.'
            : 'This collection is not applied to this edition.'
        )
      );
    if (value.revision && this.navigateImpact)
      settings.push(button('Affected passages', () => policyImpact(value, this.navigateImpact!), 'quiet'));
    if (this.host) this.content.append(historyBar, ...settings);
    else {
      // Undo and redo stay at hand above the guidelines; the settings are under Advanced, open for a collection not
      // applied yet, whose name and scope are chosen before its first revision fixes the scope.
      this.content.append(historyBar);
      this.groups!.settings.inert = false;
      fillSection(this.groups!.settings, ...settings);
      if (!value.revision && this.settingsShown !== value.policy_id) {
        this.settingsShown = value.policy_id;
        void this.openAdvanced().catch(report);
      }
    }
    const focus = history.focus;
    if (this.mode === 'guidelines') {
      this.content.append(
        button(
          'Guideline presets',
          () =>
            guidelinePresets(value.guidelines, async preset => {
              if (!this.root.isConnected || this.current !== value)
                throw new Error(
                  'The guidelines changed while the preset was open. Review them in the current panel.'
                );
              const patches = [
                ...sections.map(([key]) => ({
                  path: ['guidelines', key] as PolicyPath,
                  before: value.guidelines[key],
                  after: preset.guidelines[key]
                })),
                {
                  path: ['guidelines', 'prose_marks'],
                  before: value.guidelines.prose_marks ?? null,
                  after: preset.guidelines.prose_marks ?? null
                }
              ];
              recordPolicy(history, {
                label: 'Apply guideline preset',
                patches,
                at: Date.now(),
                beforeFocus: {path: ['guidelines', 'translation']},
                afterFocus: {path: ['guidelines', 'translation']}
              });
              value.guidelines = structuredClone(preset.guidelines);
              remember();
              await this.draft!.flush();
              const editing = this.draft!;
              await api(`/policy-drafts/${editing.journal.draft_id}/preset-use`, 'POST', {
                operation_id: operation(),
                client_id: clientId,
                expected_sequence: editing.journal.sequence,
                preset_id: preset.preset_id,
                preset_revision: preset.entity_version
              });
              if (this.root.isConnected && this.current === value) await this.edit(undefined, editing);
            }),
          'quiet'
        )
      );
      for (const [key, label] of sections) {
        const editor = policyProse(
          value.guidelines[key],
          key === 'style' ? 'Describe the target-language style…' : 'Add instructions…',
          value.guidelines.prose_marks?.[key]
        );
        text(editor, ['guidelines', key], label);
        this.content.append(field(label, editor));
      }
    }
    // Every field of every term: the table has eight columns; aliases, renderings, references and retiring are here. The
    // Glossary shows saved collections only, so a draft of one not created yet (a recovered one) keeps its terms in view here.
    if (
      this.mode !== 'guidelines' ||
      (!this.host && !value.revision && (value.entries.length > 0 || focus?.path[0] === 'entries'))
    ) {
      const terms = el('details', 'glossary-term-fields');
      terms.append(el('summary', '', 'All term fields'));
      terms.open = this.termsOpen || focus?.path[0] === 'entries';
      terms.ontoggle = () => {
        if (terms.isConnected) this.termsOpen = terms.open;
      };
      (this.host ? this.content : this.groups!.settings).append(terms);
      this.terms(value, change, text, focus, terms);
    }
    const lock = (on: boolean) => {
      this.content.inert = on;
      if (this.groups) this.groups.settings.inert = on;
    };
    const apply = button(
        'Apply changes',
        async () => {
          if (!this.draft) remember();
          const editing = this.draft!;
          lock(true);
          try {
            const saved = await editing.apply();
            await this.acceptSaved(saved, editing);
            notify('Changes applied.');
          } finally {
            lock(false);
          }
        },
        'primary'
      ),
      discard = button(
        'Discard changes',
        async () => {
          const editing = this.draft;
          await editing?.discard();
          if (this.current !== value || !this.root.isConnected) return;
          this.draft = null;
          this.policies = await api<Policy[]>('/policies?summary=true');
          if (this.paired) recoveryStorage.setItem(this.contextKey + ':draft', '');
          this.choice = old?.policy_id ?? '';
          await this.edit();
        },
        'quiet'
      ),
      compare = button('Compare with saved version', () => this.compare(), 'quiet'),
      retry = button(
        'Retry draft save',
        async () => {
          await this.draft?.flush();
        },
        'quiet'
      ),
      separate = button(
        'Keep as a separate draft',
        async () => {
          const current = this.draft;
          if (!current) return;
          const separate = new PolicyDraftSession(
            this.library,
            this.projectId,
            this.edition.translation_edition_id,
            current.policy
          );
          separate.journal.history = structuredClone(current.journal.history ?? emptyPolicyHistory());
          separate.changed();
          await separate.flush();
          current.suspend();
          await this.edit(undefined, separate);
        },
        'quiet'
      );
    // Discard and Compare with a draft (Compare against a saved revision), Retry when a save failed or a reload left it
    // unconfirmed, Keep as a separate draft when the draft changed elsewhere; Apply waits for a change.
    actions = () => {
      const draft = this.draft;
      discard.hidden = !draft;
      compare.hidden = !draft || !old;
      retry.hidden = !draft?.retryable;
      separate.hidden = !draft?.conflicted;
      apply.disabled = !this.dirty && !draft;
    };
    actions();
    if (this.host) {
      const row = el('div', 'panel-actions');
      row.append(apply, discard, compare, retry, separate);
      this.content.append(row);
    } else {
      // Guidelines' own collection actions, in Advanced as the Glossary has them: managing the collection, then its
      // history and recovery. Its main actions end the guidelines, with the draft's own recovery, as the Glossary's do:
      // Discard apart, Retry and Keep as a separate draft, Compare, then Apply, last.
      const management = el('div', 'panel-actions');
      management.append(
        button(
          'Import collection',
          () => {
            if (this.draft) throw new Error('Apply or discard the draft before importing.');
            importPolicies(this.projectId, this.edition, this.relevant(), async policy => {
              if (!this.draft) this.current = policy;
              await this.acceptSaved(policy, null);
            });
          },
          'quiet'
        ),
        button(
          'Duplicate collection',
          () => {
            const duplicate = structuredClone(value);
            duplicate.policy_id = operation();
            duplicate.revision = 0;
            duplicate.name += ' copy';
            this.choice = duplicate.policy_id;
            void this.edit(duplicate).catch(report);
          },
          'quiet'
        ),
        button(
          'Export collection',
          () => {
            // The draft this editor holds for the collection when the export is asked for, whichever object holds it: a switch
            // of collection, or an apply, finishing while the dialog is open does not change what it exports.
            const draft = this.draft?.policy.policy_id === value.policy_id ? this.draft.policy : null;
            exportCollection(
              value.name,
              async () => value,
              value.revision ? () => this.tableRows(value, draft) : undefined
            );
          },
          'quiet'
        )
      );
      if (old) management.append(button('Used by', () => collectionUsage(old.policy_id), 'quiet'));
      const recovery = el('div', 'panel-actions');
      if (old) recovery.append(button('Revision history', () => this.history(old), 'quiet'));
      recovery.append(button('Recover unsaved changes', () => this.recoveries(), 'quiet'));
      fillSection(this.groups!.management, management);
      fillSection(this.groups!.history, recovery);
      this.content.append(actionBar(apart(discard), retry, separate, compare, apply));
    }
    if (copy) remember();
    if (focus) {
      // An undo that returns to one of the collection's settings opens Advanced, where they are, first.
      if (!this.host && focus.path[0] !== 'guidelines') await this.openAdvanced();
      restorePolicyFocus(this.host ? this.content : this.root, focus);
      delete history.focus;
    }
  }
  private async acceptSaved(policy: Policy, expectedDraft?: PolicyDraftSession | null) {
    this.policies = [...this.policies.filter(p => p.policy_id !== policy.policy_id), policy];
    if (
      this.current?.policy_id !== policy.policy_id ||
      (expectedDraft !== undefined && this.draft !== expectedDraft)
    )
      return;
    this.draft = null;
    if (this.paired) recoveryStorage.setItem(this.contextKey + ':draft', '');
    this.choice = policy.policy_id;
    this.dirty = false;
    try {
      this.context = await api<Context>(
        `/editions/${this.edition.translation_edition_id}/policy-context?summary=true`
      );
    } catch (error) {
      report(error);
    }
    // The Glossary reads its collections again: the name, count and state may have changed. The revision is saved
    // either way, so this editor shows it even when that read fails.
    if (this.host && this.root.isConnected)
      try {
        await this.host.saved(policy);
      } catch (error) {
        report(error);
      }
    if (this.root.isConnected && this.current?.policy_id === policy.policy_id) this.render();
  }
  /** Export collection's CSV from Guidelines. Without a draft, the collection's table as saved now: the revision this
   * editor read may be older than rows completed in another window. With one, the table as Apply changes leaves it: this
   * draft's terms with the unfinished rows saved in the table, which stay until they are completed there. */
  private async tableRows(value: Policy, draft: Policy | null): Promise<GridRow[]> {
    const table = await api<{rows: GridRow[]}>(`/policies/${value.policy_id}/table`);
    if (!draft) return table.rows;
    const cells = (entry: GlossaryEntry) => glossaryFields.map(key => entry[key] ?? ''),
      drafted = new Map(draft.entries.map(entry => [entry.entry_id, entry]));
    const unfinished = (row: GridRow) => !row.cells[0].trim() || !row.cells[1].trim();
    const rows = table.rows.flatMap(row =>
      drafted.has(row.entry_id)
        ? [{entry_id: row.entry_id, cells: cells(drafted.get(row.entry_id)!)}]
        : unfinished(row)
          ? [row]
          : []
    );
    const listed = new Set(rows.map(row => row.entry_id));
    return [
      ...rows,
      ...draft.entries
        .filter(entry => !listed.has(entry.entry_id))
        .map(entry => ({entry_id: entry.entry_id, cells: cells(entry)}))
    ];
  }
  private async migrateLegacy() {
    const prefix = `kanava-policy-draft:${this.library}:`,
      journals = await policyJournals(this.library);
    for (const key of Object.keys(localStorage).filter(
      k => k.startsWith(prefix) && !k.endsWith(':operation')
    )) {
      try {
        const policy = JSON.parse(recoveryStorage.getItem(key) ?? 'null') as Policy;
        const originalClient = key.slice(prefix.length).split(':')[0];
        if (
          !policy?.policy_id ||
          !Array.isArray(policy.entries) ||
          !policy.guidelines ||
          journals.some(j => j.client_id === originalClient && j.policy.policy_id === policy.policy_id)
        )
          continue;
        if (
          policy.scope !== 'global' &&
          policy.scope_id !== this.projectId &&
          policy.scope_id !== this.edition.translation_edition_id
        )
          continue;
        const id = 'policy_draft_' + operation();
        const retry = JSON.parse(recoveryStorage.getItem(key + ':operation') ?? 'null');
        const retained: PolicyJournal = {
          key: `${this.library}:${id}`,
          library: this.library,
          draft_id: id,
          client_id: originalClient,
          project_id: this.projectId,
          translation_edition_id: this.edition.translation_edition_id,
          sequence: 0,
          policy: policyContent(policy),
          generation: 1,
          savedGeneration: 0,
          updated_at: new Date().toISOString()
        };
        if (retry?.identity && retry?.payload) retained.legacyApply = retry;
        await retainPolicyJournal(retained);
        journals.push(retained);
      } catch (error) {
        report(error);
      }
    }
  }
  private previewPolicy(root: HTMLElement, policy: Policy) {
    root.append(el('h3', '', policy.name));
    for (const [key, label] of sections) {
      root.append(el('h4', '', label));
      policyValue(root, {
        text: policy.guidelines[key] || 'Empty',
        marks: policy.guidelines.prose_marks?.[key] ?? []
      });
    }
    let page = 0;
    const terms = el('div');
    root.append(terms);
    const render = () => {
      terms.replaceChildren();
      for (const entry of policy.entries.slice(page * 30, (page + 1) * 30)) {
        const card = el('article', 'history-entry');
        card.append(el('h4', 'tibetan', entry.headword || 'Unfinished term'));
        policyValue(card, {...entry, headword: ''});
        terms.append(card);
      }
      const previous = button(
          'Previous draft terms',
          () => {
            page--;
            render();
          },
          'quiet'
        ),
        next = button(
          'Next draft terms',
          () => {
            page++;
            render();
          },
          'quiet'
        );
      previous.disabled = page === 0;
      next.disabled = (page + 1) * 30 >= policy.entries.length;
      terms.append(previous, el('span', 'muted', `${policy.entries.length} terms`), next);
    };
    render();
  }
  /** The second kind of recovery, from Recover unsaved changes: every saved state of earlier drafts, applied and discarded ones too. */
  private async recoveryHistory(parent: HTMLDialogElement) {
    await this.draft?.flush();
    await policyRecoveryHistory(
      this.projectId,
      this.edition.translation_edition_id,
      (root, policy) => this.previewPolicy(root, policy),
      async copied => {
        await this.draft?.flush();
        const journal: PolicyJournal = {
          key: `${this.library}:${copied.draft_id}`,
          library: this.library,
          draft_id: copied.draft_id,
          client_id: clientId,
          project_id: copied.project_id,
          translation_edition_id: copied.translation_edition_id,
          sequence: copied.sequence,
          policy: copied.policy,
          generation: 0,
          savedGeneration: 0,
          updated_at: copied.updated_at
        };
        const session = new PolicyDraftSession(
          this.library,
          this.projectId,
          this.edition.translation_edition_id,
          copied.policy,
          journal
        );
        await session.retain();
        parent.close();
        if (!this.root.isConnected || (this.host && !(await this.land(session)))) return;
        this.choice = copied.policy.policy_id;
        await this.edit(undefined, session);
      }
    );
  }
  /** A draft recovered in the Glossary continues where its collection is shown: in this editor, in the Glossary once it
   * shows that collection, or in Guidelines while the collection is not created yet. False when it continues elsewhere. */
  private async land(session: PolicyDraftSession) {
    const id = session.policy.policy_id;
    this.retainChoice(id, session.journal.draft_id);
    if (id === this.host!.collection) return true;
    if (await this.host!.show(id)) return false;
    notify(
      'This draft is for a collection that is not created yet. It continues in Guidelines; Apply changes creates the collection.'
    );
    await this.navigate?.('guidelines', id);
    return false;
  }
  private async recoveries() {
    const modal = dialog('Recover unsaved changes', true),
      list = el('div'),
      preview = el('div'),
      earlier = el('div', 'policy-recovery-history');
    earlier.append(
      el('p', 'muted', 'Earlier saved drafts, applied and discarded ones too, are in Recovery history.'),
      button('Recovery history', () => this.recoveryHistory(modal), 'quiet')
    );
    modal.append(
      el('p', 'muted', 'Recover unapplied changes from another window or session.'),
      list,
      earlier,
      preview
    );
    const locals = (await policyJournals(this.library)).filter(
      j =>
        j.policy.scope === 'global' ||
        (j.project_id === this.projectId &&
          (j.policy.scope === 'project' || j.policy.scope_id === this.edition.translation_edition_id))
    );
    const seen = new Set<string>();
    let selection = 0;
    const show = (summary: PolicyDraftSummary | PolicyJournal | BackgroundSummary) => {
      const localChoice = 'key' in summary ? summary : locals.find(j => j.draft_id === summary.id);
      const id = 'key' in summary ? summary.draft_id : summary.id;
      if (seen.has(id)) return;
      seen.add(id);
      const name = 'key' in summary ? summary.policy.name : summary.name;
      list.append(
        button(
          `${name} · ${localChoice && localChoice.generation !== localChoice.savedGeneration ? 'local recovery' : 'library draft'} · ${when(summary.updated_at)}`,
          async () => {
            const chosen = ++selection;
            const local =
              localChoice && 'entry_count' in localChoice
                ? await backgroundJournal(localChoice.key)
                : localChoice;
            const retained = local ?? (await api<PolicyDraft>(`/policy-drafts/${id}`));
            if (!modal.isConnected || chosen !== selection) return;
            preview.replaceChildren();
            this.previewPolicy(preview, retained.policy);
            if (local?.pendingApply || local?.legacyApply)
              preview.prepend(
                el(
                  'p',
                  'finding',
                  'Recovery finishes the pending apply, then restores later changes as a draft.'
                )
              );
            preview.append(
              button(
                'Copy draft into this window',
                async () => {
                  await this.draft?.flush();
                  const policy = structuredClone(retained.policy);
                  let copied: PolicyDraft | undefined;
                  if (local?.pendingApply) {
                    const result = await api<{policy: Policy}>(
                      `/policy-drafts/${id}/apply`,
                      'POST',
                      {client_id: local.client_id, expected_sequence: local.pendingApply.sequence},
                      local.pendingApply.id
                    );
                    policy.revision = result.policy.revision;
                  } else if (local?.legacyApply) {
                    const result = await api<{policy: Policy}>(
                      `/policies/${policy.policy_id}`,
                      'PUT',
                      JSON.parse(local.legacyApply.payload),
                      local.legacyApply.identity
                    );
                    policy.revision = result.policy.revision;
                  } else if (!local)
                    copied = await api<PolicyDraft>(`/policy-drafts/${id}/copy`, 'POST', {
                      client_id: clientId,
                      expected_sequence: (retained as PolicyDraft).sequence,
                      project_id: this.projectId,
                      translation_edition_id: this.edition.translation_edition_id
                    });
                  const journal: PolicyJournal | undefined = copied
                    ? {
                        key: `${this.library}:${copied.draft_id}`,
                        library: this.library,
                        draft_id: copied.draft_id,
                        client_id: clientId,
                        project_id: copied.project_id,
                        translation_edition_id: copied.translation_edition_id,
                        sequence: copied.sequence,
                        policy: copied.policy,
                        generation: 0,
                        savedGeneration: 0,
                        updated_at: copied.updated_at
                      }
                    : undefined;
                  const session = new PolicyDraftSession(
                    this.library,
                    this.projectId,
                    this.edition.translation_edition_id,
                    copied?.policy ?? policy,
                    journal
                  );
                  if (local?.history) session.journal.history = structuredClone(local.history);
                  if (copied) await session.retain();
                  else {
                    session.changed();
                    await session.flush();
                  }
                  if (!this.root.isConnected || !modal.isConnected) return;
                  if (this.host && !(await this.land(session))) {
                    modal.close();
                    return;
                  }
                  this.choice = session.policy.policy_id;
                  await this.edit(undefined, session);
                  modal.close();
                },
                'primary'
              )
            );
          },
          'quiet'
        )
      );
    };
    const page = async (before = 0) => {
      const result = await api<{items: PolicyDraftSummary[]; next_before: number | null}>(
        `/editions/${this.edition.translation_edition_id}/policy-drafts?before=${before}`
      );
      for (const item of result.items) show(item);
      if (result.next_before !== null)
        list.append(
          button(
            'Older unsaved changes',
            async event => {
              await page(result.next_before!);
              (event.currentTarget as HTMLElement).remove();
            },
            'quiet'
          )
        );
    };
    const localPage = async (before = '') => {
      const result = await backgroundSummaries(this.library, before);
      for (const item of result.items)
        if (
          item.policy.scope === 'global' ||
          (item.project_id === this.projectId &&
            (item.policy.scope === 'project' || item.policy.scope_id === this.edition.translation_edition_id))
        )
          show(item);
      if (result.next)
        list.append(
          button(
            'Older local recovery drafts',
            async event => {
              await localPage(result.next!);
              (event.currentTarget as HTMLElement).remove();
            },
            'quiet'
          )
        );
    };
    for (const item of locals) show(item);
    await localPage();
    await page();
    if (!seen.size) list.append(el('p', 'muted', 'No unsaved changes.'));
  }
  private async compare() {
    if (!this.draft) throw new Error('Make a change before comparing.');
    const editing = this.draft;
    const preview = await editing.compare();
    if (!this.root.isConnected || this.draft !== editing) return;
    const modal = dialog('Compare changes', true);
    modal.append(
      el(
        'p',
        'muted',
        `Saved revision ${preview.current_revision}. Non-conflicting changes are merged. Resolve each conflict before applying the draft.`
      )
    );
    const choices: Record<string, string> = {};
    const list = el('div'),
      combinedContent = el('div');
    let page = 0;
    const renderCombined = () => {
      const candidate = structuredClone(preview.candidate);
      for (const c of preview.conflicts) {
        const chosen = choices[c.conflict_id];
        if (!chosen) continue;
        const value = structuredClone(chosen === 'local' ? c.local : c.current);
        if (c.path.at(-1) === '__prose__')
          applyPolicyProseChoice(candidate, c.path, value as {text: string; marks: unknown[]});
        else if (c.path[0] === 'guidelines')
          candidate.guidelines[c.path[1] as keyof Policy['guidelines']] = value as string;
        else if (c.path[0] === 'entries') {
          const index = candidate.entries.findIndex(e => e.entry_id === c.path[1]);
          if (c.path.length === 2) {
            if (index >= 0) candidate.entries.splice(index, 1);
            if (value) candidate.entries.push(value as GlossaryEntry);
          } else if (index >= 0) Object.assign(candidate.entries[index], {[c.path[2]]: value});
        } else Object.assign(candidate, {[c.path[0]]: value});
      }
      const entries = new Map(candidate.entries.map(e => [e.entry_id, e]));
      candidate.entries = preview.entry_order.flatMap(id => (entries.has(id) ? [entries.get(id)!] : []));
      combinedContent.replaceChildren();
      this.previewPolicy(combinedContent, candidate);
    };
    const render = () => {
      list.replaceChildren();
      for (const conflict of preview.conflicts.slice(page * 20, (page + 1) * 20)) {
        const card = el('article', 'policy-conflict'),
          label = policyConflictLabel(conflict.path, preview.candidate);
        card.append(el('h3', '', label));
        const original = el('details');
        original.append(el('summary', '', 'Original base'));
        policyValue(original, conflict.base, conflict.path.at(-1));
        card.append(original);
        const values = el('div', 'policy-conflict-values');
        for (const [title, value] of [
          ['Local draft', conflict.local],
          ['Saved version', conflict.current]
        ] as const) {
          const section = el('section');
          section.append(el('p', 'caption', title));
          policyValue(section, value, conflict.path.at(-1));
          values.append(section);
        }
        card.append(values);
        const choose = select(
          [
            {value: '', label: 'Choose a value'},
            {value: 'local', label: 'Use local draft'},
            {value: 'current', label: 'Use saved value'}
          ],
          choices[conflict.conflict_id] ?? ''
        );
        choose.onchange = () => {
          if (choose.value) choices[conflict.conflict_id] = choose.value;
          else delete choices[conflict.conflict_id];
          renderCombined();
        };
        card.append(field('Resolve ' + label, choose));
        list.append(card);
      }
      const controls = el('div', 'panel-actions');
      controls.append(
        el(
          'p',
          'muted',
          `${preview.conflicts.length} conflicting field${preview.conflicts.length === 1 ? '' : 's'}`
        )
      );
      if (preview.conflicts.length > 20) {
        const previous = button(
            'Previous conflicts',
            () => {
              page--;
              render();
            },
            'quiet'
          ),
          next = button(
            'Next conflicts',
            () => {
              page++;
              render();
            },
            'quiet'
          );
        previous.disabled = page === 0;
        next.disabled = (page + 1) * 20 >= preview.conflicts.length;
        controls.append(previous, next);
      }
      list.append(controls);
    };
    render();
    modal.append(list);
    const combined = el('details');
    combined.append(el('summary', '', 'Combined draft preview'));
    combined.append(combinedContent);
    renderCombined();
    modal.append(
      combined,
      button(
        'Use merged draft',
        async () => {
          if (this.draft !== editing) throw new Error('Return to this draft before merging it.');
          await editing.merge(preview, choices);
          if (!modal.isConnected || !this.root.isConnected || this.draft !== editing) return;
          await this.edit(undefined, editing);
          modal.close();
        },
        'primary'
      )
    );
  }
  private terms(
    value: Policy,
    change: (path: PolicyPath, after: unknown, label: string, options?: Partial<PolicyAction>) => void,
    text: (node: HTMLElement, path: PolicyPath, label: string, convert?: (text: string) => unknown) => void,
    focus?: PolicyFocus,
    container: HTMLElement = this.content
  ) {
    const view = this.termView;
    if (focus?.path[0] === 'entries' && focus.path.length > 1) {
      view.search = '';
      view.lifecycle = 'all';
      view.order = 'stored';
      const index = value.entries.findIndex(e => e.entry_id === focus.path[1]);
      if (index >= 0) {
        view.page = Math.floor(index / 50);
        view.open.add(focus.path[1]);
      }
    }
    const search = input(view.search, 'Filter terms');
    const lifecycle = select(
      [
        {value: 'all', label: 'All terms'},
        {value: 'active', label: 'Active terms'},
        {value: 'retired', label: 'Retired terms'}
      ],
      view.lifecycle
    );
    const pages = el('div', 'panel-actions');
    const order = select(
      [
        {value: 'stored', label: 'Collection order'},
        {value: 'source', label: 'Tibetan term'},
        {value: 'target', label: 'Preferred translation'}
      ],
      view.order
    );
    const entries = el('div', 'glossary-entries');
    const render = () => {
      entries.replaceChildren();
      const query = search.value.toLocaleLowerCase();
      let filtered = value.entries.filter(
        e =>
          [
            e.headword,
            e.preferred,
            e.definition,
            e.language,
            e.context,
            e.rationale,
            e.grammatical_forms ?? '',
            e.related_entries ?? '',
            e.status ?? '',
            ...e.aliases
          ].some(v => v.toLocaleLowerCase().includes(query)) &&
          (lifecycle.value === 'all' || e.active === (lifecycle.value === 'active'))
      );
      if (order.value !== 'stored')
        filtered = [...filtered].sort((a, b) =>
          (order.value === 'source' ? a.headword : a.preferred).localeCompare(
            order.value === 'source' ? b.headword : b.preferred
          )
        );
      view.page = Math.min(view.page, Math.max(0, Math.ceil(filtered.length / 50) - 1));
      const previous = button(
          'Previous terms',
          () => {
            view.page--;
            render();
          },
          'quiet'
        ),
        next = button(
          'Next terms',
          () => {
            view.page++;
            render();
          },
          'quiet'
        );
      previous.disabled = view.page === 0;
      next.disabled = (view.page + 1) * 50 >= filtered.length;
      pages.replaceChildren(
        previous,
        el(
          'span',
          'muted',
          `${filtered.length ? view.page * 50 + 1 : 0}–${Math.min(filtered.length, (view.page + 1) * 50)} of ${filtered.length} terms`
        ),
        next
      );
      for (const entry of filtered.slice(view.page * 50, (view.page + 1) * 50)) {
        const path = (key: string) => ['entries', entry.entry_id, key];
        const details = el('details', 'glossary-entry');
        details.open = !entry.headword || view.open.has(entry.entry_id);
        details.ontoggle = () => {
          if (details.isConnected) {
            if (details.open) view.open.add(entry.entry_id);
            else view.open.delete(entry.entry_id);
          }
        };
        const summary = el('summary');
        const source = el('span', 'tibetan', entry.headword || 'New term');
        const target = el('span', '', entry.preferred);
        summary.append(source, target);
        details.append(summary);
        for (const [key, label] of [
          ['headword', 'Tibetan term'],
          ['preferred', 'Preferred translation'],
          ['language', 'Target language'],
          ['definition', 'Definition'],
          ['context', 'Usage context'],
          ['rationale', 'Rationale'],
          ['phonetic', 'Phonetic exception']
        ] as const) {
          const control = ['definition', 'context', 'rationale'].includes(key)
            ? policyProse(entry[key], '', entry.prose_marks?.[key as 'definition' | 'context' | 'rationale'])
            : input(entry[key]);
          if (key === 'headword') control.classList.add('tibetan');
          text(control, path(key), label);
          control.addEventListener('input', () => {
            source.textContent = entry.headword || 'New term';
            target.textContent = entry.preferred;
          });
          control.addEventListener('compositionend', () => {
            source.textContent = entry.headword || 'New term';
            target.textContent = entry.preferred;
          });
          details.append(field(label, control));
        }
        for (const [key, label] of [
          ['aliases', 'Aliases'],
          ['allowed', 'Allowed renderings'],
          ['discouraged', 'Discouraged renderings']
        ] as const) {
          const control = input(entry[key].join('; '));
          text(control, path(key), label, content =>
            content
              .split(';')
              .map(v => v.trim())
              .filter(Boolean)
          );
          details.append(field(label, control, 'Separate alternatives with semicolons.'));
        }
        const mandatory = input();
        mandatory.type = 'checkbox';
        mandatory.checked = entry.mandatory;
        mandatory.dataset.policyField = JSON.stringify(path('mandatory'));
        mandatory.onchange = () =>
          change(path('mandatory'), mandatory.checked, 'Mandatory rendering', {
            beforeFocus: {path: path('mandatory')},
            afterFocus: {path: path('mandatory')}
          });
        details.append(field('Mandatory rendering', mandatory));
        const refs = el('div');
        const renderRefs = () => {
          refs.replaceChildren();
          for (const [index, reference] of entry.references.entries()) {
            const group = el('div', 'control-group');
            for (const [key, label] of [
              ['title', 'Reference title'],
              ['author', 'Reference author'],
              ['url', 'Reference URL'],
              ['locator', 'Reference locator'],
              ['passage', 'Referenced passage']
            ] as const) {
              const control =
                key === 'passage'
                  ? policyProse(reference[key], '', reference.passage_marks)
                  : input(reference[key]);
              text(control, [...path('references'), String(index), key], label);
              group.append(field(label, control));
            }
            group.append(
              button(
                'Remove reference',
                () => {
                  change(
                    path('references'),
                    entry.references.filter((_, i) => i !== index),
                    'Remove reference',
                    {
                      beforeFocus: {path: [...path('references'), String(index), 'title']},
                      afterFocus: {path: path('references')}
                    }
                  );
                  renderRefs();
                },
                'quiet'
              )
            );
            refs.append(group);
          }
        };
        renderRefs();
        const addReference = button(
          'Add reference',
          () => {
            const index = entry.references.length;
            change(
              path('references'),
              [...entry.references, {title: '', author: '', url: '', locator: '', passage: ''}],
              'Add reference',
              {
                beforeFocus: {path: path('references')},
                afterFocus: {path: [...path('references'), String(index), 'title']}
              }
            );
            renderRefs();
            restorePolicyFocus(this.content, {path: [...path('references'), String(index), 'title']});
          },
          'quiet'
        );
        addReference.dataset.policyField = JSON.stringify(path('references'));
        const active = button(
          entry.active ? 'Retire term' : 'Reactivate term',
          () => {
            change(path('active'), !entry.active, entry.active ? 'Retire term' : 'Reactivate term', {
              beforeFocus: {path: path('active')},
              afterFocus: {path: path('active')}
            });
            render();
          },
          'quiet'
        );
        active.dataset.policyField = JSON.stringify(path('active'));
        details.append(refs, addReference, active);
        entries.append(details);
      }
    };
    search.oninput = () => {
      view.search = search.value;
      view.page = 0;
      render();
    };
    lifecycle.onchange = () => {
      view.lifecycle = lifecycle.value;
      view.page = 0;
      render();
    };
    order.onchange = () => {
      view.order = order.value;
      view.page = 0;
      render();
    };
    const add = button(
      '+ Add term',
      () => {
        const entry: GlossaryEntry = {
          entry_id: operation(),
          headword: '',
          preferred: '',
          language: this.edition.target_language,
          aliases: [],
          allowed: [],
          discouraged: [],
          definition: '',
          context: '',
          rationale: '',
          references: [],
          phonetic: '',
          mandatory: true,
          active: true
        };
        change(['entries', entry.entry_id], entry, 'Add term', {
          beforeFocus: {path: ['entries']},
          afterFocus: {path: ['entries', entry.entry_id, 'headword']}
        });
        search.value = view.search = '';
        lifecycle.value = view.lifecycle = 'all';
        order.value = view.order = 'stored';
        view.page = Math.floor((value.entries.length - 1) / 50);
        render();
        restorePolicyFocus(this.content, {path: ['entries', entry.entry_id, 'headword']});
      },
      'quiet'
    );
    add.dataset.policyField = JSON.stringify(['entries']);
    container.append(
      field('Filter terms', search),
      field('Term status', lifecycle),
      field('Sort terms', order),
      pages,
      entries,
      add
    );
    render();
  }
  private async history(policy: Policy) {
    const modal = dialog('Collection revision history', true);
    const list = el('div', 'policy-history');
    const preview = el('div');
    modal.append(el('p', 'muted', 'Restore as a new revision.'), list, preview);
    let selectionSequence = 0;
    const page = async (before = 0) => {
      const result = await api<History>(`/policies/${policy.policy_id}/history?before=${before}`);
      for (const item of result.items)
        list.append(
          button(
            `Revision ${item.revision} · ${item.name} · ${item.entry_count} terms`,
            async () => {
              const sequence = ++selectionSequence;
              const historical = await api<{policy: Policy}>(
                `/policies/${policy.policy_id}/revisions/${item.revision}`
              );
              if (!modal.isConnected || sequence !== selectionSequence) return;
              preview.replaceChildren();
              const comparison = el('div', 'policy-comparison');
              for (const [title, value] of [
                [`Opened revision ${policy.revision}`, policy],
                [`Revision ${item.revision}`, historical.policy]
              ] as const) {
                const side = el('section');
                side.append(el('h3', '', title));
                this.previewPolicy(side, value);
                comparison.append(side);
              }
              preview.append(comparison);
              const restoreOperation = operation();
              if (item.revision !== policy.revision)
                preview.append(
                  button(
                    'Restore as new revision',
                    async () => {
                      if (
                        this.dirty ||
                        this.current?.policy_id !== policy.policy_id ||
                        this.current.revision !== policy.revision
                      )
                        throw new Error('Apply or discard the draft before restoring a revision.');
                      const result = await api<{policy: Policy}>(
                        `/policies/${policy.policy_id}/restore`,
                        'POST',
                        {revision: item.revision, expected_revision: policy.revision},
                        restoreOperation
                      );
                      await this.acceptSaved(result.policy, null);
                      modal.close();
                      notify(`Restored revision ${item.revision} as revision ${result.policy.revision}.`);
                    },
                    'primary'
                  )
                );
            },
            'quiet'
          )
        );
      if (result.next_before !== null) {
        const more = button(
          'Older revisions',
          async () => {
            await page(result.next_before!);
            more.remove();
          },
          'quiet'
        );
        list.append(more);
      }
    };
    await page();
  }
}
