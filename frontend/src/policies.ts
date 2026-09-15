import {api, ApiError, button, clientId, dialog, el, field, input, notify, operation, report, select} from './client';
import {importPolicies} from './policy_imports';
import {policyConflictLabel, policyValue} from './policy_display';
import {readText} from './text';
import {PolicyDraftSession, beginPolicyComposition, endPolicyComposition, policyInput, policyContent, policyJournals, retainPolicyJournal, type PolicyDraft, type PolicyJournal, type PolicyDraftSummary} from './policy_drafts';
import type {Edition, GlossaryEntry, Policy} from './types';

type Context = {selection: string[] | null; selection_version: number; effective: {collections: Policy[]; conflicts: {headword: string; message: string}[]}};
type History = {current_revision: number; items: {revision: number; created_at: string; name: string; entry_count: number}[]; next_before: number | null};
const sections = [['translation', 'Translation instructions'], ['terminology', 'Terminology conventions'], ['style', 'Style and voice'], ['context', 'Project context']] as const;

export class PolicyPane {
  private policies: Policy[] = [];
  private context!: Context;
  private choice = '';
  private dirty = false;
  private current: Policy | null = null;
  private draft: PolicyDraftSession | null = null;
  private editSequence = 0;
  private readonly content = el('div', 'policy-editor');
  private readonly status = el('p', 'muted policy-save-status');
  private get contextKey() {return `kanava-policy-choice:${this.library}:${clientId}:${this.projectId}:${this.edition.translation_edition_id}`;}
  constructor(private root: HTMLElement, private mode: string, private projectId: string, private edition: Edition, private library: string) {}

