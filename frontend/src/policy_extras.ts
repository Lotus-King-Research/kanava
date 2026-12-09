import {autosave} from './autosave';
import {api, button, clientId, dialog, el, field, input, operation} from './client';
import {when} from './dates';
import {csvText, glossaryFields, type GridRow} from './glossary_data';
import {readText, renderText} from './text';
import {policyProse, bindPolicyText, restorePolicyFocus} from './policy_text';
import {changePolicyFields, emptyPolicyHistory, movePolicyHistory} from './policy_history';
import {policyComposing} from './policy_drafts';
import type {Policy} from './types';
type Guidelines = Policy['guidelines'];
import type {PolicyDraft} from './policy_drafts';
export interface GuidelinePreset {
  preset_id: string;
  name: string;
  guidelines: Guidelines;
  active: boolean;
  entity_version: number;
  preset_ref?: string;
}
type ProseKey = Exclude<keyof Guidelines, 'prose_marks'>;
const sections: [ProseKey, string][] = [
  ['translation', 'Translation instructions'],
  ['terminology', 'Terminology conventions'],
  ['style', 'Target-language style'],
  ['context', 'Project context']
];
function download(name: string, value: unknown) {
  const url = URL.createObjectURL(new Blob([JSON.stringify(value, null, 2)], {type: 'application/json'}));
  const link = el('a');
  link.href = url;
  link.download = name.replace(/[^a-zA-Z0-9_-]+/g, '-') + '.json';
  link.click();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
}
function save(name: string, contents: string, type: string) {
  const url = URL.createObjectURL(new Blob([contents], {type})),
    link = el('a');
  link.href = url;
  link.download = name;
  link.click();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
}
/** Export collection, the one export of a collection in Glossary and Guidelines: its eight glossary columns as CSV for a
 * spreadsheet, or all of it as JSON, which Import collection reads back. Without `rows`, the CSV comes from the entries. */
