import {glossaryColumns, glossaryFields} from './glossary_data';
import {api, button, dialog, el, field, input, notify, operation, report, select} from './client';
import type {Edition, GlossaryEntry, Policy} from './types';

type Source = {
  source_id: string;
  columns: string[];
  name: string;
  row_count: number;
  guidelines: Policy['guidelines'] | null;
  sample: Record<string, unknown>[];
};
type Preview = {
  preview_id: string;
  policy_id: string;
  name: string;
  row_count: number;
  import_count: number;
  skipped_count: number;
  errors_count: number;
  duplicates_count: number;
  conflicts_count: number;
  unmapped_columns: string[];
  guidelines: Policy['guidelines'];
  errors: {row: number; message: string}[];
  duplicates: {row: number; headword: string; identical: boolean}[];
  conflicts: {headword: string; edition_name?: string; message: string}[];
};
const columns = [
  ['headword', 'Tibetan term'],
  ['preferred', 'Preferred translation'],
  ['entry_id', 'Entry ID'],
  ['language', 'Target language'],
  ['aliases', 'Aliases'],
  ['allowed', 'Allowed renderings'],
  ['discouraged', 'Discouraged renderings'],
  ['definition', 'Definition'],
  ['context', 'Usage context'],
  ['rationale', 'Rationale'],
  ['grammatical_forms', 'Allowed grammatical forms'],
  ['related_entries', 'Related entries'],
  ['status', 'Status and open questions'],
  ['phonetic', 'Phonetic exception'],
  ['mandatory', 'Mandatory rendering'],
  ['active', 'Active term'],
  ['references', 'References (JSON)'],
  ['reference_title', 'Reference title'],
  ['reference_author', 'Reference author'],
  ['reference_url', 'Reference URL'],
  ['reference_locator', 'Reference locator'],
  ['reference_passage', 'Referenced passage']
] as const;

