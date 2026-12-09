import {
  actionBar,
  api,
  button,
  details,
  clientId,
  el,
  field,
  input,
  notify,
  operation,
  report,
  select,
  sessionEnded
} from './client';
import {when} from './dates';
import type {DictionaryEntry, DictionaryOverview} from './types';
import {mountDictionaryAccess} from './dictionary_access';
import {mountConcordanceSources} from './concordance_sources';

const bytes = (value: number) =>
  value >= 1024 * 1024 ? `${(value / 1024 / 1024).toFixed(1)} MiB` : `${Math.round(value / 1024)} KiB`;
/** What installing these sources downloads: those of them not installed yet (coherence review W6). */
export function missingBytes(overview: DictionaryOverview, labels: Iterable<string>) {
  const chosen = new Set(labels);
  return overview.sources
    .filter(source => chosen.has(source.label) && source.state !== 'installed')
    .reduce((sum, source) => sum + source.download_bytes, 0);
}
/** One name for the install action wherever it is offered (the catalogue and the Words tab), with its download size. */
export const installLabel = (size: number) =>
  size ? `Install selected dictionaries (${bytes(size)})` : 'Install selected dictionaries';

export function dictionaryEntry(entry: DictionaryEntry) {
  const article = el('article', 'dictionary-entry');
  article.append(
    el('p', 'eyebrow', entry.source_title),
    el('h3', 'tibetan dictionary-headword', entry.headword)
  );
  const definition = el('div', 'dictionary-definition');
  const mixedText = (text: string, parent: HTMLElement) => {
    for (const part of text.split(/([\u0F00-\u0FFF]+(?:\s+[\u0F00-\u0FFF]+)*)/u)) {
      if (/[\u0F00-\u0FFF]/u.test(part)) {
        const span = el('span', 'dictionary-tibetan', part);
        span.lang = 'bo';
        parent.append(span);
      } else parent.append(document.createTextNode(part));
    }
  };
  if (/<(?:p|br|strong|em|b|i|ul|li|a)\b/i.test(entry.description)) {
    const parsed = el('template');
    parsed.innerHTML = entry.description;
    const copy = (node: Node, parent: HTMLElement) => {
      if (node.nodeType === Node.TEXT_NODE) {
        mixedText(node.textContent ?? '', parent);
        return;
      }
      if (
        !(node instanceof HTMLElement) ||
        ['SCRIPT', 'STYLE', 'IFRAME', 'OBJECT', 'SVG', 'MATH', 'TEMPLATE'].includes(node.tagName)
      )
        return;
      const allowed = [
        'P',
        'BR',
        'B',
        'STRONG',
        'I',
        'EM',
        'UL',
        'OL',
        'LI',
        'SUP',
        'SUB',
        'BLOCKQUOTE'
      ].includes(node.tagName);
      let target = parent;
      if (allowed) {
        target = document.createElement(node.tagName.toLowerCase());
        parent.append(target);
      }
      if (node.tagName === 'A') {
        const href = node.getAttribute('href') ?? '';
        if (/^https?:\/\//i.test(href)) {
          const link = el('a');
          link.href = href;
          link.target = '_blank';
          link.rel = 'noopener noreferrer';
          parent.append(link);
          target = link;
        }
      }
      for (const child of node.childNodes) copy(child, target);
    };
    for (const child of parsed.content.childNodes) copy(child, definition);
  } else mixedText(entry.description, definition);
  const expand = button(
    'Read full entry',
    () => {
      const expanded = definition.classList.toggle('expanded');
      expand.textContent = expanded ? 'Collapse entry' : 'Read full entry';
      expand.setAttribute('aria-expanded', String(expanded));
    },
    'quiet'
  );
  expand.setAttribute('aria-expanded', 'false');
  article.append(definition, expand);
  const provenance = el('details', 'dictionary-provenance');
  provenance.append(
    el('summary', '', 'Source version and original entry'),
    el('p', 'muted', `Entry ${entry.entry_number} · ${entry.data_revision}`),
    el('code', 'resource-hash', entry.data_sha256),
    el('pre', 'dictionary-raw', entry.description)
  );
  article.append(provenance);
  return article;
}

