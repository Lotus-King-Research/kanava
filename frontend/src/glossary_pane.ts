import {recoveryStorage} from './account';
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
  operation,
  report,
  select
} from './client';
import {motion} from './motion';
import {iconButton} from './navigation_icons';
import {PairDisclosure} from './surface_motion';
import {bindFormRecovery, settleFormRecovery} from './form_recovery';
import {dictionaryEntry} from './dictionaries';
import {glossaryColumns} from './glossary_data';
import {exportCollection} from './policy_extras';
import {importPolicies} from './policy_imports';
import {policyJournals, flushPolicies, beginPolicyComposition, endPolicyComposition} from './policy_drafts';
import {
  collectionUsage,
  policyChoiceKey,
  sharedCollections,
  windowPolicyDraft,
  type PolicyHost,
  type PolicyPane
} from './policies';
import type {DictionaryEntry, Edition, Policy} from './types';

type Collection = {
  id: string;
  name: string;
  kind: 'glossary' | 'padma';
  editable: boolean;
  active: boolean;
  count: number | null;
  incomplete?: number;
  scope?: string;
  scope_id?: string | null;
  revision?: number;
  in_use?: boolean;
  installed?: boolean;
  catalog_id?: string;
};
type Overview = {
  collections: Collection[];
  selected_id: string | null;
  selection_version: number;
  legacy_selection: boolean;
};
/** A target language's name in the interface (English for en, French for fr), or its code when it has none. */
const languageName = (code: string) => {
  try {
    return new Intl.DisplayNames(['en'], {type: 'language'}).of(code) ?? code;
  } catch {
    return code;
  }
};
type Match = {
  kind: 'glossary' | 'padma';
  collection_id: string;
  collection_name: string;
  entry_id: string;
  row?: number;
  cells?: string[];
  editable: boolean;
} & Partial<DictionaryEntry>;
type Results = {
  entries: Match[];
  total: number;
  next_offset: number | null;
  unavailable: {id: string; name: string; state: string}[];
};
type Quick = {
  cells: string[];
  attempt?: {
    operation_id: string;
    client_id: string;
    language: string;
    patches: {entry_id: string; before: null; after: string[]; after_id: null}[];
  };
};
interface Actions {
  table: (id: string, entry?: string) => Promise<void>;
  settings: (root: HTMLElement, host: PolicyHost) => Promise<PolicyPane>;
  dictionaries: () => Promise<void>;
  shared?: boolean;
}
type Tools = Record<'duplicate' | 'import' | 'export' | 'usage' | 'history' | 'recover', HTMLButtonElement>;