export function exportCollection(
  name: string,
  policy: () => Promise<Policy>,
  rows?: () => Promise<GridRow[]>
) {
  const modal = dialog('Export collection');
  const choice = (title: string, text: string, label: string, kind: string, run: () => Promise<void>) => {
    const section = el('section', 'export-choice');
    section.append(
      el('h3', '', title),
      el('p', 'muted', text),
      button(
        label,
        async () => {
          await run();
          modal.close();
        },
        kind
      )
    );
    return section;
  };
  modal.append(
    el('p', 'muted', name),
    choice(
      'Table (CSV)',
      'The eight glossary columns, for a spreadsheet.',
      'Download CSV',
      'primary',
      async () => {
        const table = rows
          ? await rows()
          : (await policy()).entries.map(entry => ({
              entry_id: entry.entry_id,
              cells: glossaryFields.map(key => entry[key] ?? '')
            }));
        save(name + '.csv', csvText(table), 'text/csv;charset=utf-8');
      }
    ),
    choice(
      'Complete collection (JSON)',
      'Every field, aliases, references and the guidelines. Import collection reads it back.',
      'Download JSON',
      'quiet',
      async () => {
        const value = await policy();
        save(
          name + '.json',
          JSON.stringify(
            {schema_version: 1, name: value.name, entries: value.entries, guidelines: value.guidelines},
            null,
            2
          ) + '\n',
          'application/json'
        );
      }
    )
  );
}
export async function guidelinePresets(
  current: Guidelines,
  apply: (preset: GuidelinePreset) => Promise<void>
) {
  const modal = dialog('Guideline presets', true),
    list = el('div'),
    navigation = el('div', 'panel-actions');
  const edit = (preset?: GuidelinePreset, duplicate = false) => {
    const form = dialog(preset && !duplicate ? 'Edit guideline preset' : 'Create guideline preset', true);
    const name = input(preset ? preset.name + (duplicate ? ' copy' : '') : ''),
      guidelines = structuredClone(preset?.guidelines ?? current);
    const nodes = new Map<ProseKey, HTMLElement>();
    const history = emptyPolicyHistory(),
      holder: Policy = {
        policy_id: 'preset-draft',
        name: '',
        revision: 0,
        scope: 'project',
        scope_id: null,
        active: true,
        entries: [],
        guidelines
      };
    form.append(field('Preset name', name));
    for (const [key, label] of sections) {
      const prose = policyProse(guidelines[key], '', guidelines.prose_marks?.[key]);
      nodes.set(key, prose);
      form.append(field(label, prose));
      bindPolicyText(
        prose,
        ['guidelines', key],
        (text, beforeFocus, afterFocus, group, marks) => {
          changePolicyFields(
            holder,
            history,
            [
              {path: ['guidelines', key], after: text},
              {path: ['guidelines', 'prose_marks', key], after: marks?.length ? marks : null}
            ],
            label,
            {beforeFocus, afterFocus, group}
          );
        },
        () => {},
        label
      );
    }
    const travel = (direction: 'undo' | 'redo') => {
      if (policyComposing() || !movePolicyHistory(holder, history, direction)) return;
      for (const [key, node] of nodes) {
        renderText(node, guidelines[key], guidelines.prose_marks?.[key]);
        if (/[\r\n]$/.test(guidelines[key])) node.append(el('br'));
      }
      if (history.focus) restorePolicyFocus(form, history.focus);
    };
    form.addEventListener('keydown', event => {
      if (!(event.metaKey || event.ctrlKey) || event.altKey || event.isComposing || policyComposing()) return;
      const key = event.key.toLowerCase();
      if (key === 'z' || key === 'y') {
        event.preventDefault();
        event.stopPropagation();
        travel(key === 'y' || event.shiftKey ? 'redo' : 'undo');
      }
    });
    form.append(
      button('Undo preset prose', () => travel('undo'), 'quiet'),
      button('Redo preset prose', () => travel('redo'), 'quiet')
    );
    const editing = !!preset && !duplicate,
      id = editing ? preset.preset_id : operation();
    let version = editing ? preset.entity_version : 0;
    const put = async () => {
      if (policyComposing()) throw new Error('Finish composing the current text before saving the preset.');
      for (const [key, node] of nodes) guidelines[key] = readText(node);
      const saved = await api<GuidelinePreset>(`/guideline-presets/${id}`, 'PUT', {
        operation_id: operation(),
        expected_version: version,
        name: name.value,
        guidelines,
        active: preset?.active ?? true
      });
      version = saved.entity_version;
    };
    // A new preset is created on purpose; an existing one saves as you type (H2).
    if (!editing)
      form.append(
        button(
          'Create guideline preset',
          async () => {
            await put();
            form.close();
            await load();
          },
          'primary'
        )
      );
    else {
      autosave([form], put, {
        delay: 900,
        valid: () => !!name.value.trim() && !policyComposing(),
        invalid: 'a preset needs a name.',
        within: form
      });
      form.addEventListener('close', () => void load().catch(() => {}));
    }
  };
  const load = async (before = 0) => {
    const page = await api<{items: GuidelinePreset[]; next_before: number | null}>(
      `/guideline-presets?before=${before}`
    );
    list.replaceChildren();
    navigation.replaceChildren();
    for (const preset of page.items) {
      const card = el('section', 'completion-card');
      card.append(
        el('h3', '', preset.name),
        el('small', 'muted', `Revision ${preset.entity_version} · ${preset.active ? 'active' : 'retired'}`)
      );
      card.append(
        button(
          'Compare and apply preset',
          () => {
            const preview = dialog('Review guideline preset', true),
              columns = el('div', 'completion-comparison');
            for (const [heading, value] of [
              ['Current draft', current],
              [preset.name, preset.guidelines]
            ] as const) {
              const side = el('section');
              side.append(el('h3', '', heading));
              for (const [key, label] of sections) {
                const prose = el('div', 'completion-prose');
                renderText(prose, value[key] || 'Empty', value.prose_marks?.[key]);
                side.append(el('h4', '', label), prose);
              }
              columns.append(side);
            }
            preview.append(
              columns,
              button(
                'Apply preset to draft',
                async () => {
                  await apply(preset);
                  preview.close();
                  modal.close();
                },
                'primary'
              )
            );
          },
          'quiet'
        ),
        button('Edit preset', () => edit(preset), 'quiet'),
        button('Duplicate preset', () => edit(preset, true), 'quiet'),
        button(
          'Export preset',
          () => download(preset.name, {schema_version: 1, name: preset.name, guidelines: preset.guidelines}),
          'quiet'
        ),
        button(
          preset.active ? 'Retire preset' : 'Reactivate preset',
          async () => {
            await api(`/guideline-presets/${preset.preset_id}`, 'PUT', {
              operation_id: operation(),
              expected_version: preset.entity_version,
              name: preset.name,
              guidelines: preset.guidelines,
              active: !preset.active
            });
            await load(before);
          },
          'quiet'
        )
      );
      list.append(card);
    }
    if (before) navigation.append(button('Newest presets', () => load(), 'quiet'));
    if (page.next_before !== null)
      navigation.append(button('Older presets', () => load(page.next_before!), 'quiet'));
    if (!page.items.length) list.append(el('p', 'muted', 'No presets.'));
  };
  const file = input();
  file.type = 'file';
  file.accept = '.json,application/json';
  modal.append(
    button('Create preset from current draft', () => edit(), 'primary'),
    field('Import guideline preset JSON', file),
    button(
      'Import preset',
      async () => {
        if (!file.files?.[0]) throw new Error('Choose a preset JSON file.');
        const raw = new TextDecoder('utf-8', {fatal: true, ignoreBOM: true}).decode(
          await file.files[0].arrayBuffer()
        );
        await api('/guideline-presets/import', 'POST', {
          operation_id: operation(),
          text: raw,
          filename: file.files[0].name
        });
        await load();
      },
      'quiet'
    ),
    list,
    navigation
  );
  await load();
}

