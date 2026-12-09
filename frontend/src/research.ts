import {dictionaryEntry} from './dictionaries';
import {stamped, timestamp} from './dates';
import {passageLabel, runState} from './labels';
import {ApiError, api, button, el, field, input, notify, report, select} from './client';
import type {
  CorpusEntry,
  DictionaryEntry,
  MemoryEntry,
  ResearchAction,
  ResearchDetail,
  ResearchHistory
} from './types';

interface Origin {
  projectId: string;
  editionId: string;
  segmentId: number;
  language: string;
  selectedText: string;
  side: 'source' | 'target';
  textVersionId: string;
  sourceFocusStart?: number;
  prepare: (action: ResearchAction) => Promise<void>;
  decide: (proposalId: string, decision: 'accept' | 'decline') => Promise<void>;
  reuse: (entry: MemoryEntry) => Promise<void>;
  navigate: (entry: MemoryEntry | CorpusEntry) => Promise<void>;
}
interface ConcordanceHit {
  tibetan: string;
  context_start: number;
  match_span: [number, number];
  locator: {
    path: string;
    first_line: number;
    last_line: number;
    file_url: string | null;
    first_source_page: string | null;
    last_source_page: string | null;
    metadata: {
      title?: string;
      title_bo?: string;
      title_en?: string;
      edition?: string;
      edition_id?: string;
      source?: {edition?: string; locator?: string; credit?: string; license?: string};
    };
  };
  changes?: {source_text: string; corpus_text: string; touches_focus: boolean}[];
}
interface ConcordanceResult {
  tests: {id: string; hits: ConcordanceHit[]; truncated: boolean}[];
}
/** One retained search (GET /concordance/history): what was asked and the answer as it was given. */
interface ConcordanceSearch {
  created_at: string;
  actor: string;
  status: number;
  format: string;
  request: {segment?: {segment_id: number}; focus?: string} | null;
  response: {tests?: {hits: ConcordanceHit[]}[]; message?: string} | null;
}
const commands: {value: ResearchAction; label: string}[] = [
  {value: 'keyword', label: 'Research keyword'},
  {value: 'suggest_translation', label: 'Suggest translation'},
  {value: 'lookup_word', label: 'Lookup word'},
  {value: 'find_examples', label: 'Find examples'},
  {value: 'explain_grammar', label: 'Explain grammar'}
];
export class ResearchPane {
  private positions = new Map<string, string>();
  mount(container: HTMLElement, origin: Origin) {
    const preview = el(
      'blockquote',
      origin.side === 'source' && origin.selectedText ? 'selection-preview tibetan' : 'selection-preview',
      origin.selectedText || 'Select words in this passage to research them.'
    );
    const actions = el('div', 'research-commands');
    const history = el('section', 'research-history');
    const modes = select(
      [
        {label: 'AI research', value: 'research'},
        {label: 'Translation memory', value: 'memory'},
        {label: 'Source corpus', value: 'corpus'},
        {label: 'Tibetan concordance', value: 'concordance'}
      ],
      'research'
    );
    modes.setAttribute('aria-label', 'Research mode');
    const content = el('div', 'research-content');
    container.append(preview, modes, content);
    const researchContent = el('div');
    researchContent.append(actions, history);
    content.append(researchContent);
    let timer: ReturnType<typeof setTimeout> | undefined;
    let latest: ResearchHistory[] = [];
    let showing = '';
    let renderVersion = 0;
    const key = origin.editionId + ':' + origin.segmentId;
    const show = async (id: string) => {
      const version = ++renderVersion;
      this.positions.set(key, id);
      const item = latest.find(v => v.request_id === id);
      if (!item) return;
      history.replaceChildren();
      const index = latest.indexOf(item);
      const navigation = el('div', 'panel-actions');
      const back = button('← Earlier', () => show(latest[index + 1].request_id), 'quiet');
      back.disabled = index >= latest.length - 1;
      const forward = button('Later →', () => show(latest[index - 1].request_id), 'quiet');
      forward.disabled = index <= 0;
      navigation.append(back, el('small', 'muted', `${latest.length - index} / ${latest.length}`), forward);
      history.append(
        navigation,
        el('h3', '', commands.find(v => v.value === item.action)?.label),
        stamped(el('small', 'muted'), item.created_at),
        el('p', 'research-status', runState(item.state))
      );
      if (item.error) {
        let message = item.error;
        try {
          message = JSON.parse(item.error).message;
        } catch {}
        history.append(el('p', 'finding', message));
      }
      if (item.job_id && item.state !== 'completed') {
        const controls = el('div', 'panel-actions');
        for (const action of ['running', 'queued'].includes(item.state) ? ['pause', 'cancel'] : ['resume'])
          controls.append(
            button(
              action[0].toUpperCase() + action.slice(1),
              async () => {
                await api(`/jobs/${item.job_id}/control`, 'POST', {action});
                showing = '';
                await refresh();
              },
              'quiet'
            )
          );
        history.append(controls);
      }
      if (item.result_id) {
        const detail = await api<ResearchDetail>(`/research/${item.result_id}`);
        if (version !== renderVersion) return;
        this.result(history, detail, origin, async () => {
          showing = '';
          await refresh();
        });
      }
    };
    const refresh = async () => {
      if (!container.isConnected || container.closest('[hidden]')) return;
      if (timer) clearTimeout(timer);
      latest = await api<ResearchHistory[]>(
        `/projects/${origin.projectId}/research?edition_id=${origin.editionId}&segment_id=${origin.segmentId}`
      );
      const selected = this.positions.get(key);
      const item = latest.find(v => v.request_id === selected) ?? latest[0];
      if (item) {
        const fingerprint = JSON.stringify(item);
        if (fingerprint !== showing) {
          showing = fingerprint;
          await show(item.request_id);
        }
      } else history.replaceChildren(el('p', 'muted', 'Research history will appear here.'));
      if (latest.some(v => ['queued', 'running'].includes(v.state)))
        timer = setTimeout(() => void refresh().catch(report), 1500);
    };
    for (const command of commands) {
      const run = button(
        command.label,
        async () => {
          run.disabled = true;
          try {
            await origin.prepare(command.value);
            this.positions.delete(key);
            showing = '';
            await refresh();
          } finally {
            run.disabled = !origin.selectedText;
          }
        },
        'research-command'
      );
      run.disabled = !origin.selectedText;
      actions.append(run);
    }
    modes.onchange = () => {
      content.replaceChildren();
      if (modes.value === 'research') {
        content.append(researchContent);
        void refresh().catch(report);
      } else if (modes.value === 'concordance') this.concordance(content, origin);
      else this.search(content, origin, modes.value === 'memory');
    };
    void refresh().catch(report);
  }
  private result(
    container: HTMLElement,
    detail: ResearchDetail,
    origin: Origin,
    reload: () => Promise<void>
  ) {
    const response = detail.result.response;
    container.append(
      el('p', 'eyebrow', response ? 'AI EXPLANATION' : 'LIBRARY EXAMPLES'),
      el('blockquote', detail.selection.side === 'source' ? 'tibetan' : '', detail.selection.selected_text)
    );
    if (response) {
      container.append(el('h3', '', response.title));
      for (const section of response.sections) {
        container.append(el('h4', '', section.heading), el('p', 'research-prose', section.text));
        if (section.reference_ids.length)
          container.append(el('small', 'muted', 'References: ' + section.reference_ids.join(', ')));
      }
      if (response.alternatives.length) {
        container.append(el('h4', '', 'Alternative readings'));
        for (const text of response.alternatives) container.append(el('p', 'research-prose', text));
      }
      if (response.uncertainty.length) {
        container.append(el('h4', '', 'Uncertainty'));
        for (const text of response.uncertainty) container.append(el('p', 'finding', text));
      }
    }
    for (const proposal of detail.proposals) {
      const card = el('article', 'suggestion');
      card.tabIndex = 0;
      card.setAttribute('aria-label', 'Research suggestion');
      card.append(
        el('small', 'muted', proposal.state),
        el('del', 'before', proposal.old_text),
        el('ins', 'after', proposal.new_text),
        el('p', '', proposal.reason)
      );
      if (['pending', 'conflicted'].includes(proposal.state)) {
        const decisions = el('div', 'panel-actions'); // Named and marked as the conversation names them, so ⌘⌥Y and ⌘⌥N press them too (#424).
        for (const [label, decision, style] of [
          ['Use this wording', 'accept', 'primary'],
          ['Keep the current one', 'decline', 'quiet']
        ] as const) {
          const control = button(
            label,
            async () => {
              await origin.decide(proposal.proposal_id, decision);
              await reload();
            },
            style
          );
          control.dataset.decision = decision;
          decisions.append(control);
        }
        card.append(decisions);
      }
      container.append(card);
    }
    container.append(
      button(
        'Pin as research note',
        async () => {
          await api(`/research/${detail.result.research_result_id}/pin`, 'POST');
          notify('Research note saved on its original passage.');
        },
        'quiet'
      )
    );
    const references = el('details', 'research-references');
    references.append(el('summary', '', `References · ${detail.references.length}`));
    if (!detail.references.length) references.append(el('p', 'muted', 'No matching references.'));
    for (const ref of detail.references) {
      references.append(el('h4', '', `${ref.reference_id} · ${ref.kind.replaceAll('_', ' ')}`));
      if (ref.kind === 'translation_memory')
        references.append(this.memoryCard(ref.content as MemoryEntry, origin));
      else if (ref.kind === 'source_corpus')
        references.append(this.corpusCard(ref.content as CorpusEntry, origin));
      else if (ref.kind === 'dictionary_entry')
        references.append(dictionaryEntry(ref.content as DictionaryEntry));
      else references.append(el('p', 'research-prose', (ref.content as {body: string}).body));
      const artifact = el('a', 'quiet', 'Source');
      artifact.href = '/api/artifacts/' + ref.record_ref;
      artifact.download = '';
      references.append(artifact);
    }
    container.append(references);
    if (!response)
      container.append(
        el(
          'p',
          'muted',
          `${detail.retrieval.corpus_matches} source occurrences · ${detail.retrieval.memory_matches} translation versions.`
        )
      );
  }
  private concordance(container: HTMLElement, origin: Origin) {
    const selected = origin.side === 'source' ? origin.selectedText : '';
    const focus = input(selected, 'Whole passage');
    const results = el('div', 'reference-results');
    results.setAttribute('aria-live', 'polite');
    const run = async () => {
      search.disabled = true;
      results.replaceChildren(el('p', 'muted', 'Searching Tibetan sources…'));
      try {
        const value = focus.value;
        const response = await api<ConcordanceResult>('/concordance/query', 'POST', {
          project_id: origin.projectId,
          segment: {text_version_id: origin.textVersionId, segment_id: origin.segmentId},
          ...(value && {focus: value, ...(value === selected && {focus_start: origin.sourceFocusStart})})
        });
        const hits = response.tests.flatMap(test => test.hits);
        results.replaceChildren(...hits.map(hit => this.concordanceCard(hit)));
        if (!hits.length) results.append(el('p', 'muted', 'No matching Tibetan passages found.'));
        if (response.tests.some(test => test.truncated))
          results.append(el('p', 'muted', 'Narrow the focus to search more precisely.'));
      } catch (error) {
        if (!(error instanceof ApiError)) throw error;
        results.replaceChildren(el('p', 'muted', error.message));
      } finally {
        search.disabled = false;
        if (earlier.open) void searches(0).catch(report);
      }
    };
    const search = button('Find parallels', run, 'primary');
    focus.onkeydown = event => {
      if (event.key === 'Enter' && !search.disabled) void run().catch(report);
    };
    // The project's earlier searches, an agent's too, each with the answer it got (#412). Show puts that answer back.
    const earlier = el('details', 'concordance-history'),
      list = el('div'),
      more = el('div', 'panel-actions');
    earlier.append(el('summary', '', 'Earlier searches'), list, more);
    const shown = (item: ConcordanceSearch) => {
      const tests = item.response?.tests ?? [],
        hits = item.format === 'full' ? tests.flatMap(test => test.hits) : [];
      results.replaceChildren(...hits.map(hit => this.concordanceCard(hit)));
      if (item.status !== 200)
        results.append(el('p', 'muted', item.response?.message ?? 'This search did not complete.'));
      else if (!hits.length)
        results.append(
          el(
            'p',
            'muted',
            tests.some(test => test.hits.length)
              ? 'This search kept a shortened answer.'
              : 'No matching Tibetan passages found.'
          )
        );
    };
    let reading = 0;
    const searches = async (before: number) => {
      const own = ++reading,
        params = new URLSearchParams({project_id: origin.projectId, limit: '20'});
      if (before) params.set('before', String(before));
      const page = await api<{items: ConcordanceSearch[]; next_before: number | null}>(
        `/concordance/history?${params}`
      );
      if (own !== reading || !earlier.isConnected) return;
      if (!before) list.replaceChildren();
      for (const item of page.items) {
        const found = (item.response?.tests ?? []).reduce((sum, test) => sum + test.hits.length, 0);
        const card = el('article', 'reference-entry'),
          about = el('small', 'muted');
        about.append(
          timestamp(item.created_at),
          item.actor === 'agent' ? ' · Agent' : '',
          item.status === 200
            ? ` · ${found} ${found === 1 ? 'parallel' : 'parallels'}`
            : ' · did not complete'
        );
        card.append(
          el(
            'h4',
            '',
            item.request?.segment ? passageLabel(item.request.segment.segment_id) : 'Without a passage'
          ),
          about,
          item.request?.focus
            ? el('div', 'tibetan reference-source', item.request.focus)
            : el('p', 'muted', 'Whole passage'),
          button('Show results', () => shown(item), 'quiet')
        );
        list.append(card);
      }
      if (!list.childElementCount) list.append(el('p', 'muted', 'No searches yet.'));
      more.replaceChildren(
        ...(page.next_before ? [button('More searches', () => searches(page.next_before!), 'quiet')] : [])
      );
    };
    earlier.addEventListener('toggle', () => {
      if (earlier.open) void searches(0).catch(report);
    });
    container.append(field('Tibetan focus', focus), search, results, earlier);
  }
  private concordanceCard(hit: ConcordanceHit) {
    const {locator} = hit;
    const {metadata} = locator;
    const label = metadata.title_en ?? metadata.title ?? metadata.title_bo ?? locator.path;
    const source = metadata.source;
    const edition = source?.edition ?? metadata.edition ?? metadata.edition_id;
    const position = locator.first_source_page
      ? 'Page ' + locator.first_source_page
      : 'Line ' + locator.first_line;
    const passage = el('div', 'tibetan reference-source');
    const points = Array.from(hit.tibetan),
      [start, end] = hit.match_span.map(n => n - hit.context_start);
    passage.append(
      points.slice(0, start).join(''),
      el('mark', '', points.slice(start, end).join('')),
      points.slice(end).join('')
    );
    const card = el('article', 'reference-entry');
    card.append(
      el('h4', '', label),
      el('small', 'muted', [edition, position].filter(Boolean).join(' · ')),
      passage
    );
    for (const change of hit.changes ?? []) {
      if (change.touches_focus)
        card.append(el('p', 'tibetan', [change.source_text || '∅', change.corpus_text || '∅'].join(' → ')));
    }
    if (source?.credit)
      card.append(el('small', 'muted', [source.credit, source.license].filter(Boolean).join(' · ')));
    if (locator.file_url) {
      const link = el('a', 'quiet', 'Open source passage');
      link.href = locator.file_url;
      link.target = '_blank';
      link.rel = 'noopener noreferrer';
      card.append(link);
    }
    return card;
  }
  private search(container: HTMLElement, origin: Origin, memory: boolean) {
    const query = input(origin.selectedText, 'Search library texts');
    query.setAttribute('aria-label', memory ? 'Search translation memory' : 'Search source corpus');
    const match = select(
      [
        {label: 'Literal match', value: 'literal'},
        {label: 'Approximate match', value: 'approximate'}
      ],
      'literal'
    );
    const language = input(origin.language);
    const edition = select(
      [
        {label: 'All editions', value: ''},
        {label: 'Current edition', value: origin.editionId}
      ],
      ''
    );
    const results = el('div', 'reference-results');
    let serial = 0;
    const run = async (offset = 0) => {
      const sequence = ++serial;
      const params = new URLSearchParams({q: query.value, limit: '30', offset: String(offset)});
      if (memory) {
        params.set('approximate', String(match.value === 'approximate'));
        if (language.value.trim()) params.set('language', language.value.trim());
        if (edition.value) params.set('edition_id', edition.value);
      }
      const data = await api<{
        entries: (MemoryEntry | CorpusEntry)[];
        matched: number;
        next_offset: number | null;
        candidate_limit_reached?: boolean;
      }>(`/${memory ? 'memory' : 'corpus'}?${params}`);
      if (sequence !== serial) return;
      results.replaceChildren(
        el(
          'p',
          'muted',
          data.matched
            ? `${data.matched} ${memory ? 'translation versions' : 'source occurrences'}`
            : 'No matches in the library.'
        )
      );
      if (data.candidate_limit_reached)
        results.append(
          el(
            'p',
            'finding',
            'Showing matches from the first 1,000 candidates. Narrow the query or choose an edition.'
          )
        );
      for (const entry of data.entries)
        results.append(
          memory
            ? this.memoryCard(entry as MemoryEntry, origin)
            : this.corpusCard(entry as CorpusEntry, origin)
        );
      const pages = el('div', 'panel-actions');
      if (offset) pages.append(button('Previous', () => run(Math.max(0, offset - 30)), 'quiet'));
      if (data.next_offset !== null)
        pages.append(button('More results', () => run(data.next_offset!), 'quiet'));
      results.append(pages);
    };
    container.append(field('Query', query));
    if (memory)
      container.append(
        field('Matching', match),
        field('Target language', language, 'Leave empty for all languages.'),
        field('Edition filter', edition)
      );
    container.append(
      button(memory ? 'Search translation memory' : 'Search source corpus', () => run(), 'primary'),
      results
    );
    query.onkeydown = event => {
      if (event.key === 'Enter') void run().catch(report);
    };
    if (query.value) void run().catch(report);
  }
  private memoryCard(entry: MemoryEntry, origin: Origin) {
    const card = el('article', 'reference-entry');
    card.append(
      el('h4', '', `${entry.project_title} · ${entry.edition_name}`),
      el(
        'small',
        'muted',
        `${entry.kind} ${entry.draft_sequence ?? entry.revision ?? ''} · ${entry.current ? 'current' : 'historical'} · ${entry.ready ? 'Ready' : entry.was_ready ? 'previously Ready' : 'not Ready'}${entry.match ? ' · ' + entry.match : ''}`
      ),
      el('div', 'tibetan reference-source', entry.source_text),
      el('div', 'translation-preview', entry.target_text)
    );
    const actions = el('div', 'panel-actions');
    actions.append(button('Open origin', () => origin.navigate(entry), 'quiet'));
    if (entry.target_language === origin.language)
      actions.append(button('Use as draft', () => origin.reuse(entry), 'quiet'));
    card.append(actions);
    return card;
  }
  private corpusCard(entry: CorpusEntry, origin: Origin) {
    const card = el('article', 'reference-entry');
    card.append(
      el('h4', '', `${entry.project_title} · ${entry.source_edition_name}`),
      el('small', 'muted', `Source characters ${entry.source_start}–${entry.source_end}`),
      el('div', 'tibetan reference-source', entry.source_text),
      button('Open origin', () => origin.navigate(entry), 'quiet')
    );
    return card;
  }
}
