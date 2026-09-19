import {api, button, dialog, el, field, input, select} from './client';
import './completion.css';
export interface ProjectMatch {
  project_id: string; kind: 'source' | 'target' | 'annotations'; side: string;
  doc_key: string; record_id: string; record_ref: string; text_sha256: string;
  text_version_id: string | null; source_edition_id?: string; translation_edition_id: string | null;
  segment_id: number | null; revision?: number; draft_sequence?: number | null;
  annotation_id?: string; annotation_revision?: number; field?: string;
  start: number; end: number; matched_text: string; preview: string; preview_start: number;
  edition_name?: string; source_name?: string;
}
interface Results {entries: ProjectMatch[]; matching_documents: number; generation: number; next: {after_key: string; after_start: number} | null}
export async function projectSearch(projectId: string, navigate: (match: ProjectMatch) => Promise<void>) {
  const modal = dialog('Search all project editions and notes', true), query = input('', 'Exact source, translation, or note text…');
  const scope = select([{value: 'all', label: 'All project text'}, {value: 'source', label: 'Retained source versions'}, {value: 'target', label: 'Current translations and drafts'}, {value: 'annotations', label: 'Notes and apparatus'}], 'all');
  const results = el('div'), navigation = el('div', 'panel-actions'), status = el('p', 'muted'); let flight = 0;
  const search = async (cursor?: Results['next'], generation?: number) => {
    const ticket = ++flight;
    const params = new URLSearchParams({query: query.value, scope: scope.value});
    if (cursor) {params.set('after_key', cursor.after_key); params.set('after_start', String(cursor.after_start)); params.set('generation', String(generation));}
    status.textContent = 'Searching the retained project index…';
    try {
      const page = await api<Results>(`/projects/${projectId}/search?${params}`);
      if (ticket !== flight || !modal.isConnected) return;
      results.replaceChildren(); navigation.replaceChildren(); status.textContent = `${page.matching_documents} matching text records · literal, case-sensitive Unicode search`;
      for (const match of page.entries) {
        const card = button('', async () => {modal.close(); await navigate(match);}, 'completion-search-hit');
        card.append(el('small', 'muted', `${match.kind} · ${match.edition_name ?? match.source_name ?? match.field ?? 'Project note'}${match.segment_id ? ' · passage ' + match.segment_id : ''}`));
        const excerpt = el('div', 'completion-prose ' + (match.kind === 'source' ? 'tibetan' : ''));
        const chars = Array.from(match.preview), start = match.start - match.preview_start, end = match.end - match.preview_start;
        excerpt.append(document.createTextNode(chars.slice(0, start).join('')), el('mark', '', chars.slice(start, end).join('')), document.createTextNode(chars.slice(end).join('')));
        card.append(excerpt); card.setAttribute('aria-label', `${match.kind} match at ${match.start}${match.segment_id ? ' in passage ' + match.segment_id : ''}`); results.append(card);
      }
      if (!page.entries.length) results.append(el('p', 'muted', 'No exact matches.'));
      if (cursor) navigation.append(button('First search page', () => search(), 'quiet'));
      if (page.next) navigation.append(button('More search matches', () => search(page.next, page.generation), 'quiet'));
    } catch (error) {if (ticket === flight) status.textContent = error instanceof Error ? error.message : 'Search did not complete.'; throw error;}
  };
  modal.append(field('Project search query', query), field('Project search scope', scope), button('Search entire project', () => search(), 'primary'), status, results, navigation);
  query.onkeydown = event => {if (event.key === 'Enter' && !event.isComposing) {event.preventDefault(); void search().catch(() => {});}};
  query.focus();
}