export async function policyRecoveryHistory(
  projectId: string,
  editionId: string,
  previewPolicy: (root: HTMLElement, policy: Policy) => void,
  recovered: (draft: PolicyDraft) => Promise<void>
) {
  const modal = dialog('Recovery history', true),
    list = el('div'),
    navigation = el('div', 'panel-actions'),
    checkpoints = el('div'),
    preview = el('div');
  modal.append(
    el('p', 'muted', 'Recovery creates a new draft. Window undo history is separate.'),
    list,
    navigation,
    checkpoints,
    preview
  );
  const showCheckpoints = async (draftId: string, before = 0) => {
    const page = await api<{
      current_version: number;
      items: {event_sequence: number; draft_sequence: number; record_id: string; created_at: string}[];
      next_before: number | null;
    }>(`/policy-drafts/${draftId}/checkpoints?before=${before}`);
    checkpoints.replaceChildren();
    preview.replaceChildren();
    for (const item of page.items)
      checkpoints.append(
        button(
          `Saved changes ${item.draft_sequence} · ${when(item.created_at)}`,
          async () => {
            const draft = await api<PolicyDraft>(`/policy-drafts/${draftId}/checkpoints/${item.record_id}`);
            if (!modal.isConnected) return;
            preview.replaceChildren();
            previewPolicy(preview, draft.policy);
            preview.append(
              button(
                'Recover these changes',
                async () => {
                  const copy = await api<PolicyDraft>(
                    `/policy-drafts/${draftId}/recover-checkpoint`,
                    'POST',
                    {
                      operation_id: operation(),
                      client_id: clientId,
                      project_id: projectId,
                      translation_edition_id: editionId,
                      record_id: item.record_id,
                      expected_version: page.current_version
                    }
                  );
                  await recovered(copy);
                  modal.close();
                },
                'primary'
              )
            );
          },
          'quiet'
        )
      );
    if (before) checkpoints.append(button('Newest', () => showCheckpoints(draftId), 'quiet'));
    if (page.next_before !== null)
      checkpoints.append(button('Older', () => showCheckpoints(draftId, page.next_before!), 'quiet'));
  };
  const load = async (before = 0) => {
    const page = await api<{
      items: {id: string; name: string; state: string; entry_count: number; updated_at: string}[];
      next_before: number | null;
    }>(`/editions/${editionId}/policy-recovery-history?before=${before}`);
    list.replaceChildren();
    navigation.replaceChildren();
    for (const item of page.items)
      list.append(
        button(
          `${item.name} · ${item.state} · ${item.entry_count} terms`,
          () => showCheckpoints(item.id),
          'quiet'
        )
      );
    if (before) navigation.append(button('Newest draft histories', () => load(), 'quiet'));
    if (page.next_before !== null)
      navigation.append(button('Older draft histories', () => load(page.next_before!), 'quiet'));
    if (!page.items.length) list.append(el('p', 'muted', 'No earlier changes.'));
  };
  await load();
}

