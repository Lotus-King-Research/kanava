import {api, button, clientId, dialog, el, field, input, notify, operation, report, select} from './client';
import {importPolicies} from './policy_imports';
import {readText} from './text';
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
  private readonly content = el('div', 'policy-editor');
  private readonly status = el('p', 'muted policy-save-status');
  private get contextKey() {return `kanava-policy-choice:${this.library}:${clientId}:${this.projectId}:${this.edition.translation_edition_id}`;}
  private draftKey(id: string) {return `kanava-policy-draft:${this.library}:${clientId}:${id}`;}
  constructor(private root: HTMLElement, private mode: string, private projectId: string, private edition: Edition, private library: string) {}

  async mount() {
    [this.policies, this.context] = await Promise.all([api<Policy[]>('/policies'), api<Context>(`/editions/${this.edition.translation_edition_id}/policy-context`)]);
    if (!this.root.isConnected) return;
    try {this.choice = localStorage.getItem(this.contextKey) ?? '';} catch { /* Saving will report unavailable storage. */ }
    this.render();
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
      shared.inert = true;try {
      const result = await api<{selection: string[] | null; selection_version: number}>(`/projects/${this.projectId}/shared-policies`, 'PUT', {expected_version: this.context.selection_version, collection_ids: mode.value === 'all' ? null : [...selected]});
      Object.assign(this.context, result);notify('Shared collections updated. Affected passages need policy review.');
      this.context = await api<Context>(`/editions/${this.edition.translation_edition_id}/policy-context`);
      if (this.root.isConnected) this.render();
      } finally {shared.inert = false;}
    }, 'quiet'));this.root.append(shared);
    const options = [{label: 'New collection', value: ''}, ...this.relevant().map(p => ({label: `${p.name} · ${p.scope} · r${p.revision}${p.active ? '' : ' · retired'}`, value: p.policy_id}))];
    if (this.choice && !options.some(p => p.value === this.choice)) options.push({label: 'Unsaved collection', value: this.choice});
    const menu = select(options, this.choice);menu.onchange = () => {this.choice = menu.value;this.edit();};
    this.root.append(button('Import collection', () => {if (this.current && localStorage.getItem(this.draftKey(this.current.policy_id))) throw new Error('Save or discard the current policy edits before importing.');importPolicies(this.projectId, this.edition, this.relevant(), async policy => {this.current = policy;await this.acceptSaved(policy);});}, 'quiet'), field('Collection', menu), this.status, this.content);
    const conflicts = el('div', 'policy-conflicts');for (const conflict of this.context.effective.conflicts) conflicts.append(el('p', 'finding', `${conflict.headword} — ${conflict.message}`));this.root.append(conflicts);
    this.edit();
  }
  private edit(copy?: Policy) {
    const old = this.relevant().find(p => p.policy_id === this.choice);
    let value: Policy = structuredClone(copy ?? old ?? {policy_id: operation(), name: 'Translation policy', scope: 'project', scope_id: this.projectId, revision: 0, entries: [], guidelines: {translation: '', terminology: '', style: '', context: ''}, active: true});
    try {const retained = JSON.parse(localStorage.getItem(this.draftKey(this.choice)) ?? 'null');if (!copy && retained?.policy_id === this.choice && Array.isArray(retained.entries) && retained.guidelines) value = retained;} catch { /* Malformed local recovery is never applied. */ }
    this.choice = value.policy_id;this.current = value;this.dirty = !!copy || (old ? JSON.stringify(value) !== JSON.stringify(old) : true);
    const remember = () => {this.dirty = true;this.status.textContent = 'Unsaved policy changes · save a revision to apply them.';try {localStorage.setItem(this.draftKey(value.policy_id), JSON.stringify(value));localStorage.setItem(this.contextKey, value.policy_id);} catch {this.status.textContent = 'Browser recovery unavailable. Save this policy before leaving.';}};
    try {localStorage.setItem(this.contextKey, value.policy_id);} catch { /* Editing reports recovery failures. */ }
    this.status.textContent = this.dirty ? 'Recovered or new policy · save a revision to apply changes.' : `Saved revision ${value.revision}`;
    this.content.replaceChildren();
    const name = input(value.name);name.oninput = () => {value.name = name.value;remember();};this.content.append(field('Collection name', name));
    const scope = select([{value: 'global', label: 'Library · reusable in projects'}, {value: 'project', label: 'This project'}, {value: 'edition', label: 'This translation edition'}], value.scope);scope.disabled = value.revision > 0;
    scope.onchange = () => {value.scope = scope.value;value.scope_id = scope.value === 'global' ? null : scope.value === 'project' ? this.projectId : this.edition.translation_edition_id;remember();};this.content.append(field('Collection scope', scope));
    const active = input();active.type = 'checkbox';active.checked = value.active;active.onchange = () => {value.active = active.checked;remember();};this.content.append(field('Collection active', active));
    if (old) this.content.append(el('p', 'muted', this.context.effective.collections.some(p => p.policy_id === old.policy_id) ? 'Applied to this edition. Edition overrides take precedence over project and shared terms.' : 'This collection is not applied to this edition.'));
    if (this.mode === 'guidelines') {
      for (const [key, label] of sections) {const editor = el('div', 'guideline-editor editable');editor.contentEditable = 'true';editor.role = 'textbox';editor.ariaMultiLine = 'true';editor.textContent = value.guidelines[key];editor.dataset.placeholder = key === 'style' ? 'Define your English or target-language style…' : 'Add instructions…';editor.oninput = () => {value.guidelines[key] = readText(editor);remember();};this.content.append(field(label, editor));}
    } else this.terms(value, remember);
    const actions = el('div', 'panel-actions');
    let saveIdentity = operation(), lastPayload = '';
    const retryKey = this.draftKey(value.policy_id) + ':operation';
    try {const retained = JSON.parse(localStorage.getItem(retryKey) ?? 'null');if (typeof retained?.identity === 'string' && typeof retained?.payload === 'string') {saveIdentity = retained.identity;lastPayload = retained.payload;}} catch { /* A malformed retry record cannot authorize a replay. */ }
    actions.append(button('Save policy revision', async () => {
      const {policy_id, revision, ...rest} = value;const payload = {name: rest.name, scope: rest.scope, scope_id: rest.scope_id, expected_revision: revision, entries: rest.entries, guidelines: rest.guidelines, active: rest.active};
      const encoded = JSON.stringify(payload);if (encoded !== lastPayload) {saveIdentity = operation();lastPayload = encoded;}
      try {localStorage.setItem(retryKey, JSON.stringify({identity: saveIdentity, payload: lastPayload}));} catch {this.status.textContent = 'Retry recovery unavailable in this browser.';}this.content.inert = true;
      try {const saved = await api<{policy: Policy}>(`/policies/${policy_id}`, 'PUT', payload, saveIdentity);try {localStorage.removeItem(retryKey);} catch { /* Idempotent replay remains safe. */ }await this.acceptSaved(saved.policy);notify('Policy revision saved.');} finally {this.content.inert = false;}
    }, 'primary'), button('Discard unsaved changes', () => {localStorage.removeItem(this.draftKey(value.policy_id));this.choice = old?.policy_id ?? '';this.edit();}, 'quiet'));
    actions.append(button('Duplicate collection', () => {const duplicate = structuredClone(value);duplicate.policy_id = operation();duplicate.revision = 0;duplicate.name += ' copy';this.choice = duplicate.policy_id;this.edit(duplicate);}, 'quiet'));
    actions.append(button('Export collection', () => {const url = URL.createObjectURL(new Blob([JSON.stringify({schema_version: 1, name: value.name, entries: value.entries, guidelines: value.guidelines}, null, 2) + '\n'], {type: 'application/json'}));const link = el('a');link.href = url;link.download = 'kanava-policy.json';link.click();setTimeout(() => URL.revokeObjectURL(url), 1000);}, 'quiet'));
    if (old) actions.append(button('Revision history', () => this.history(old), 'quiet'), button('Used by', () => this.usage(old), 'quiet'));
    this.content.append(actions);if (copy) remember();
  }
  private async acceptSaved(policy: Policy) {
    try {localStorage.removeItem(this.draftKey(policy.policy_id));} catch { /* The server has retained this revision. */ }
    this.policies = [...this.policies.filter(p => p.policy_id !== policy.policy_id), policy];
    if (this.current?.policy_id !== policy.policy_id) return;
    this.choice = policy.policy_id;this.dirty = false;
    try {this.context = await api<Context>(`/editions/${this.edition.translation_edition_id}/policy-context`);} catch (error) {report(error);}
    if (this.root.isConnected && this.current?.policy_id === policy.policy_id) this.render();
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
        for (const [key, label] of [['headword', 'Tibetan term'], ['preferred', 'Preferred translation'], ['language', 'Target language'], ['definition', 'Definition'], ['context', 'Usage context'], ['rationale', 'Rationale'], ['phonetic', 'Phonetic exception']] as const) {const control = input(entry[key]);if (key === 'headword') control.classList.add('tibetan');control.oninput = () => {entry[key] = control.value;source.textContent = entry.headword || 'New term';target.textContent = entry.preferred;remember();};details.append(field(label, control));}
        for (const [key, label] of [['aliases', 'Aliases'], ['allowed', 'Allowed renderings'], ['discouraged', 'Discouraged renderings']] as const) {const control = input(entry[key].join('; '));control.oninput = () => {entry[key] = control.value.split(';').map(v => v.trim()).filter(Boolean);remember();};details.append(field(label, control, 'Separate alternatives with semicolons.'));}
        const mandatory = input();mandatory.type = 'checkbox';mandatory.checked = entry.mandatory;mandatory.onchange = () => {entry.mandatory = mandatory.checked;remember();};details.append(field('Mandatory rendering', mandatory));
        const refs = el('div');const renderRefs = () => {refs.replaceChildren();for (const reference of entry.references) {const group = el('div', 'control-group');for (const [key, label] of [['title', 'Reference title'], ['author', 'Reference author'], ['url', 'Reference URL'], ['locator', 'Reference locator'], ['passage', 'Referenced passage']] as const) {const control = key === 'passage' ? el('textarea') : input();control.value = reference[key];control.oninput = () => {reference[key] = control.value;remember();};group.append(field(label, control));}group.append(button('Remove reference', () => {entry.references.splice(entry.references.indexOf(reference), 1);remember();renderRefs();}, 'quiet'));refs.append(group);}};renderRefs();details.append(refs, button('Add reference', () => {entry.references.push({title: '', author: '', url: '', locator: '', passage: ''});remember();renderRefs();}, 'quiet'), button(entry.active ? 'Retire term' : 'Reactivate term', () => {entry.active = !entry.active;remember();render();}, 'quiet'));entries.append(details);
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
        const result = await api<{policy: Policy}>(`/policies/${policy.policy_id}/restore`, 'POST', {revision: item.revision, expected_revision: policy.revision}, restoreOperation);await this.acceptSaved(result.policy);modal.close();notify(`Restored revision ${item.revision} as revision ${result.policy.revision}.`);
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
