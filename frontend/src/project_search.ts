import {api, button, dialog, el, field, input} from './client';
import {chips, scopes} from './find_bar';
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
/** Searches every edition, retained source version and note of the project (⌘⇧F), with the same scopes as finding in the text. */
export async function projectSearch(projectId: string, navigate: (match: ProjectMatch) => Promise<void>, initial: {query?: string; scope?: string} = {}) {
  const modal = dialog('Search the whole project', true), query = input(initial.query ?? '', 'Exact Tibetan, translation or note text…');
  let scope = scopes.some(([value]) => value === initial.scope) ? initial.scope! : 'all';
  const choice = chips('Project search scope', scopes, scope, value => { scope = value; void search().catch(() => {}); });
  const results = el('div', 'project-search-results'), navigation = el('div', 'panel-actions'), status = el('p', 'muted'); let flight = 0, timer = 0;
  modal.classList.add('project-search'); query.type = 'search'; results.setAttribute('role', 'list'); status.setAttribute('role', 'status');
  const search = async (cursor?: Results['next'], generation?: number) => {
    const ticket = ++flight; clearTimeout(timer);
    if (!query.value) { results.replaceChildren(); navigation.replaceChildren(); status.textContent = 'Type the exact text to find. Searches are literal and case-sensitive.'; return; }
    const params = new URLSearchParams({query: query.value, scope});
    if (cursor) {params.set('after_key', cursor.after_key); params.set('after_start', String(cursor.after_start)); params.set('generation', String(generation));}
    status.textContent = 'Searching the retained project index…';
    try {
      const page = await api<Results>(`/projects/${projectId}/search?${params}`);
      if (ticket !== flight || !modal.isConnected) return;
      results.replaceChildren(); navigation.replaceChildren(); status.textContent = `${page.matching_documents} matching text ${page.matching_documents === 1 ? 'record' : 'records'} · literal, case-sensitive Unicode search`;
      for (const match of page.entries) {
        // Each result is a list item holding its button.
        const item = el('div', 'project-search-result'), card = button('', async () => {modal.close(); await navigate(match);}, 'completion-search-hit'); item.setAttribute('role', 'listitem');
        card.append(el('small', 'muted', `${match.kind} · ${match.edition_name ?? match.source_name ?? match.field ?? 'Project note'}${match.segment_id ? ' · passage ' + match.segment_id : ''}`));
        const excerpt = el('div', 'completion-prose ' + (match.kind === 'source' ? 'tibetan' : ''));
        const chars = Array.from(match.preview), start = match.start - match.preview_start, end = match.end - match.preview_start;
        excerpt.append(document.createTextNode(chars.slice(0, start).join('')), el('mark', '', chars.slice(start, end).join('')), document.createTextNode(chars.slice(end).join('')));
        card.append(excerpt); card.setAttribute('aria-label', `${match.kind} match at ${match.start}${match.segment_id ? ' in passage ' + match.segment_id : ''}`); item.append(card); results.append(item);
      }
      if (!page.entries.length) results.append(el('p', 'muted project-search-empty', `No exact matches for “${query.value}”. Search is literal: check the spelling, the tsheg, or try another scope.`));
      if (cursor) navigation.append(button('First search page', () => search(), 'quiet'));
      if (page.next) navigation.append(button('More search matches', () => search(page.next, page.generation), 'quiet'));
    } catch (error) {if (ticket === flight) status.textContent = error instanceof Error ? error.message : 'Search did not complete.'; throw error;}
  };
  modal.append(field('Project search query', query), choice.group, button('Search entire project', () => search(), 'primary'), status, results, navigation);
  // Results answer as you type; ↓ moves into them and ↑ / ↓ between them.
  query.addEventListener('input', () => {clearTimeout(timer); timer = window.setTimeout(() => void search().catch(() => {}), 350);});
  query.onkeydown = event => {
    if (event.isComposing) return;
    if (event.key === 'Enter') {event.preventDefault(); void search().catch(() => {});}
    if (event.key === 'ArrowDown') {const first = results.querySelector<HTMLElement>('button'); if (first) {event.preventDefault(); first.focus();}}
  };
  results.addEventListener('keydown', event => {
    const items = [...results.querySelectorAll<HTMLElement>('button')], at = items.indexOf(document.activeElement as HTMLElement);
    if (at < 0 || !['ArrowDown', 'ArrowUp'].includes(event.key)) return; event.preventDefault();
    if (event.key === 'ArrowUp' && at === 0) query.focus(); else items[Math.min(items.length - 1, Math.max(0, at + (event.key === 'ArrowDown' ? 1 : -1)))].focus();
  });
  query.focus(); if (query.value) await search(); else status.textContent = 'Type the exact text to find. Searches are literal and case-sensitive.';
}