export interface PolicyImpact {
  project_id: string;
  project_title: string;
  translation_edition_id: string;
  edition_name: string;
  source_edition_id: string;
  text_version_id: string;
  segment_id: number;
  revision: number;
  source_text: string;
  source_sha256: string;
  target_text: string;
  retained_policy_ref: string;
  outdated: boolean;
  conflicts: {message: string}[];
  occurrences: {term: string; start: number; end: number}[];
}
export async function policyImpact(policy: Policy, navigate: (impact: PolicyImpact) => Promise<void>) {
  const modal = dialog('Affected passages', true),
    list = el('div'),
    status = el('p', 'muted'),
    nav = el('div', 'panel-actions');
  modal.append(
    el('p', 'muted', 'Passages translated under an earlier glossary or guidelines.'),
    status,
    list,
    nav
  );
  const load = async (after?: {after_edition: string; after_segment: number}) => {
    const params = new URLSearchParams({expected_revision: String(policy.revision)});
    if (after) {
      params.set('after_edition', after.after_edition);
      params.set('after_segment', String(after.after_segment));
    }
    const page = await api<{
      items: PolicyImpact[];
      scanned: number;
      checked_at: string;
      next: {after_edition: string; after_segment: number} | null;
    }>(`/policies/${policy.policy_id}/impact-page?${params}`);
    if (!modal.isConnected) return;
    list.replaceChildren();
    nav.replaceChildren();
    status.textContent = `${page.items.length} affected passages among ${page.scanned} checked on this page · live check ${page.checked_at}`;
    for (const item of page.items) {
      const card = el('section', 'completion-card');
      card.append(
        el('h3', '', `${item.project_title} · ${item.edition_name} · passage ${item.segment_id}`),
        el('p', 'tibetan completion-prose', item.source_text),
        el('p', 'completion-prose', item.target_text),
        el(
          'small',
          'muted',
          `Accepted revision ${item.revision} · ${item.outdated ? 'glossary review required' : 'conflicts with the glossary'}`
        )
      );
      if (item.occurrences.length)
        card.append(
          el('p', 'muted', item.occurrences.map(hit => `${hit.term} [${hit.start}, ${hit.end})`).join(' · '))
        );
      for (const conflict of item.conflicts) card.append(el('p', 'finding', conflict.message));
      card.append(
        button(
          'Open affected passage',
          async () => {
            modal.close();
            await navigate(item);
          },
          'quiet'
        )
      );
      list.append(card);
    }
    if (!page.items.length) list.append(el('p', 'muted', 'No affected passages on this page.'));
    if (after) nav.append(button('Restart impact scan', () => load(), 'quiet'));
    if (page.next) nav.append(button('Check next passages', () => load(page.next!), 'quiet'));
  };
  await load();
}