/** The dictionary catalogue: which Padma sources are installed, selected and current. Lookups happen in the passage inspector's Words tab. */
export class DictionaryPane {
  async mount(container: HTMLElement) {
    let overview = await api<DictionaryOverview>('/dictionaries');
    if (!container.isConnected) return;
    let selected = new Set(overview.preferences.data.selected_sources ?? overview.sources.map(s => s.label));
    let preferenceVersion = overview.preferences.version;
    let saves = Promise.resolve();
    const resourceArea = el('section', 'dictionary-resources');
    const sourceSummary = el('h3', 'pane-section-label dictionary-sources-summary');
    const resourceBody = el('div');
    const taskDetails = el('details', 'resource-tasks');
    const taskSummary = el('summary');
    const tasks = el('section');
    taskDetails.append(taskSummary, tasks);
    resourceArea.append(sourceSummary, resourceBody);
    container.append(
      el('p', 'muted', 'The Words tab searches installed Padma sources.'),
      resourceArea,
      taskDetails
    );
    await mountDictionaryAccess(container);
    mountConcordanceSources(container);
    const savePreferences = () => {
      saves = saves
        .catch(() => {})
        .then(async () => {
          const result = await api<{version: number}>('/settings/global/dictionary_preferences', 'PUT', {
            expected_version: preferenceVersion,
            data: {schema_version: 1, selected_sources: [...selected], mode: overview.preferences.data.mode}
          });
          preferenceVersion = result.version;
        });
      void saves.catch(report);
    };
    const sourceRows = new Map<string, HTMLInputElement>();
    let install: HTMLButtonElement | null = null;
    // One line for the list (cohesion C18): Sources is the project's Tibetan; these are dictionaries.
    const updateSummary = () => {
      sourceSummary.textContent = `Dictionaries · ${overview.sources.length} available · ${selected.size} selected · ${overview.sources.filter(s => s.state === 'installed').length} installed`;
      if (install) install.textContent = installLabel(missingBytes(overview, selected));
    };
    const renderSources = () => {
      const openRows = new Set(
        Array.from(
          resourceBody.querySelectorAll<HTMLDetailsElement>('details[data-resource-label][open]')
        ).map(node => node.dataset.resourceLabel)
      );
      const versionChoices = new Map(
        Array.from(resourceBody.querySelectorAll<HTMLSelectElement>('select[data-resource-label]')).map(
          node => [node.dataset.resourceLabel, node.value]
        )
      );
      resourceBody.replaceChildren();
      sourceRows.clear();
      updateSummary();
      resourceBody.append(details([`Catalog ${overview.catalog.commit}`]));
      // The list's actions, above the 21 rows they act on (no scrolling to the end to install): choosing, then installing.
      const bulk = actionBar(
        button(
          'Select all',
          () => {
            selected = new Set(overview.sources.map(s => s.label));
            for (const checkbox of sourceRows.values()) checkbox.checked = true;
            updateSummary();
            savePreferences();
          },
          'quiet'
        ),
        button(
          'Select none',
          () => {
            selected.clear();
            for (const checkbox of sourceRows.values()) checkbox.checked = false;
            updateSummary();
            savePreferences();
          },
          'quiet'
        ),
        button(
          'Check catalog updates',
          async () => {
            await api('/dictionaries/refresh', 'POST');
            await poll(true);
          },
          'quiet'
        ),
        (install = button(
          installLabel(missingBytes(overview, selected)),
          async () => {
            if (!selected.size) throw new Error('Select at least one dictionary source.');
            await api('/dictionaries/install', 'POST', {
              catalog_id: overview.catalog.catalog_id,
              labels: [...selected]
            });
            await poll(true);
          },
          'primary'
        ))
      );
      resourceBody.append(bulk);
      const obsolete = [...selected].filter(
        label => !overview.sources.some(source => source.label === label)
      );
      if (obsolete.length)
        resourceBody.append(
          el(
            'p',
            'finding',
            'Saved sources no longer in this catalog: ' +
              obsolete.join(', ') +
              '. Choose an earlier catalog or update the selection.'
          )
        );
      if (overview.catalogs.length > 1) {
        const catalogs = select(
          overview.catalogs.map(c => ({label: `Catalog from ${when(c.created_at)}`, value: c.catalog_id})),
          overview.catalog.catalog_id
        );
        resourceBody.append(
          field('Catalog', catalogs),
          button(
            'Use this catalog',
            async () => {
              await api(`/dictionaries/catalogs/${catalogs.value}/select`, 'POST', {
                expected_version: overview.catalog_version
              });
              await poll(true);
            },
            'quiet'
          )
        );
      }
      for (const source of overview.sources) {
        const row = el('article', 'dictionary-source');
        const check = input();
        check.type = 'checkbox';
        check.checked = selected.has(source.label);
        check.setAttribute('aria-label', source.title);
        sourceRows.set(source.label, check);
        check.onchange = () => {
          if (check.checked) selected.add(source.label);
          else selected.delete(source.label);
          updateSummary();
          savePreferences();
        };
        const label = el('label', 'dictionary-source-name');
        label.append(check, el('span', '', source.title));
        const only = button(
          'Only',
          () => {
            selected = new Set([source.label]);
            for (const [name, checkbox] of sourceRows) checkbox.checked = name === source.label;
            updateSummary();
            savePreferences();
          },
          'quiet'
        );
        only.setAttribute('aria-label', 'Only ' + source.title);
        const heading = el('div', 'panel-actions');
        heading.append(label, el('span', 'spacer'), only);
        row.append(
          heading,
          el(
            'small',
            'muted',
            `${source.state === 'missing' ? 'not installed' : source.state} · ${source.resource ? source.resource.entry_count.toLocaleString() + ' entries' : bytes(source.download_bytes)}`
          )
        );
        if (source.error) row.append(el('p', 'finding', source.error.message));
        // Other dictionaries by the titles their rows show, never their catalogue labels (#428).
        const twins = source.identical_catalog_sources.map(
          label => overview.sources.find(other => other.label === label)?.title ?? label.replaceAll('_', ' ')
        );
        if (twins.length)
          row.append(
            el(
              'p',
              'finding',
              `Upstream file is identical to ${twins.length < 2 ? twins[0] : `${twins.slice(0, -1).join(', ')} and ${twins.at(-1)}`}.`
            )
          );
        const details = el('details');
        details.dataset.resourceLabel = source.label;
        details.open = openRows.has(source.label);
        details.append(el('summary', '', 'Versions and import'));
        const file = input();
        file.type = 'file';
        file.accept = '.csv,.tsv,.zip';
        file.setAttribute('aria-label', 'Import ' + source.title);
        file.onchange = () =>
          void (async () => {
            const picked = file.files?.[0];
            if (!picked) return;
            file.disabled = true;
            try {
              const response = await fetch(
                `/api/dictionaries/${source.label}/import?catalog_id=${overview.catalog.catalog_id}`,
                {
                  method: 'POST',
                  headers: {
                    'Content-Type': 'application/octet-stream',
                    'X-Kanava-Client': clientId,
                    'X-Operation-Id': operation(),
                    'X-Kanava-Filename': encodeURIComponent(picked.name)
                  },
                  body: picked
                }
              );
              if (response.status === 401) sessionEnded();
              if (!response.ok) throw new Error((await response.json()).message);
              notify('Dictionary import queued.');
              await poll(true);
            } finally {
              file.disabled = false;
            }
          })().catch(report);
        details.append(
          field(
            'Import a local Padma file',
            file,
            'Tab-separated Tibetan and Description columns, or a ZIP containing one CSV.'
          )
        );
        if (source.versions.length) {
          const versions = select(
            source.versions.map(v => ({
              label: `${v.origin} · ${when(v.created_at)} · ${v.raw_sha256.slice(0, 8)}`,
              value: v.resource_id
            })),
            source.resource?.resource_id ?? source.versions[0].resource_id
          );
          versions.dataset.resourceLabel = source.label;
          const chosenVersion = versionChoices.get(source.label);
          if (source.versions.some(v => v.resource_id === chosenVersion)) versions.value = chosenVersion!;
          details.append(
            field('Version', versions),
            button(
              'Use this version',
              async () => {
                await api(`/dictionaries/${source.label}/select`, 'POST', {
                  catalog_id: overview.catalog.catalog_id,
                  resource_id: versions.value,
                  expected_version: source.binding_version
                });
                await poll(true);
              },
              'quiet'
            )
          );
        }
        row.append(details);
        resourceBody.append(row);
      }
    };
    const renderTasks = () => {
      const activeTasks = overview.tasks.filter(t =>
        ['queued', 'running', 'failed'].includes(t.state)
      ).length;
      taskSummary.textContent = `Resource activity · ${activeTasks ? activeTasks + ' active or needing attention' : 'up to date'}`;
      taskDetails.open = activeTasks > 0;
      tasks.replaceChildren();
      if (overview.worker_error) tasks.append(el('p', 'finding', overview.worker_error));
      for (const task of overview.tasks.slice(0, 5)) {
        const card = el('article', 'resource-task');
        card.append(
          el('p', 'eyebrow', `${task.action.replaceAll('_', ' ')} · ${task.state}`),
          el(
            'p',
            '',
            `${overview.sources.find(s => s.label === task.current_label)?.title ?? 'Catalog'} · ${task.stage.replaceAll('_', ' ')}`
          ),
          el(
            'small',
            'muted',
            `${Object.keys(task.completed).length} / ${task.labels.length || 1} complete${task.download_bytes ? ' · ' + bytes(task.download_bytes) + ' downloaded' : ''}${task.indexed_entries ? ' · ' + task.indexed_entries.toLocaleString() + ' indexed' : ''}`
          )
        );
        for (const failure of Object.values(task.failures)) card.append(el('p', 'finding', failure.message));
        if (task.error) card.append(el('p', 'finding', task.error.message));
        if (['queued', 'running'].includes(task.state))
          card.append(
            button(
              'Cancel resource task',
              async () => {
                await api(`/dictionaries/tasks/${task.task_id}/control`, 'POST', {action: 'cancel'});
                await poll(true);
              },
              'quiet'
            )
          );
        else if (['failed', 'cancelled'].includes(task.state))
          card.append(
            button(
              'Retry resource task',
              async () => {
                await api(`/dictionaries/tasks/${task.task_id}/control`, 'POST', {action: 'retry'});
                await poll(true);
              },
              'quiet'
            )
          );
        tasks.append(card);
      }
    };
    let timer: ReturnType<typeof setTimeout> | undefined;
    let sourceSignature = '';
    const poll = async (force = false) => {
      if (!container.isConnected || container.closest('[hidden]')) return;
      if (timer) clearTimeout(timer);
      overview = await api<DictionaryOverview>('/dictionaries');
      if (!container.isConnected) return;
      const signature = JSON.stringify(
        overview.sources.map(s => [s.label, s.state, s.binding_version, s.versions.length])
      );
      if (force || signature !== sourceSignature) {
        sourceSignature = signature;
        renderSources();
      }
      renderTasks();
      if (overview.tasks.some(t => ['queued', 'running'].includes(t.state)))
        timer = setTimeout(() => void poll().catch(report), 1000);
    };
    renderSources();
    renderTasks();
    await poll();
  }
}