  async mount() {
    [this.policies, this.context] = await Promise.all([api<Policy[]>('/policies'), api<Context>(`/editions/${this.edition.translation_edition_id}/policy-context`)]);
    if (!this.root.isConnected) return;
    try {this.choice = localStorage.getItem(this.contextKey) ?? '';} catch { /* Saving will report unavailable storage. */ }
    await this.migrateLegacy();this.render();
    const [retained, journals] = await Promise.all([api<{items: PolicyDraftSummary[]; next_before: number | null}>(`/editions/${this.edition.translation_edition_id}/policy-drafts`), policyJournals(this.library)]);
    if (this.root.isConnected) {const ids = new Set(retained.items.map(d => d.id));for (const j of journals) if (j.policy.scope === 'global' || j.project_id === this.projectId && (j.policy.scope === 'project' || j.policy.scope_id === this.edition.translation_edition_id)) ids.add(j.draft_id);if (ids.size) this.root.prepend(el('p', 'muted', `${ids.size}${retained.next_before ? '+' : ''} unfinished policy drafts available for recovery.`));}
  }
  private relevant() {return this.policies.filter(p => p.scope === 'global' || p.scope_id === this.projectId || p.scope_id === this.edition.translation_edition_id);}
  private render() {
    this.root.replaceChildren();
    const shared = el('details', 'control-group');shared.append(el('summary', '', 'Shared collections for this project'));
    const mode = select([{value: 'all', label: 'All library collections'}, {value: 'selected', label: 'Selected collections only'}], this.context.selection === null ? 'all' : 'selected');
    const choices = el('div'); const selected = new Set(this.context.selection ?? this.policies.filter(p => p.scope === 'global').map(p => p.policy_id));
    for (const policy of this.policies.filter(p => p.scope === 'global')) {
      const box = input();box.type = 'checkbox';box.checked = selected.has(policy.policy_id);box.onchange = () => box.checked ? selected.add(policy.policy_id) : selected.delete(policy.policy_id);
      choices.append(field(policy.name + (policy.active ? '' : ' · retired'), box));
    }
    const updateChoices = () => {choices.hidden = mode.value === 'all';};mode.onchange = updateChoices;updateChoices();
    shared.append(field('Shared collection selection', mode), choices, button('Apply shared collections', async () => {
      await this.draft?.flush();shared.inert = true;try {
      const result = await api<{selection: string[] | null; selection_version: number}>(`/projects/${this.projectId}/shared-policies`, 'PUT', {expected_version: this.context.selection_version, collection_ids: mode.value === 'all' ? null : [...selected]});
      Object.assign(this.context, result);notify('Shared collections updated. Affected passages need policy review.');
      this.context = await api<Context>(`/editions/${this.edition.translation_edition_id}/policy-context`);
      if (this.root.isConnected) this.render();
      } finally {shared.inert = false;}
    }, 'quiet'));this.root.append(shared);
    const options = [{label: 'New collection', value: ''}, ...this.relevant().map(p => ({label: `${p.name} · ${p.scope} · r${p.revision}${p.active ? '' : ' · retired'}`, value: p.policy_id}))];
    if (this.choice && !options.some(p => p.value === this.choice)) options.push({label: 'Unsaved collection', value: this.choice});
    const menu = select(options, this.choice);menu.onchange = () => {const selected = menu.value;void (async () => {await this.draft?.flush();this.choice = selected;localStorage.removeItem(this.contextKey + ':draft');await this.edit();})().catch(report);};
    this.root.append(button('Import collection', () => {if (this.draft) throw new Error('Save or discard the current policy edits before importing.');importPolicies(this.projectId, this.edition, this.relevant(), async policy => {if (!this.draft) this.current = policy;await this.acceptSaved(policy, null);});}, 'quiet'), button('Recover policy drafts', () => this.recoveries(), 'quiet'), field('Collection', menu), this.status, this.content);
    const conflicts = el('div', 'policy-conflicts');for (const conflict of this.context.effective.conflicts) conflicts.append(el('p', 'finding', `${conflict.headword} — ${conflict.message}`));this.root.append(conflicts);
    void this.edit().catch(report);
  }
  private async edit(copy?: Policy, recovered?: PolicyDraftSession) {
    const sequence = ++this.editSequence;
    const old = this.relevant().find(p => p.policy_id === this.choice);
    let value: Policy = structuredClone(copy ?? old ?? {policy_id: operation(), name: 'Translation policy', scope: 'project', scope_id: this.projectId, revision: 0, entries: [], guidelines: {translation: '', terminology: '', style: '', context: ''}, active: true});
    const draftChoice = localStorage.getItem(this.contextKey + ':draft');
    const local = (await policyJournals(this.library)).filter(j => draftChoice !== '' && j.client_id === clientId && j.policy.policy_id === this.choice && (!draftChoice || j.draft_id === draftChoice)).sort((a, b) => b.updated_at.localeCompare(a.updated_at))[0];
    const editing = recovered ?? (!copy && local ? PolicyDraftSession.existing(local) ?? new PolicyDraftSession(this.library, this.projectId, this.edition.translation_edition_id, local.policy, local) : null);
    if (sequence !== this.editSequence || !this.root.isConnected) return;
    this.draft = editing;this.content.inert = false;
    if (this.draft) value = this.draft.policy;
    this.choice = value.policy_id;this.current = value;this.dirty = !!this.draft || !!copy || !old;
    const status = () => {if (this.root.isConnected && this.current === value) {this.status.textContent = this.draft?.status ?? (old ? `Saved revision ${old.revision}` : 'New collection · edit to start a draft.');if (this.draft) {try {localStorage.setItem(this.contextKey + ':draft', this.draft.journal.draft_id);} catch { /* Library recovery remains available. */ }}if (this.draft?.error instanceof ApiError) for (const item of this.draft.error.diagnostics as {path: string; message: string}[]) this.status.append(el('span', 'finding', ` ${item.path}: ${item.message}`));}};
    const remember = () => {
      this.dirty = true;
      if (!this.draft) {this.draft = new PolicyDraftSession(this.library, this.projectId, this.edition.translation_edition_id, value);this.draft.journal.policy = value;}
      this.draft.onStatus = status;this.draft.changed();
      try {localStorage.setItem(this.contextKey, value.policy_id);localStorage.setItem(this.contextKey + ':draft', this.draft?.journal.draft_id ?? '');} catch { /* Durable drafts remain discoverable in the library. */ }
    };
    if (this.draft) this.draft.onStatus = status;
    try {localStorage.setItem(this.contextKey, value.policy_id);localStorage.setItem(this.contextKey + ':draft', this.draft?.journal.draft_id ?? '');} catch { /* Durable drafts remain discoverable in the library. */ }
    status();
    this.content.replaceChildren();
    const name = input(value.name);policyInput(name, () => {value.name = name.value;remember();});this.content.append(field('Collection name', name));
    const scope = select([{value: 'global', label: 'Library · reusable in projects'}, {value: 'project', label: 'This project'}, {value: 'edition', label: 'This translation edition'}], value.scope);scope.disabled = value.revision > 0;
    scope.onchange = () => {value.scope = scope.value;value.scope_id = scope.value === 'global' ? null : scope.value === 'project' ? this.projectId : this.edition.translation_edition_id;remember();};this.content.append(field('Collection scope', scope));
    const active = input();active.type = 'checkbox';active.checked = value.active;active.onchange = () => {value.active = active.checked;remember();};this.content.append(field('Collection active', active));
    if (old) this.content.append(el('p', 'muted', this.context.effective.collections.some(p => p.policy_id === old.policy_id) ? 'Applied to this edition. Edition overrides take precedence over project and shared terms.' : 'This collection is not applied to this edition.'));
    if (this.mode === 'guidelines') {
      for (const [key, label] of sections) {const editor = el('div', 'guideline-editor editable');editor.contentEditable = 'true';editor.role = 'textbox';editor.ariaMultiLine = 'true';editor.textContent = value.guidelines[key];editor.dataset.placeholder = key === 'style' ? 'Define your English or target-language style…' : 'Add instructions…';let composing = false;editor.addEventListener('compositionstart', () => {composing = true;beginPolicyComposition(editor);});const change = () => {value.guidelines[key] = readText(editor);remember();};editor.addEventListener('compositionend', () => {composing = false;change();endPolicyComposition(editor);});editor.oninput = event => {if (!composing && !(event as InputEvent).isComposing) change();};editor.onblur = () => {if (!composing) void this.draft?.flush().catch(report);};this.content.append(field(label, editor));}
    } else this.terms(value, remember);
    const actions = el('div', 'panel-actions');
    actions.append(button('Save policy revision', async () => {
      if (!this.draft) remember();const editing = this.draft!;this.content.inert = true;
      try {const saved = await editing.apply();await this.acceptSaved(saved, editing);notify('Policy revision saved.');} finally {this.content.inert = false;}
    }, 'primary'), button('Discard unsaved changes', async () => {
      const editing = this.draft;await editing?.discard();if (this.current !== value || !this.root.isConnected) return;this.draft = null;this.policies = await api<Policy[]>('/policies');this.choice = old?.policy_id ?? '';localStorage.setItem(this.contextKey + ':draft', '');await this.edit();
    }, 'quiet'), button('Compare with saved policy', () => this.compare(), 'quiet'), button('Retry draft save', async () => {await this.draft?.flush();}, 'quiet'), button('Save as separate draft', async () => {const current = this.draft;if (!current) return;const separate = new PolicyDraftSession(this.library, this.projectId, this.edition.translation_edition_id, current.policy);separate.changed();await separate.flush();current.suspend();await this.edit(undefined, separate);}, 'quiet'));
    actions.append(button('Duplicate collection', () => {const duplicate = structuredClone(value);duplicate.policy_id = operation();duplicate.revision = 0;duplicate.name += ' copy';this.choice = duplicate.policy_id;void this.edit(duplicate).catch(report);}, 'quiet'));
    actions.append(button('Export collection', () => {const url = URL.createObjectURL(new Blob([JSON.stringify({schema_version: 1, name: value.name, entries: value.entries, guidelines: value.guidelines}, null, 2) + '\n'], {type: 'application/json'}));const link = el('a');link.href = url;link.download = 'kanava-policy.json';link.click();setTimeout(() => URL.revokeObjectURL(url), 1000);}, 'quiet'));
    if (old) actions.append(button('Revision history', () => this.history(old), 'quiet'), button('Used by', () => this.usage(old), 'quiet'));
    this.content.append(actions);if (copy) remember();
  }
  private async acceptSaved(policy: Policy, expectedDraft?: PolicyDraftSession | null) {
    this.policies = [...this.policies.filter(p => p.policy_id !== policy.policy_id), policy];
    if (this.current?.policy_id !== policy.policy_id || expectedDraft !== undefined && this.draft !== expectedDraft) return;
    this.draft = null;localStorage.setItem(this.contextKey + ':draft', '');
    this.choice = policy.policy_id;this.dirty = false;
    try {this.context = await api<Context>(`/editions/${this.edition.translation_edition_id}/policy-context`);} catch (error) {report(error);}
    if (this.root.isConnected && this.current?.policy_id === policy.policy_id) this.render();
  }
  private async migrateLegacy() {
    const prefix = `kanava-policy-draft:${this.library}:`, journals = await policyJournals(this.library);
    for (const key of Object.keys(localStorage).filter(k => k.startsWith(prefix) && !k.endsWith(':operation'))) {
      try {
        const policy = JSON.parse(localStorage.getItem(key) ?? 'null') as Policy;
        const originalClient = key.slice(prefix.length).split(':')[0];
        if (!policy?.policy_id || !Array.isArray(policy.entries) || !policy.guidelines || journals.some(j => j.client_id === originalClient && j.policy.policy_id === policy.policy_id)) continue;
        if (policy.scope !== 'global' && policy.scope_id !== this.projectId && policy.scope_id !== this.edition.translation_edition_id) continue;
        const id = 'policy_draft_' + operation();const retry = JSON.parse(localStorage.getItem(key + ':operation') ?? 'null');
        const retained: PolicyJournal = {key: `${this.library}:${id}`, library: this.library, draft_id: id, client_id: originalClient, project_id: this.projectId, translation_edition_id: this.edition.translation_edition_id, sequence: 0, policy: policyContent(policy), generation: 1, savedGeneration: 0, updated_at: new Date().toISOString()};
        if (retry?.identity && retry?.payload) retained.legacyApply = retry;
        await retainPolicyJournal(retained);journals.push(retained);
      } catch (error) {report(error);}
    }
  }
  private previewPolicy(root: HTMLElement, policy: Policy) {
    root.append(el('h3', '', policy.name));for (const [key, label] of sections) root.append(el('h4', '', label), el('div', 'policy-prose', policy.guidelines[key] || 'Empty'));
    let page = 0;const terms = el('div');root.append(terms);const render = () => {terms.replaceChildren();for (const entry of policy.entries.slice(page * 30, (page + 1) * 30)) {const card = el('article', 'history-entry');card.append(el('h4', 'tibetan', entry.headword || 'Unfinished term'));policyValue(card, {...entry, headword: ''});terms.append(card);}const previous = button('Previous draft terms', () => {page--;render();}, 'quiet'), next = button('Next draft terms', () => {page++;render();}, 'quiet');previous.disabled = page === 0;next.disabled = (page + 1) * 30 >= policy.entries.length;terms.append(previous, el('span', 'muted', `${policy.entries.length} terms`), next);};render();
  }
  private async recoveries() {
    const modal = dialog('Recover policy drafts', true), list = el('div'), preview = el('div');modal.append(el('p', 'muted', 'Copy an unfinished draft into this window. Its original remains retained. Drafts do not affect translations until you save a policy revision.'), list, preview);
    const locals = (await policyJournals(this.library)).filter(j => j.policy.scope === 'global' || j.project_id === this.projectId && (j.policy.scope === 'project' || j.policy.scope_id === this.edition.translation_edition_id));const seen = new Set<string>();let selection = 0;
    const show = (summary: PolicyDraftSummary | PolicyJournal) => {
      const local = 'key' in summary ? summary : locals.find(j => j.draft_id === summary.id);const id = 'key' in summary ? summary.draft_id : summary.id;if (seen.has(id)) return;seen.add(id);
      const name = 'key' in summary ? summary.policy.name : summary.name;
      list.append(button(`${name} · ${local?.pendingSave || local && local.generation !== local.savedGeneration ? 'local recovery' : 'library draft'} · ${summary.updated_at}`, async () => {
        const chosen = ++selection;const retained = local ?? await api<PolicyDraft>(`/policy-drafts/${id}`);if (!modal.isConnected || chosen !== selection) return;preview.replaceChildren();this.previewPolicy(preview, retained.policy);
        if (local?.pendingApply || local?.legacyApply) preview.prepend(el('p', 'finding', 'An earlier revision save is unconfirmed. Recovery first reconciles that exact save, then retains your local content as a draft.'));
        preview.append(button('Copy draft into this window', async () => {
          await this.draft?.flush();let policy = structuredClone(retained.policy);let copied: PolicyDraft | undefined;
          if (local?.pendingApply) {const result = await api<{policy: Policy}>(`/policy-drafts/${id}/apply`, 'POST', {client_id: local.client_id, expected_sequence: local.pendingApply.sequence}, local.pendingApply.id);policy.revision = result.policy.revision;}
          else if (local?.legacyApply) {const result = await api<{policy: Policy}>(`/policies/${policy.policy_id}`, 'PUT', JSON.parse(local.legacyApply.payload), local.legacyApply.identity);policy.revision = result.policy.revision;}
          else if (!local) copied = await api<PolicyDraft>(`/policy-drafts/${id}/copy`, 'POST', {client_id: clientId, expected_sequence: (retained as PolicyDraft).sequence, project_id: this.projectId, translation_edition_id: this.edition.translation_edition_id});
          const journal: PolicyJournal | undefined = copied ? {key: `${this.library}:${copied.draft_id}`, library: this.library, draft_id: copied.draft_id, client_id: clientId, project_id: copied.project_id, translation_edition_id: copied.translation_edition_id, sequence: copied.sequence, policy: copied.policy, generation: 0, savedGeneration: 0, updated_at: copied.updated_at} : undefined;
          const session = new PolicyDraftSession(this.library, this.projectId, this.edition.translation_edition_id, copied?.policy ?? policy, journal);
          if (copied) await session.retain();else {session.changed();await session.flush();}
          if (!this.root.isConnected || !modal.isConnected) return;
          this.choice = session.policy.policy_id;await this.edit(undefined, session);modal.close();
        }, 'primary'));
      }, 'quiet'));
    };
    const page = async (before = 0) => {const result = await api<{items: PolicyDraftSummary[]; next_before: number | null}>(`/editions/${this.edition.translation_edition_id}/policy-drafts?before=${before}`);for (const item of result.items) show(item);if (result.next_before !== null) list.append(button('Older policy drafts', async event => {await page(result.next_before!);(event.currentTarget as HTMLElement).remove();}, 'quiet'));};
    for (const item of locals) show(item);await page();if (!seen.size) list.append(el('p', 'muted', 'No unfinished policy drafts.'));
  }
  private async compare() {
    if (!this.draft) throw new Error('Edit a policy before comparing its draft.');const editing = this.draft;
    const preview = await editing.compare();if (!this.root.isConnected || this.draft !== editing) return;
    const modal = dialog('Compare policy changes', true);modal.append(el('p', 'muted', `Saved revision ${preview.current_revision}. Independent field changes are combined. Choose every conflicting field, then review the merged draft before applying it.`));
    const choices: Record<string, string> = {};const list = el('div'), combinedContent = el('div');let page = 0;
    const renderCombined = () => {const candidate = structuredClone(preview.candidate);for (const c of preview.conflicts) {const chosen = choices[c.conflict_id];if (!chosen) continue;const value = structuredClone(chosen === 'local' ? c.local : c.current);if (c.path[0] === 'guidelines') candidate.guidelines[c.path[1] as keyof Policy['guidelines']] = value as string;else if (c.path[0] === 'entries') {const index = candidate.entries.findIndex(e => e.entry_id === c.path[1]);if (c.path.length === 2) {if (index >= 0) candidate.entries.splice(index, 1);if (value) candidate.entries.push(value as GlossaryEntry);} else if (index >= 0) Object.assign(candidate.entries[index], {[c.path[2]]: value});} else Object.assign(candidate, {[c.path[0]]: value});}const entries = new Map(candidate.entries.map(e => [e.entry_id, e]));candidate.entries = preview.entry_order.flatMap(id => entries.has(id) ? [entries.get(id)!] : []);combinedContent.replaceChildren();this.previewPolicy(combinedContent, candidate);};
    const render = () => {
      list.replaceChildren();
      for (const conflict of preview.conflicts.slice(page * 20, (page + 1) * 20)) {
        const card = el('article', 'policy-conflict'), label = policyConflictLabel(conflict.path, preview.candidate);
        card.append(el('h3', '', label));
        const original = el('details');original.append(el('summary', '', 'Original base'));policyValue(original, conflict.base, conflict.path.at(-1));card.append(original);
        const values = el('div', 'policy-conflict-values');
        for (const [title, value] of [['Your draft', conflict.local], ['Saved policy', conflict.current]] as const) {const section = el('section');section.append(el('p', 'caption', title));policyValue(section, value, conflict.path.at(-1));values.append(section);}
        card.append(values);
        const choose = select([{value: '', label: 'Choose a value'}, {value: 'local', label: 'Use my draft'}, {value: 'current', label: 'Use saved value'}], choices[conflict.conflict_id] ?? '');
        choose.onchange = () => {if (choose.value) choices[conflict.conflict_id] = choose.value;else delete choices[conflict.conflict_id];renderCombined();};
        card.append(field('Resolve ' + label, choose));list.append(card);
      }
      const controls = el('div', 'panel-actions');controls.append(el('p', 'muted', `${preview.conflicts.length} conflicting field${preview.conflicts.length === 1 ? '' : 's'}`));
      if (preview.conflicts.length > 20) {const previous = button('Previous conflicts', () => {page--;render();}, 'quiet'), next = button('Next conflicts', () => {page++;render();}, 'quiet');previous.disabled = page === 0;next.disabled = (page + 1) * 20 >= preview.conflicts.length;controls.append(previous, next);}
      list.append(controls);
    };render();modal.append(list);
    const combined = el('details');combined.append(el('summary', '', 'Combined draft preview'));combined.append(combinedContent);renderCombined();modal.append(combined, button('Use merged draft', async () => {
      if (this.draft !== editing) throw new Error('Return to this draft before merging it.');await editing.merge(preview, choices);if (!modal.isConnected || !this.root.isConnected || this.draft !== editing) return;await this.edit(undefined, editing);modal.close();
    }, 'primary'));
  }
  private terms(value: Policy, remember: () => void) {
    const search = input('', 'Filter glossary');const lifecycle = select([{value: 'all', label: 'All terms'}, {value: 'active', label: 'Active terms'}, {value: 'retired', label: 'Retired terms'}], 'all');
    let page = 0;const pages = el('div', 'panel-actions');
    const order = select([{value: 'stored', label: 'Collection order'}, {value: 'source', label: 'Tibetan term'}, {value: 'target', label: 'Preferred translation'}], 'stored');const entries = el('div', 'glossary-entries');
    const render = () => {
      entries.replaceChildren();const query = search.value.toLocaleLowerCase();let filtered = value.entries.filter(e => [e.headword, e.preferred, e.definition, e.language, e.context, e.rationale, ...e.aliases].some(v => v.toLocaleLowerCase().includes(query)) && (lifecycle.value === 'all' || e.active === (lifecycle.value === 'active')));
      if (order.value !== 'stored') filtered = [...filtered].sort((a, b) => (order.value === 'source' ? a.headword : a.preferred).localeCompare(order.value === 'source' ? b.headword : b.preferred));
      page = Math.min(page, Math.max(0, Math.ceil(filtered.length / 50) - 1));
      const previous = button('Previous terms', () => {page--;render();}, 'quiet'), next = button('Next terms', () => {page++;render();}, 'quiet');
      previous.disabled = page === 0;next.disabled = (page + 1) * 50 >= filtered.length;pages.replaceChildren(previous, el('span', 'muted', `${filtered.length ? page * 50 + 1 : 0}–${Math.min(filtered.length, (page + 1) * 50)} of ${filtered.length} terms`), next);
      for (const entry of filtered.slice(page * 50, (page + 1) * 50)) {
        const details = el('details', 'glossary-entry');details.open = !entry.headword;const summary = el('summary');const source = el('span', 'tibetan', entry.headword || 'New term');const target = el('span', '', entry.preferred);summary.append(source, target);details.append(summary);
        for (const [key, label] of [['headword', 'Tibetan term'], ['preferred', 'Preferred translation'], ['language', 'Target language'], ['definition', 'Definition'], ['context', 'Usage context'], ['rationale', 'Rationale'], ['phonetic', 'Phonetic exception']] as const) {const control = input(entry[key]);if (key === 'headword') control.classList.add('tibetan');policyInput(control, () => {entry[key] = control.value;source.textContent = entry.headword || 'New term';target.textContent = entry.preferred;remember();});details.append(field(label, control));}
        for (const [key, label] of [['aliases', 'Aliases'], ['allowed', 'Allowed renderings'], ['discouraged', 'Discouraged renderings']] as const) {const control = input(entry[key].join('; '));policyInput(control, () => {entry[key] = control.value.split(';').map(v => v.trim()).filter(Boolean);remember();});details.append(field(label, control, 'Separate alternatives with semicolons.'));}
        const mandatory = input();mandatory.type = 'checkbox';mandatory.checked = entry.mandatory;mandatory.onchange = () => {entry.mandatory = mandatory.checked;remember();};details.append(field('Mandatory rendering', mandatory));
        const refs = el('div');const renderRefs = () => {refs.replaceChildren();for (const reference of entry.references) {const group = el('div', 'control-group');for (const [key, label] of [['title', 'Reference title'], ['author', 'Reference author'], ['url', 'Reference URL'], ['locator', 'Reference locator'], ['passage', 'Referenced passage']] as const) {const control = key === 'passage' ? el('textarea') : input();control.value = reference[key];policyInput(control, () => {reference[key] = control.value;remember();});group.append(field(label, control));}group.append(button('Remove reference', () => {entry.references.splice(entry.references.indexOf(reference), 1);remember();renderRefs();}, 'quiet'));refs.append(group);}};renderRefs();details.append(refs, button('Add reference', () => {entry.references.push({title: '', author: '', url: '', locator: '', passage: ''});remember();renderRefs();}, 'quiet'), button(entry.active ? 'Retire term' : 'Reactivate term', () => {entry.active = !entry.active;remember();render();}, 'quiet'));entries.append(details);
      }
    };
    search.oninput = () => {page = 0;render();};lifecycle.onchange = () => {page = 0;render();};order.onchange = () => {page = 0;render();};this.content.append(field('Search glossary', search), field('Term status', lifecycle), field('Sort terms', order), pages, entries, button('+ Add term', () => {const entry: GlossaryEntry = {entry_id: operation(), headword: '', preferred: '', language: this.edition.target_language, aliases: [], allowed: [], discouraged: [], definition: '', context: '', rationale: '', references: [], phonetic: '', mandatory: true, active: true};value.entries.push(entry);search.value = '';lifecycle.value = 'all';order.value = 'stored';page = Math.floor((value.entries.length - 1) / 50);remember();render();}, 'quiet'));render();
  }
  private async history(policy: Policy) {
    const modal = dialog('Collection revision history', true);const list = el('div', 'policy-history');const preview = el('div');modal.append(el('p', 'muted', 'Restoring creates a new revision. Previous revisions and translations remain retained.'), list, preview);
    let selectionSequence = 0;
    const page = async (before = 0) => {const result = await api<History>(`/policies/${policy.policy_id}/history?before=${before}`);for (const item of result.items) list.append(button(`Revision ${item.revision} · ${item.name} · ${item.entry_count} terms`, async () => {
      const sequence = ++selectionSequence;const historical = await api<{policy: Policy}>(`/policies/${policy.policy_id}/revisions/${item.revision}`);if (!modal.isConnected || sequence !== selectionSequence) return;preview.replaceChildren();
      const comparison = el('div', 'policy-comparison');for (const [title, value] of [[`Opened revision ${policy.revision}`, policy], [`Revision ${item.revision}`, historical.policy]] as const) {const side = el('section');side.append(el('h3', '', title), el('p', '', value.name + (value.active ? ' · active' : ' · retired')));for (const [key, label] of sections) side.append(el('h4', '', label), el('p', 'policy-prose', value.guidelines[key] || 'Empty'));for (const entry of value.entries) {const term = el('article', 'history-entry');term.append(el('h4', '', `${entry.headword} → ${entry.preferred} · ${entry.language}${entry.active ? '' : ' · retired'}`));for (const [label, text] of [['Aliases', entry.aliases.join('; ')], ['Allowed', entry.allowed.join('; ')], ['Discouraged', entry.discouraged.join('; ')], ['Definition', entry.definition], ['Context', entry.context], ['Rationale', entry.rationale], ['Phonetic exception', entry.phonetic], ['Mandatory', entry.mandatory ? 'Yes' : 'No'], ...entry.references.map(ref => ['Reference', [ref.title, ref.author, ref.url, ref.locator, ref.passage].filter(Boolean).join(' · ')])]) if (text) term.append(el('p', 'policy-prose', `${label}: ${text}`));side.append(term);}comparison.append(side);}preview.append(comparison);
      const restoreOperation = operation();
      if (item.revision !== policy.revision) preview.append(button('Restore as new revision', async () => {
        if (this.dirty || this.current?.policy_id !== policy.policy_id || this.current.revision !== policy.revision) throw new Error('Save or discard the current policy edits before restoring a revision.');
        const result = await api<{policy: Policy}>(`/policies/${policy.policy_id}/restore`, 'POST', {revision: item.revision, expected_revision: policy.revision}, restoreOperation);await this.acceptSaved(result.policy, null);modal.close();notify(`Restored revision ${item.revision} as revision ${result.policy.revision}.`);
      }, 'primary'));
    }, 'quiet'));if (result.next_before !== null) {const more = button('Older revisions', async () => {await page(result.next_before!);more.remove();}, 'quiet');list.append(more);}};
    await page();
  }
  private async usage(policy: Policy) {
    const result = await api<{active: boolean; editions: {project_title: string; edition_name: string; language: string}[]}>(`/policies/${policy.policy_id}/usage`);if (!this.root.isConnected) return;const modal = dialog('Collection usage');
    modal.append(el('p', 'muted', result.active ? 'Selected in these editions. Higher-precedence terms may override individual entries.' : 'This collection is retired. These selections will apply if it is reactivated.'));
    for (const edition of result.editions) modal.append(el('p', '', `${edition.project_title} · ${edition.edition_name} · ${edition.language}`));if (!result.editions.length) modal.append(el('p', '', 'No editions currently select this collection.'));
  }
}