/** Import collection; `policies` are the collections an import can add to. */
export function importPolicies(
  projectId: string,
  edition: Edition,
  policies: Pick<Policy, 'policy_id' | 'name' | 'scope' | 'scope_id'>[],
  saved: (policy: Policy) => Promise<void>
) {
  const modal = dialog('Import glossary or guidelines', true);
  const sourceForm = el('details', 'control-group');
  sourceForm.open = true;
  sourceForm.append(el('summary', '', '1 · Choose the input'));
  const format = select(
    [
      {value: 'csv', label: 'CSV'},
      {value: 'tsv', label: 'TSV'},
      {value: 'json', label: 'JSON'}
    ],
    'csv'
  );
  const file = input();
  file.type = 'file';
  file.accept = '.csv,.tsv,.json,text/csv,text/tab-separated-values,application/json';
  const text = el('textarea', 'import-text');
  let raw = '',
    filename = 'Pasted glossary',
    sourceGeneration = 0,
    fileLoading = false;
  const mappingRoot = el('section'),
    results = el('section', 'import-results');
  let currentSource: Source | null = null;
  const clear = () => {
    fileLoading = false;
    sourceGeneration++;
    currentSource = null;
    mappingRoot.replaceChildren();
    results.replaceChildren();
  };
  text.oninput = () => {
    raw = text.value;
    filename = 'Pasted glossary';
    clear();
  };
  format.onchange = clear;
  file.onchange = async () => {
    const chosen = file.files?.[0];
    if (!chosen) return;
    const generation = ++sourceGeneration;
    fileLoading = true;
    currentSource = null;
    mappingRoot.replaceChildren();
    results.replaceChildren();
    try {
      const value = new TextDecoder('utf-8', {fatal: true, ignoreBOM: true}).decode(
        await chosen.arrayBuffer()
      );
      if (generation !== sourceGeneration || !modal.isConnected) return;
      raw = value;
      text.value = value;
      filename = chosen.name;
      format.value = chosen.name.toLowerCase().endsWith('.json')
        ? 'json'
        : chosen.name.toLowerCase().endsWith('.tsv')
          ? 'tsv'
          : 'csv';
      clear();
    } catch {
      if (generation === sourceGeneration) fileLoading = false;
      report(new Error('The file must contain valid UTF-8 text.'));
    }
  };
  sourceForm.append(
    field('Import format', format),
    field('Glossary file', file),
    field(
      'Paste glossary data',
      text,
      'UTF-8 CSV/TSV with a header, a JSON array of entry objects, or an exported Kanava collection.'
    ),
    button(
      'Inspect input',
      async () => {
        if (fileLoading) throw new Error('The selected file is still being read.');
        const generation = ++sourceGeneration;
        const source = await api<Source>('/policy-imports/sources', 'POST', {
          text: raw,
          format: format.value,
          filename
        });
        if (generation !== sourceGeneration || !modal.isConnected) return;
        currentSource = source;
        sourceForm.open = false;
        mappingRoot.replaceChildren();
        results.replaceChildren();
        mapping(source);
      },
      'primary'
    )
  );
  modal.append(sourceForm, mappingRoot, results);

  function mapping(source: Source) {
    const name = input(source.name || 'Imported glossary');
    const scope = select(
      [
        {value: 'global', label: 'Library collection'},
        {value: 'project', label: 'This project'},
        {value: 'edition', label: 'This translation edition'}
      ],
      'project'
    );
    const destination = select(
      [
        {value: '', label: 'Create a new collection'},
        ...policies.map(p => ({value: p.policy_id, label: `Add to ${p.name}`}))
      ],
      ''
    );
    const language = input(edition.target_language);
    const duplicates = select(
      [
        {value: 'skip_identical', label: 'Skip identical entries'},
        {value: 'keep', label: 'Keep distinct entries, report duplicates'},
        {value: 'reject', label: 'Reject duplicate terms'}
      ],
      'skip_identical'
    );
    const guidelines = input();
    guidelines.type = 'checkbox';
    guidelines.checked = source.guidelines !== null;
    guidelines.disabled = source.guidelines === null;
    const map = new Map<string, HTMLSelectElement>();
    const required = el('div', 'import-mapping');
    const optional = el('details', 'control-group');
    optional.append(el('summary', '', 'Additional fields'));
    const optionalGrid = el('div', 'import-mapping');
    optional.append(optionalGrid);
    for (const [key, label] of columns) {
      const control = select(
        [
          {value: '', label: key === 'entry_id' ? 'Generate stable IDs' : 'Not mapped'},
          ...source.columns.map(column => ({value: column, label: column}))
        ],
        source.columns.find(
          column =>
            column.toLowerCase() === key ||
            (glossaryFields.indexOf(key as (typeof glossaryFields)[number]) >= 0 &&
              column === glossaryColumns[glossaryFields.indexOf(key as (typeof glossaryFields)[number])])
        ) ?? ''
      );
      map.set(key, control);
      (key === 'headword' || key === 'preferred' ? required : optionalGrid).append(
        field(`Map ${label}`, control)
      );
    }
    const sample = el('details', 'control-group');
    sample.append(el('summary', '', `${source.row_count} input rows · inspect sample`));
    const table = el('table', 'import-table');
    const heading = el('tr');
    for (const column of source.columns) heading.append(el('th', '', column));
    table.append(heading);
    for (const row of source.sample) {
      const tr = el('tr');
      for (const column of source.columns)
        tr.append(
          el(
            'td',
            '',
            typeof row[column] === 'string' ? (row[column] as string) : JSON.stringify(row[column] ?? '')
          )
        );
      table.append(tr);
    }
    const tableWrap = el('div', 'import-table-wrap');
    tableWrap.append(table);
    sample.append(tableWrap);
    let generation = 0;
    const changed = () => {
      generation++;
      results.replaceChildren();
    };
    for (const node of [name, scope, language, duplicates, guidelines, ...map.values()])
      node.addEventListener('input', changed);
    destination.onchange = () => {
      const old = policies.find(p => p.policy_id === destination.value);
      scope.disabled = !!old;
      name.disabled = !!old;
      name.value = old?.name ?? source.name;
      scope.value = old?.scope ?? 'project';
      guidelines.checked = !old && source.guidelines !== null;
      changed();
    };
    const configuration = () => {
      const old = policies.find(p => p.policy_id === destination.value);
      return {
        source_id: source.source_id,
        name: name.value,
        scope: scope.value,
        scope_id:
          old?.scope_id ??
          (scope.value === 'global'
            ? null
            : scope.value === 'project'
              ? projectId
              : edition.translation_edition_id),
        policy_id: destination.value || null,
        language: language.value,
        mapping: Object.fromEntries(
          [...map].filter(([, node]) => node.value).map(([key, node]) => [key, node.value])
        ),
        duplicates: duplicates.value,
        include_guidelines: guidelines.checked
      };
    };
    mappingRoot.append(
      el('h3', '', '2 · Map and review'),
      sample,
      field('Import destination', destination),
      field('Imported collection name', name),
      field('Import into', scope),
      field('Default target language', language),
      required,
      optional,
      field('Duplicate handling', duplicates),
      field(
        'Use imported guideline sections',
        guidelines,
        'For an existing collection, this replaces its guideline sections only when selected.'
      ),
      el('p', 'muted', 'List fields accept JSON arrays or semicolon-separated values.')
    );
    mappingRoot.append(
      button(
        'Preview import',
        async () => {
          const version = ++generation;
          const config = configuration();
          // Invalidate the old acceptance surface immediately, before awaiting the new preview.
          results.replaceChildren(el('p', 'muted', 'Generating import preview…'));
          const preview = await api<Preview>('/policy-imports/previews', 'POST', config);
          if (
            !modal.isConnected ||
            currentSource !== source ||
            version !== generation ||
            JSON.stringify(config) !== JSON.stringify(configuration())
          )
            return;
          optional.open = false;
          results.replaceChildren();
          results.append(
            el('h3', '', '3 · Accept the reviewed import'),
            el(
              'p',
              '',
              `${preview.name}: ${preview.import_count} entries to import, ${preview.skipped_count} identical entries skipped. ${preview.errors_count} invalid rows, ${preview.duplicates_count} duplicate terms, ${preview.conflicts_count} glossary conflicts.`
            )
          );
          if (preview.unmapped_columns.length)
            results.append(el('p', 'muted', `Unmapped columns: ${preview.unmapped_columns.join(', ')}`));
          for (const error of preview.errors)
            results.append(el('p', 'finding', `Row ${error.row}: ${error.message}`));
          for (const duplicate of preview.duplicates)
            results.append(
              el(
                'p',
                'finding',
                `Row ${duplicate.row}: ${duplicate.headword} · ${duplicate.identical ? 'identical entry' : 'same term, language and context'}`
              )
            );
          for (const conflict of preview.conflicts)
            results.append(
              el(
                'p',
                'finding',
                `${conflict.headword}${conflict.edition_name ? ' · ' + conflict.edition_name : ''}: ${conflict.message}`
              )
            );
          const reportLink = el('a', '', 'Download complete import report');
          reportLink.href = `/api/policy-imports/previews/${preview.preview_id}/report`;
          reportLink.download = 'kanava-import-report.json';
          results.append(reportLink);
          const guidelinePreview = el('details', 'control-group');
          guidelinePreview.append(el('summary', '', 'Resulting guideline sections'));
          for (const [key, value] of Object.entries(preview.guidelines))
            guidelinePreview.append(el('h4', '', key), el('p', 'policy-prose', value || 'Empty'));
          results.append(guidelinePreview);
          const rows = el('div', 'import-preview-rows');
          results.append(rows);
          const load = async (after = 0) => {
            const page = await api<{
              items: {row: number; state: string; entry?: GlossaryEntry; message?: string}[];
              next_after: number | null;
            }>(`/policy-imports/previews/${preview.preview_id}/rows?after=${after}`);
            if (!modal.isConnected || version !== generation) return;
            for (const row of page.items) {
              const item = el('details', 'glossary-entry');
              item.append(
                el(
                  'summary',
                  '',
                  `Row ${row.row} · ${row.state}: ${row.entry?.headword ?? row.message ?? ''}${row.entry ? ' → ' + row.entry.preferred : ''}`
                )
              );
              if (row.entry)
                for (const [key, label] of columns.filter(([key]) => !key.startsWith('reference_'))) {
                  const value = row.entry[key as keyof GlossaryEntry];
                  item.append(
                    el(
                      'p',
                      'policy-prose',
                      `${label}: ${typeof value === 'string' ? value : JSON.stringify(value)}`
                    )
                  );
                }
              rows.append(item);
            }
            if (page.next_after !== null) {
              const more = button(
                'More preview rows',
                async () => {
                  await load(page.next_after!);
                  more.remove();
                },
                'quiet'
              );
              rows.append(more);
            }
          };
          const acknowledgement = input();
          acknowledgement.type = 'checkbox';
          const needsAcknowledgement = preview.duplicates_count > 0 || preview.conflicts_count > 0;
          const acceptId = operation();
          const accept = button(
            'Accept import',
            async () => {
              if (
                !modal.isConnected ||
                currentSource !== source ||
                version !== generation ||
                JSON.stringify(config) !== JSON.stringify(configuration())
              )
                throw new Error('The import preview changed. Review the current preview before accepting.');
              results.inert = true;
              mappingRoot.inert = true;
              sourceForm.inert = true;
              try {
                const result = await api<{policy: Policy}>(
                  `/policy-imports/previews/${preview.preview_id}/accept`,
                  'POST',
                  {acknowledge_findings: acknowledgement.checked},
                  acceptId
                );
                await saved(result.policy);
                modal.close();
                notify(`Imported ${preview.import_count} entries into ${result.policy.name}.`);
              } finally {
                results.inert = false;
                mappingRoot.inert = false;
                sourceForm.inert = false;
              }
            },
            'primary'
          );
          const canAccept = () => {
            accept.disabled = preview.errors_count > 0 || (needsAcknowledgement && !acknowledgement.checked);
          };
          acknowledgement.onchange = canAccept;
          canAccept();
          if (needsAcknowledgement)
            results.append(field('I reviewed the duplicate and conflict report', acknowledgement));
          results.append(accept);
          await load();
          if (modal.isConnected && version === generation) results.scrollIntoView({block: 'start'});
        },
        'primary'
      )
    );
  }
}