export class GlossaryPane {
  private data!: Overview;
  private collection = '';
  private query = '';
  private across = false;
  private ticket = 0;
  private timer = 0;
  // Reads of the collections and changes of the project's glossary made here, in order; dataSequence is the one `data` holds
  // and drawn the one the pane last showed.
  private overviewSequence = 0;
  private dataSequence = 0;
  private drawn = 0;
  private redraw = false;
  // Whether `data` came from a read, rather than a change of the project's glossary patched onto an earlier one.
  private dataRead = true;
  private content = el('div', 'glossary-content');
  private help = el('section', 'glossary-help');
  private results = el('div', 'glossary-results');
  private resultStatus = el('p', 'muted glossary-search-status');
  // One editor: the menu chooses the collection, and every action and setting below acts on it. Advanced is built once,
  // so it stays open, and keeps its place, while the collection or its word count changes above it.
  private settingsRoot = el('div', 'glossary-settings-editor');
  private settingsPane: PolicyPane | null = null;
  private settingsFlight: Promise<PolicyPane> | null = null;
  private advancedBox: HTMLElement | null = null;
  private advancedToggle: HTMLButtonElement | null = null;
  private tools!: Tools;
  private settings!: HTMLDetailsElement;
  private sharedDetails!: HTMLDetailsElement;
  private readonly host: PolicyHost = (() => {
    const pane = this;
    let termsOpen = false;
    return {
      get collection() {
        return pane.collection;
      },
      get termsOpen() {
        return termsOpen;
      },
      set termsOpen(open: boolean) {
        termsOpen = open;
      },
      show: (id: string) => pane.show(id),
      saved: () => pane.reread()
    };
  })();
  private advanced!: PairDisclosure;
  private quickBusy = false;
  private changingCollection = false;
  private quickState: (() => void) | null = null;
  private helpSequence = 0;
  private helpScroll = 0;
  private helpOpen = false;
  constructor(
    private root: HTMLElement,
    private projectId: string,
    private edition: Edition,
    private library: string,
    private actions: Actions
  ) {}
  private get endpoint() {
    return `/projects/${this.projectId}/glossary`;
  }
  /** A shared project's table names that project: an owned project may use the same policy ID. */
  private table(id: string) {
    return (
      `/policies/${id}/table` +
      (this.actions.shared ? `?project_id=${encodeURIComponent(this.projectId)}` : '')
    );
  }
  private get current() {
    return this.data.collections.find(c => c.id === this.collection);
  }
  private get quickKey() {
    return `kanava-glossary-quick:${this.library}:${clientId}:${this.collection}`;
  }
  async mount() {
    this.root.classList.add('glossary-pane');
    this.root.addEventListener('glossary:help', () => void this.toggleHelp());
    // The collections stay current on their own (C5): coming back to this window after it was hidden reads them
    // again, unless you are working in the pane: a quick entry under way, or Collection settings, which keep their own draft.
    const returned = () => {
      if (!this.root.isConnected) {
        document.removeEventListener('visibilitychange', returned);
        return;
      }
      if (
        document.visibilityState !== 'visible' ||
        this.settingsPane ||
        this.settingsFlight ||
        this.root.closest('[hidden]') ||
        this.root.contains(document.activeElement) ||
        this.quickBusy ||
        recoveryStorage.getItem(this.quickKey)
      )
        return;
      void this.refresh().catch(() => {});
    };
    document.addEventListener('visibilitychange', returned);
    this.data = await api<Overview>(`${this.endpoint}?edition_id=${this.edition.translation_edition_id}`);
    if (!this.root.isConnected) return;
    this.collection =
      this.data.selected_id ?? this.data.collections.find(c => c.editable && c.active)?.id ?? '';
    this.root.replaceChildren(this.content, this.help);
    this.help.hidden = true;
    this.helpText();
    this.render();
    if (this.actions.shared) return;
    const [drafts, locals] = await Promise.all([
      api<{items: {id: string; name: string; policy_id: string}[]; next_before: number | null}>(
        `/editions/${this.edition.translation_edition_id}/policy-drafts`
      ),
      policyJournals(this.library)
    ]);
    if (!this.root.isConnected) return;
    const ids = new Set(drafts.items.map(d => d.id));
    for (const local of locals)
      if (local.policy.scope === 'global' || local.project_id === this.projectId) ids.add(local.draft_id);
    if (ids.size) {
      const recover = button(
        `${ids.size}${drafts.next_before ? '+' : ''} unfinished ${ids.size === 1 ? 'draft' : 'drafts'} · Review and recover`,
        () => this.recover(),
        'quiet glossary-recovery-link'
      );
      recover.dataset.recovery = 'true';
      this.content.prepend(recover);
    }
  }
  private section(label: string, actions: HTMLElement[] = []) {
    const node = el('section', 'glossary-section pane-section'),
      heading = el('div', 'glossary-section-heading pane-section-header');
    heading.append(el('h3', 'pane-section-label', label));
    const tools = el('div', 'glossary-tools');
    tools.role = 'group';
    tools.setAttribute('aria-label', label + ' actions');
    tools.append(...actions);
    heading.append(tools);
    node.append(heading);
    return node;
  }
  private disclosure(label: string, body: HTMLElement) {
    const box = el('div', 'glossary-disclosure'),
      toggle = button(
        label,
        () => {
          const open = !panel.open;
          toggle.setAttribute('aria-expanded', String(open));
          return panel.set(open);
        },
        'quiet disclosure-toggle glossary-disclosure-toggle'
      );
    const panel = new PairDisclosure('glossary-details-' + operation());
    toggle.setAttribute('aria-label', label);
    toggle.setAttribute('aria-expanded', 'false');
    toggle.setAttribute('aria-controls', panel.node.id);
    panel.content.append(body);
    box.append(toggle, panel.node);
    return {box, panel, toggle};
  }
  private render() {
    // While a collection choice is under way the pane is not drawn again: a redraw would bring back an enabled menu on the
    // earlier collection. The choice draws it once it ends, with the newest collections.
    if (this.changingCollection) {
      this.redraw = true;
      return;
    }
    this.redraw = false;
    this.drawn = this.dataSequence;
    // The recovery link and Advanced keep their place; the collection's own sections are drawn again above Advanced.
    const keep: (Element | null)[] = [this.content.querySelector('[data-recovery]'), this.advancedBox];
    for (const child of [...this.content.children]) if (!keep.includes(child)) child.remove();
    // Named, as Guidelines names it: a bare + said nothing about what it adds.
    const create = button('New collection', () => this.create(), 'quiet');
    const manage = this.section('Collection', [create]);
    const menu = select([], this.collection);
    menu.setAttribute('aria-label', 'Glossary collection');
    for (const [kind, label] of [
      ['glossary', 'Glossary collections'],
      ['padma', 'Padma reference collections']
    ] as const) {
      const group = el('optgroup');
      group.label = label;
      // A retired collection this project edits stays choosable, for its terms and settings; it is never put in use.
      for (const c of this.data.collections.filter(c => c.kind === kind)) {
        const option = el(
          'option',
          '',
          c.name +
            (c.active ? '' : ' · retired') +
            (c.kind === 'padma' ? ' · reference' + (c.installed ? '' : ' · not installed') : '')
        );
        option.value = c.id;
        option.disabled = !c.active && !c.editable;
        group.append(option);
      }
      menu.append(group);
    }
    if (!this.collection) {
      const placeholder = el('option', '', 'Choose a collection');
      placeholder.value = '';
      menu.prepend(placeholder);
    }
    menu.value = this.collection;
    menu.onchange = () =>
      void (async () => {
        const chosen = this.data.collections.find(c => c.id === menu.value);
        if (!chosen) return;
        menu.disabled = true;
        this.changingCollection = true;
        const controls = [
            ...this.content.querySelectorAll<
              HTMLButtonElement | HTMLInputElement | HTMLTextAreaElement | HTMLSelectElement
            >('button,input,textarea,select')
          ].filter(control => control !== menu && !control.closest('.glossary-search-row')),
          disabled = controls.map(control => control.disabled);
        controls.forEach(control => (control.disabled = true));
        let shown: string | null = null;
        try {
          await flushPolicies();
          if (chosen.kind === 'glossary' && chosen.editable && chosen.active && chosen.scope !== 'edition') {
            this.selected(
              await api<{selected_id: string; selection_version: number}>(this.endpoint, 'PUT', {
                expected_version: this.data.selection_version,
                collection_id: chosen.id
              })
            );
            // What is in use follows the new choice, so the collections are read again; the choice stands if that read fails.
            try {
              await this.overview();
            } catch (error) {
              report(error);
            }
          }
          shown = chosen.id;
        } catch (error) {
          report(error);
        } finally {
          this.changingCollection = false;
          menu.disabled = false;
          controls.forEach((control, index) => (control.disabled = disabled[index]));
          if (this.root.isConnected) {
            if (shown !== null) this.use(shown);
            else if (this.redraw) this.render();
            else menu.value = this.collection;
            this.syncAdvanced();
            this.quickState?.();
          }
        }
      })();
    manage.append(menu);
    const current = this.current;
    // With no collection shown, the state line becomes the empty state, with the one action that starts it.
    // One New collection in view (cohesion C11): the empty state's, while it shows.
    if (current) manage.append(this.stateLine());
    else {
      create.hidden = true;
      manage.append(
        emptyState(
          this.data.collections.length
            ? 'Choose a collection above, or create a new one.'
            : 'No glossary collection yet. Create one to start adding terms.',
          button('New collection', () => this.create())
        )
      );
    }
    if (current?.kind === 'glossary' && current.editable) {
      const table = iconButton('table', 'Edit collection', () => this.openTable(current.id));
      table.classList.add('glossary-edit-collection');
      table.setAttribute('aria-pressed', 'false');
      table.append(el('span', '', 'Edit collection'));
      const open = el('div', 'glossary-table-launch');
      open.append(table, el('small', 'muted', 'All eight columns · autosaved'));
      manage.append(open);
      if (current.incomplete)
        manage.append(
          button(
            `${current.incomplete} unfinished rows · Continue in table`,
            () => this.openTable(current.id),
            'quiet glossary-recovery-link'
          )
        );
    } else if (current?.kind === 'padma') {
      const references = el('div', 'glossary-tools');
      references.role = 'group';
      references.setAttribute('aria-label', 'Reference collection actions');
      if (!current.installed) {
        const download = iconButton('download', 'Install ' + current.name, async () => {
          download.disabled = true;
          try {
            await api('/dictionaries/install', 'POST', {
              catalog_id: current.catalog_id,
              labels: [current.id.slice(6)]
            });
            await this.actions.dictionaries();
          } finally {
            download.disabled = false;
          }
        });
        references.append(download, el('span', 'muted', 'Install for lookup'));
      }
      references.append(
        iconButton('research', 'Manage Padma reference collections', this.actions.dictionaries)
      );
      manage.append(
        references,
        el(
          'p',
          'muted glossary-reference-note',
          `Active glossary · ${this.data.collections.find(c => c.id === this.data.selected_id)?.name ?? 'None'}. Copy terms to the glossary to use them in translation.`
        )
      );
    }
    this.quickState = null;
    this.add(manage);
    if (current?.kind === 'glossary' && current.editable && current.active) this.quickEntry();
    this.searchSection();
    if (!this.actions.shared) this.advancedSection();
    if (current) void this.search().catch(report);
  }
  /** A section goes above Advanced, which keeps its place. */
  private add(node: HTMLElement) {
    this.content.insertBefore(node, this.advancedBox?.parentNode === this.content ? this.advancedBox : null);
  }
  private get editable() {
    const current = this.current;
    return current?.kind === 'glossary' && current.editable;
  }
  /** What the collection is to this project. One shown without being chosen (an import, a recovered draft) offers its use. */
  private stateLine() {
    const current = this.current,
      line = el('p', 'glossary-collection-state muted', this.stateText());
    if (
      current?.kind === 'glossary' &&
      current.editable &&
      current.active &&
      current.scope !== 'edition' &&
      !current.in_use &&
      !this.actions.shared
    )
      line.append(
        ' · ',
        button('Use for this project', () => this.useForProject(current), 'quiet glossary-use')
      );
    return line;
  }
  private stateText() {
    const current = this.current;
    if (!current) return 'Create a collection to start.';
    if (current.kind === 'padma')
      return 'Padma reference · read-only' + (current.installed ? '' : ' · not installed');
    if (!current.editable)
      return this.actions.shared ? 'Shared collection · read-only' : 'From another project · browse or copy';
    const words = (current.count ?? 0) + (current.count === 1 ? ' word' : ' words');
    if (!current.active)
      return 'Retired · ' + words + ' · not used in translation. Collection settings can reactivate it.';
    if (current.scope === 'edition') return 'Collection for this translation edition · ' + words;
    return (
      (current.in_use ? 'In use for this project · ' : 'Not in use for this project · ') +
      words +
      (current.active ? '' : ' · retired')
    );
  }
  private async useForProject(chosen: Collection) {
    await flushPolicies();
    this.selected(
      await api<{selected_id: string; selection_version: number}>(this.endpoint, 'PUT', {
        expected_version: this.data.selection_version,
        collection_id: chosen.id
      })
    );
    // The state line follows the new use at once. Collection settings show what applies to this edition and its
    // conflicts, so they are drawn again for it, even when reading the collections again fails.
    this.content.querySelector('.glossary-collection-state')?.replaceWith(this.stateLine());
    this.dropSettings();
    await this.redrawSettings(this.reread());
  }
  /** Collection settings drawn again, when open, once `reading` has settled, whether or not it succeeded. Their own
   * failure is reported apart, so it never hides that of the reading. */
  private async redrawSettings(reading: Promise<unknown>) {
    try {
      await reading;
    } finally {
      if (this.root.isConnected && this.settings?.open && this.editable)
        await this.ensureSettings().catch(report);
    }
  }
  /** The project's glossary changed here: a read of the collections started before is out of date, and the chosen
   * collection is the one in use until they are read again. */
  private selected(result: {selected_id: string; selection_version: number}) {
    this.dataSequence = ++this.overviewSequence;
    this.dataRead = false;
    Object.assign(this.data, result);
    for (const c of this.data.collections)
      if (c.kind === 'glossary' && c.scope !== 'edition') c.in_use = c.active && c.id === result.selected_id;
  }
  /** Reads the collections again. They are kept unless newer ones already are, from a read started later or a change of
   * the project's glossary made since: an older read never brings back an earlier choice. Either way the caller goes on
   * with the newest collections, so what it set out to show (an import, a new collection) is still shown. */
  private async overview() {
    const sequence = ++this.overviewSequence,
      data = await api<Overview>(`${this.endpoint}?edition_id=${this.edition.translation_edition_id}`);
    if (sequence <= this.dataSequence || !this.root.isConnected) return false;
    this.data = data;
    this.dataSequence = sequence;
    this.dataRead = true;
    return true;
  }
  /** The collections read again, and once more when a change of the project's glossary made meanwhile dropped that read:
   * the collections kept are then only patched for that change, and may predate what the caller made (a new collection,
   * an import, words added to one). A read started after the change brings it in. */
  private async latest() {
    if (!(await this.overview()) && !this.dataRead) await this.overview();
  }
  /** Shows a collection. Collection settings follow it, drawn again for it when they are open. */
  private use(id: string) {
    if (id !== this.collection) {
      this.collection = id;
      this.dropSettings();
    }
    this.ticket++;
    this.render();
    if (this.settings?.open && this.editable) void this.ensureSettings().catch(report);
  }
  /** The collections read again (a revision saved in Collection settings, a change of use); the same collection stays.
   * A read overtaken by one already drawn draws nothing again, so it never interrupts what is being typed meanwhile. */
  private async reread() {
    await this.overview();
    if (!this.root.isConnected || this.drawn === this.dataSequence) return;
    this.ticket++;
    this.render();
  }
  /** Shows another collection without choosing it for the project: where a draft recovered into Collection settings, or
   * undo from Guidelines, belongs. False when the Glossary cannot show it. */
  private async show(id: string) {
    if (id === this.collection) return true;
    if (!this.data.collections.some(c => c.id === id)) await this.overview();
    const target = this.data.collections.find(c => c.id === id);
    if (!this.root.isConnected || target?.kind !== 'glossary' || !target.editable) return false;
    await flushPolicies();
    await this.openSettings();
    this.use(id);
    return true;
  }
  /** Edit collection, and a word's row. The table edits the saved collection, so it waits for a draft of that collection in
   * Collection settings to be applied or discarded there: opening a table never applies one. */
  private async openTable(id: string, entry?: string) {
    if (await this.pendingDraft(id)) {
      if (id === this.collection || !(await this.show(id))) await this.openSettings();
      throw new Error(
        'Apply or discard the draft in Collection settings before editing the collection table.'
      );
    }
    await this.actions.table(id, entry);
  }
  /** Whether a draft of the collection waits in Collection settings: the one they hold, or, before they are drawn for
   * it, this window's draft, which they continue when they open (after a reload, say). */
  private async pendingDraft(id: string) {
    if (this.settingsPane && id === this.collection) return this.settingsPane.pendingFor(id);
    const key = policyChoiceKey(this.library, this.projectId, this.edition.translation_edition_id);
    let paired = false;
    try {
      paired = recoveryStorage.getItem(key) === id;
    } catch {
      /* Unpaired: this window's latest draft of it. */
    }
    return !!(await windowPolicyDraft(this.library, key, id, paired));
  }
  private quickEntry() {
    let quick: Quick = {cells: Array(8).fill('')};
    try {
      quick = JSON.parse(recoveryStorage.getItem(this.quickKey) ?? 'null') ?? quick;
    } catch {
      /* Preserve unreadable recovery outside this form. */
    }
    if (!Array.isArray(quick.cells) || quick.cells.length !== 8) quick = {cells: Array(8).fill('')};
    const key = this.quickKey,
      collection = this.collection,
      section = this.section('Add a word'),
      form = el('form', 'glossary-quick-form'),
      note = el('p', 'muted glossary-quick-status');
    const controls: (HTMLInputElement | HTMLTextAreaElement)[] = [];
    let composing = false;
    // The word is added in the edition's own target language, as the full table adds it.
    const language = this.edition.target_language,
      target = languageName(language);
    const retain = () => {
      try {
        recoveryStorage.setItem(key, JSON.stringify(quick));
      } catch {
        note.textContent = 'This word cannot be kept in browser recovery. Add it before leaving.';
      }
    };
    const add = iconButton('plus', 'Add word', () => submit());
    add.classList.add('glossary-add-word');
    const state = () => {
      add.disabled =
        this.quickBusy ||
        this.changingCollection ||
        composing ||
        (!quick.attempt && (!quick.cells[0].trim() || !quick.cells[1].trim()));
    };
    this.quickState = state;
    bindFormRecovery<Quick>(form, key, ({value, message}) => {
      quick = structuredClone(value);
      if (composing) quick.cells = controls.map(c => c.value);
      else
        controls.forEach((c, i) => {
          if (c.value !== quick.cells[i]) c.value = quick.cells[i];
        });
      note.textContent = message;
      state();
    });
    for (let i = 0; i < 8; i++) {
      const control =
        i < 2 ? input(quick.cells[i], i === 0 ? 'བོད་ཡིག' : `${target} rendering`) : el('textarea');
      control.value = quick.cells[i];
      controls.push(control);
      if (i === 0) control.lang = 'bo';
      else if (i === 1) control.lang = language;
      control.setAttribute('aria-label', i === 1 ? target : glossaryColumns[i]);
      control.addEventListener('compositionstart', () => {
        composing = true;
        beginPolicyComposition(control);
        state();
      });
      control.addEventListener('compositionend', () => {
        composing = false;
        quick.cells[i] = control.value;
        retain();
        endPolicyComposition(control);
        state();
      });
      control.addEventListener('input', () => {
        if (!composing) {
          quick.cells[i] = control.value;
          retain();
          note.textContent = quick.attempt
            ? 'An earlier addition needs confirmation. Retry Add word.'
            : quick.cells.some(v => v)
              ? 'Press Enter or + to add this word.'
              : '';
          state();
        }
      });
    }
    const fields = el('div', 'glossary-quick-fields');
    fields.append(field('Tibetan', controls[0]), field(target, controls[1]), add);
    const extra = el('div', 'glossary-extra-fields');
    for (let i = 2; i < 8; i++) extra.append(field(glossaryColumns[i], controls[i]));
    const details = this.disclosure('More word details', extra);
    form.append(fields, details.box, note);
    section.append(form);
    this.add(section);
    const submit = async () => {
      if (
        this.quickBusy ||
        this.changingCollection ||
        composing ||
        (!quick.attempt && (!quick.cells[0].trim() || !quick.cells[1].trim()))
      )
        return;
      this.quickBusy = true;
      state();
      note.textContent = 'Adding word…';
      quick.attempt ??= {
        operation_id: operation(),
        client_id: clientId,
        language,
        patches: [{entry_id: operation(), before: null, after: [...quick.cells], after_id: null}]
      };
      retain();
      const attempted = quick.attempt;
      try {
        const result = await api<{rows: unknown[]}>(
          this.table(collection),
          'PATCH',
          attempted,
          attempted.operation_id
        );
        settleFormRecovery<Quick>(
          key,
          q => q.attempt?.operation_id === attempted.operation_id,
          q => {
            const next = structuredClone(q);
            if (JSON.stringify(next.cells) === JSON.stringify(attempted.patches[0].after))
              next.cells = Array(8).fill('');
            delete next.attempt;
            return next;
          },
          'Word added · saved'
        );
        if (this.current?.id === collection) {
          this.current.count = result.rows.length;
          this.content.querySelector('.glossary-collection-state')?.replaceWith(this.stateLine());
        }
        if (form.isConnected) {
          controls[0].focus({preventScroll: true});
          await this.search();
        }
      } catch (error) {
        if (
          error instanceof ApiError &&
          error.status >= 400 &&
          error.status < 500 &&
          ![408, 409, 429].includes(error.status)
        ) {
          settleFormRecovery<Quick>(
            key,
            q => q.attempt?.operation_id === attempted.operation_id,
            q => {
              const next = structuredClone(q);
              delete next.attempt;
              return next;
            },
            'Word not added. Check the fields and try again.'
          );
        } else note.textContent = 'Addition unconfirmed. Retry Add word without creating a duplicate.';
        report(error);
      } finally {
        this.quickBusy = false;
        state();
        this.quickState?.();
      }
    };
    form.onsubmit = event => {
      event.preventDefault();
      void submit();
    };
    form.onkeydown = event => {
      if (
        event.key === 'Enter' &&
        !event.ctrlKey &&
        !event.metaKey &&
        !event.altKey &&
        !(event.target instanceof HTMLTextAreaElement)
      ) {
        event.preventDefault();
        if (!event.isComposing && !composing) {
          if (event.target === controls[0] && !quick.cells[1].trim()) controls[1].focus();
          else void submit();
        }
      }
    };
    if (quick.attempt) note.textContent = 'An earlier addition needs confirmation. Retry Add word.';
    state();
  }
  private searchSection() {
    const section = this.section('Find a word'),
      row = el('div', 'glossary-search-row');
    const query = input(this.query, 'Tibetan, English, or a note…');
    query.type = 'search';
    query.setAttribute('aria-label', 'Search glossary words');
    const scope = select(
      [
        {value: 'current', label: 'This collection'},
        {value: 'all', label: 'All collections'}
      ],
      this.across ? 'all' : 'current'
    );
    scope.setAttribute('aria-label', 'Search in');
    const update = () => {
      this.query = query.value;
      this.across = scope.value === 'all';
      clearTimeout(this.timer);
      this.ticket++;
      this.results.inert = true;
      this.timer = window.setTimeout(() => void this.search().catch(report), 180);
    };
    query.oninput = update;
    scope.onchange = update;
    query.onkeydown = event => {
      if (event.key === 'Enter' && !event.isComposing) {
        clearTimeout(this.timer);
        void this.search().catch(report);
      }
    };
    row.append(query, scope);
    this.results = el('div', 'glossary-results');
    this.resultStatus = el('p', 'muted glossary-search-status');
    this.resultStatus.role = 'status';
    section.append(row, this.resultStatus, this.results);
    this.add(section);
  }
  private async search(offset = 0) {
    const ticket = ++this.ticket,
      collection = this.across ? 'all' : this.collection,
      results = this.results,
      status = this.resultStatus;
    if (!this.across && this.current?.kind === 'glossary' && !this.current.active) {
      results.replaceChildren();
      results.inert = false;
      status.textContent =
        'Find a word searches active collections. This one’s terms are in Collection settings.';
      return;
    }
    if (!collection || (this.across && !this.query.trim())) {
      results.replaceChildren();
      results.inert = false;
      status.textContent = this.across ? 'Search glossaries and downloaded Padma references.' : '';
      return;
    }
    results.inert = true;
    status.textContent = 'Searching…';
    try {
      const page = await api<Results>(
        `${this.endpoint}/search?` +
          new URLSearchParams({
            edition_id: this.edition.translation_edition_id,
            query: this.query,
            collection,
            offset: String(offset)
          })
      );
      if (ticket !== this.ticket || !results.isConnected) return;
      results.replaceChildren();
      status.textContent = `${page.total} ${page.total === 1 ? 'word' : 'words'}${this.query ? ' found' : ''}`;
      for (const match of page.entries) {
        const card = el('article', 'glossary-word');
        card.dataset.entry = match.entry_id;
        const actions = el('div', 'glossary-tools');
        actions.role = 'group';
        actions.setAttribute('aria-label', 'Word actions');
        if (match.kind === 'glossary') {
          const title = el('div', 'glossary-word-title');
          title.append(
            el('span', 'tibetan', match.cells![0] || 'Unfinished Tibetan'),
            el('span', 'glossary-english', match.cells![1] || 'English not entered')
          );
          card.append(title, el('small', 'muted', match.collection_name));
          if (match.cells![2]) card.append(el('p', 'glossary-word-excerpt', match.cells![2]));
          if (match.editable)
            actions.append(
              iconButton('table', 'Edit word in table', () =>
                this.openTable(match.collection_id, match.entry_id)
              )
            );
        } else {
          card.append(dictionaryEntry(match as DictionaryEntry));
        }
        actions.append(
          iconButton(
            'copy',
            match.kind === 'padma' ? 'Copy to glossary draft' : 'Copy word to selected glossary',
            () => this.copyWord(match)
          )
        );
        card.append(actions);
        results.append(card);
      }
      if (!page.entries.length)
        results.append(el('p', 'muted glossary-empty', 'No matching words in the available collections.'));
      if (page.unavailable.length)
        results.append(
          button(
            `${page.unavailable.length} Padma reference collections unavailable · Manage downloads`,
            () => this.actions.dictionaries(),
            'quiet glossary-recovery-link'
          )
        );
      const navigation = el('div', 'glossary-tools');
      navigation.setAttribute('aria-label', 'Search result pages');
      if (offset)
        navigation.append(
          iconButton('previous', 'Previous glossary results', () => this.search(Math.max(0, offset - 30)))
        );
      if (page.next_offset !== null)
        navigation.append(iconButton('next', 'More glossary results', () => this.search(page.next_offset!)));
      results.append(navigation);
    } catch (error) {
      if (ticket === this.ticket) {
        status.textContent = 'Search did not complete.';
        results.replaceChildren(button('Retry glossary search', () => this.search(), 'quiet'));
      }
      report(error);
    } finally {
      if (ticket === this.ticket) results.inert = false;
    }
  }
  private copyWord(match: Match) {
    const destination = this.data.collections.find(
      c => c.id === this.data.selected_id && c.editable && c.kind === 'glossary'
    );
    if (!destination) {
      void this.create();
      return;
    }
    const key = `kanava-glossary-quick:${this.library}:${clientId}:${destination.id}`;
    const old = JSON.parse(recoveryStorage.getItem(key) ?? 'null') as Quick | null;
    if (old?.attempt || old?.cells.some(v => v)) {
      report(new Error('Finish the word already in quick entry before copying another.'));
      this.use(destination.id);
      return;
    }
    const cells = match.cells
      ? [...match.cells]
      : [
          match.headword ?? '',
          '',
          new DOMParser().parseFromString(match.description ?? '', 'text/html').body.textContent ?? '',
          '',
          '',
          '',
          `${match.collection_name} · entry ${match.entry_number} · ${match.data_revision}\nSource SHA-256: ${match.data_sha256}`,
          ''
        ];
    recoveryStorage.setItem(key, JSON.stringify({cells}));
    this.use(destination.id);
    this.content
      .querySelector<HTMLInputElement>('.glossary-quick-fields input[aria-label="English"]')
      ?.focus({preventScroll: true});
  }
  /** Advanced, built once: each collection action once, for the collection the menu shows; Collection settings, the
   * same collection's name, scope, state and every term field; and which shared collections apply to this project. */
  private advancedSection() {
    if (!this.advancedBox) {
      const tools: Tools = {
        duplicate: iconButton('copy', 'Duplicate collection', () => this.create(true)),
        import: iconButton('upload', 'Import collection', () => this.import()),
        export: iconButton('download', 'Export collection', () => this.export()),
        usage: iconButton('info', 'Used by', () => collectionUsage(this.collection)),
        history: iconButton('history', 'Revision history', () => this.history()),
        recover: iconButton('undo', 'Recover unsaved changes', () => this.recover())
      };
      this.tools = tools;
      const body = el('div', 'glossary-advanced-content');
      body.append(
        this.section('Collection management', [tools.duplicate, tools.import, tools.export, tools.usage]),
        this.section('History and recovery', [tools.history, tools.recover])
      );
      this.settings = el('details', 'glossary-settings');
      this.settings.append(el('summary', '', 'Collection settings'), this.settingsRoot);
      this.settings.addEventListener('toggle', () => {
        if (this.settings.open && this.editable) void this.ensureSettings().catch(report);
      });
      this.sharedDetails = this.sharedSection();
      body.append(this.settings, this.sharedDetails);
      const advanced = this.disclosure('Advanced', body);
      advanced.box.classList.add('glossary-advanced');
      this.advanced = advanced.panel;
      this.advancedToggle = advanced.toggle;
      this.advancedBox = advanced.box;
      this.content.append(advanced.box);
    }
    this.syncAdvanced();
  }
  /** Some actions need a glossary collection, and history and settings one this project edits; the others act on any. */
  private syncAdvanced() {
    if (!this.advancedBox) return;
    const glossary = this.current?.kind === 'glossary';
    this.tools.duplicate.disabled = this.tools.export.disabled = this.tools.usage.disabled = !glossary;
    this.tools.history.disabled = !this.editable;
    this.settings.hidden = !this.editable;
  }
  private sharedSection() {
    return sharedCollections(this.projectId, this.edition, flushPolicies, () => this.sharedApplied());
  }
  private async sharedApplied() {
    // As in Guidelines, the section closes once applied. Collection settings read the collections' new use.
    const next = this.sharedSection();
    this.sharedDetails.replaceWith(next);
    this.sharedDetails = next;
    this.dropSettings();
    await this.redrawSettings(this.reread());
  }
  /** Advanced, open at Collection settings. */
  private async openSettings() {
    if (!this.advancedBox) return;
    if (!this.advanced.open) {
      this.advancedToggle?.setAttribute('aria-expanded', 'true');
      await this.advanced.set(true);
    }
    this.settings.open = true;
  }
  private async ensureSettings() {
    if (this.settingsPane) return this.settingsPane;
    if (this.settingsFlight) return this.settingsFlight;
    // Each editor has its own root, so one left behind for another collection stops drawing once it is detached.
    const root = el('div', 'glossary-settings-pane');
    this.settingsRoot.replaceChildren(root);
    const flight = this.actions.settings(root, this.host);
    this.settingsFlight = flight;
    try {
      const pane = await flight;
      if (this.settingsFlight === flight) this.settingsPane = pane;
      return pane;
    } finally {
      if (this.settingsFlight === flight) this.settingsFlight = null;
    }
  }
  private dropSettings() {
    this.settingsPane = null;
    this.settingsFlight = null;
    this.settingsRoot.replaceChildren();
  }
  /** Collection settings, for undo from Guidelines: at the collection that undo changes, when the Glossary can show it. */
  /** Finds a word across every collection and shows its card: browse and copy, and edit only where the collection allows. */
  async find(query: string, entryId?: string) {
    if (!this.root.isConnected || !this.results) return;
    this.query = query;
    this.across = true;
    this.render();
    await this.search();
    const card = entryId
      ? this.results.querySelector<HTMLElement>(`.glossary-word[data-entry="${CSS.escape(entryId)}"]`)
      : null;
    card?.scrollIntoView({block: 'nearest'});
    (
      card?.querySelector<HTMLElement>('button') ??
      this.content.querySelector<HTMLElement>('input[type=search]')
    )?.focus({preventScroll: true});
  }
  async showSettings(policyId?: string) {
    if (this.actions.shared) return;
    if (policyId && policyId !== this.collection && (await this.show(policyId))) return;
    await this.openSettings();
    if (this.editable) await this.ensureSettings();
  }
  private async history() {
    const id = this.collection,
      pane = await this.ensureSettings();
    await pane.openHistory(id);
  }
  private async recover() {
    await this.openSettings();
    const pane = await this.ensureSettings();
    await pane.openRecovery();
  }
  private async refresh(id?: string) {
    await (id ? this.latest() : this.overview());
    if (!this.root.isConnected) return;
    const target =
      id ??
      (this.data.collections.some(c => c.id === this.collection)
        ? this.collection
        : (this.data.selected_id ?? ''));
    // Read again on its own (the window shown again), the pane is drawn only when there is something newer to show.
    if (!id && target === this.collection && this.drawn === this.dataSequence) return;
    this.use(target);
  }
  private async import() {
    await flushPolicies();
    const into = this.data.collections
      .filter(c => c.kind === 'glossary' && c.editable)
      .map(c => ({policy_id: c.id, name: c.name, scope: c.scope ?? 'project', scope_id: c.scope_id ?? null}));
    importPolicies(this.projectId, this.edition, into, policy => this.imported(policy));
  }
  /** An import shows the collection it made or added to, without choosing it for the project; Collection settings read it again. */
  private async imported(policy: Policy) {
    await this.latest();
    if (!this.root.isConnected) return;
    this.dropSettings();
    this.use(this.data.collections.some(c => c.id === policy.policy_id) ? policy.policy_id : this.collection);
  }
  /** Export collection: the table as CSV, unfinished rows included, or the saved collection, complete, as JSON. */
  private export() {
    const current = this.current;
    if (current?.kind !== 'glossary') return;
    const table = () =>
      api<{revision: number; rows: {entry_id: string; cells: string[]}[]}>(this.table(current.id));
    exportCollection(
      current.name,
      async () =>
        (await api<{policy: Policy}>(`/policies/${current.id}/revisions/${(await table()).revision}`)).policy,
      async () => (await table()).rows
    );
  }
  private async create(duplicate = false) {
    if (duplicate && this.current?.kind !== 'glossary') return;
    const modal = dialog(duplicate ? 'Duplicate collection' : 'New collection');
    const source = duplicate ? this.collection : null,
      name = input(duplicate ? this.current!.name + ' copy' : '', 'Collection name');
    const operationId = operation();
    let submitted: Record<string, unknown> | null = null;
    modal.append(
      field('Glossary name', name),
      el('p', 'muted', 'This glossary guides future translation and review for the project.')
    );
    const submit = button(
      duplicate ? 'Duplicate and use' : 'Create and use',
      async () => {
        if (!name.value.trim()) throw new Error('Give this glossary a name.');
        submit.disabled = true;
        name.disabled = true;
        submitted ??= {
          name: name.value,
          source_id: source,
          expected_selection_version: this.data.selection_version
        };
        try {
          const result = await api<{selected_id: string; selection_version: number}>(
            this.endpoint + '/collections',
            'POST',
            submitted,
            operationId
          );
          this.selected(result);
          await this.refresh(result.selected_id);
          modal.close();
        } catch (error) {
          if (
            error instanceof ApiError &&
            error.status >= 400 &&
            error.status < 500 &&
            ![408, 429].includes(error.status)
          ) {
            submitted = null;
            name.disabled = false;
          }
          throw error;
        } finally {
          submit.disabled = false;
        }
      },
      'primary'
    );
    modal.append(submit);
    name.focus();
  }
  private helpText() {
    this.help.id = 'glossary-help-' + operation();
    this.root
      .closest('.fullscreen-view')
      ?.querySelector('.glossary-info')
      ?.setAttribute('aria-controls', this.help.id);
    this.help.append(
      el('h3', '', 'Translation vocabulary'),
      el('p', '', 'A glossary sets preferred translations for Tibetan terms.')
    );
    for (const [heading, text] of [
      [
        'Choose once for the project',
        'Select the project glossary in the collection menu. Every action and setting acts on the collection it shows. Retired collections stay in the menu for their terms and settings.'
      ],
      [
        'Add a word quickly',
        'Enter Tibetan and English, then press Enter or select + to save. Optional fields are under More word details. Unsubmitted entries are stored in this browser.'
      ],
      [
        'Work in the table',
        'The table shows all eight columns and autosaves edits. Paste rows to extend the table. Select × to return to the text.'
      ],
      [
        'Find words across collections',
        'Search this collection or select All collections. Results show the source collection. The row icon opens the term in its table.'
      ],
      [
        'Padma is reference material',
        'Padma collections are read-only references. Download sources from Dictionaries.'
      ],
      [
        'Manage the collection',
        'Advanced has each collection action once: duplicate, import, export, used by, revision history and recovery. Collection settings hold its name, scope and state, and every field of each term.'
      ],
      [
        'Recover earlier work',
        'Open unfinished drafts from the recovery link or Recover unsaved changes, whose Recovery history keeps earlier saved drafts. Revision history restores an earlier revision.'
      ]
    ])
      this.help.append(el('h4', '', heading), el('p', '', text));
    this.help.append(button('Back to glossary', () => this.toggleHelp(false), 'quiet'));
  }
  private async toggleHelp(show = !this.helpOpen) {
    this.helpOpen = show;
    const sequence = ++this.helpSequence,
      from = show ? this.content : this.help,
      to = show ? this.help : this.content;
    const host = this.root.closest<HTMLElement>('.pane-body');
    if (show) this.helpScroll = host?.scrollTop ?? 0;
    from.inert = true;
    const control = this.root.closest('.fullscreen-view')?.querySelector<HTMLElement>('.glossary-info');
    control?.setAttribute('aria-pressed', String(show));
    control?.setAttribute('aria-expanded', String(show));
    if (control) control.dataset.tooltip = show ? 'Back to glossary' : 'About Glossary';
    await from.animate({opacity: [1, 0]}, motion('fast')).finished;
    if (sequence !== this.helpSequence || !this.root.isConnected) return;
    from.hidden = true;
    to.hidden = false;
    to.inert = false;
    if (host) host.scrollTop = show ? 0 : this.helpScroll;
    to.animate({opacity: [0, 1]}, motion('fast'));
  }
}
