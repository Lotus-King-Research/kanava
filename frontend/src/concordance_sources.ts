import {actionBar, api, button, el, field, input, report} from './client';

interface CorpusSource {
  repository: string;
  organization: boolean;
  projects: string[];
  state: 'queued' | 'syncing' | 'ready' | 'failed';
  error?: {message: string} | null;
  snapshot?: {documents: number};
}

export function mountConcordanceSources(container: HTMLElement, projectId?: string, disabled = false) {
  const panel = el('details', 'settings-item');
  const list = el('div');
  list.setAttribute('aria-live', 'polite');
  const url = input('', 'https://github.com/owner/repository');
  const path = '/concordance/sources';
  const refresh = async () => {
    const endpoint = projectId ? `${path}?project_id=${encodeURIComponent(projectId)}` : path;
    const {shared, sources} = await api<{
      shared: {available: boolean; repository?: string; documents?: number};
      sources: CorpusSource[];
    }>(endpoint);
    list.replaceChildren();
    if (shared.available)
      list.append(
        el('p', '', `${shared.repository ?? 'Shared corpus'} · ${shared.documents} texts · all projects`)
      );
    for (const source of sources) {
      const scope = source.organization
        ? 'all projects'
        : projectId
          ? 'this project'
          : `${source.projects.length} linked projects`;
      const state = {
        queued: 'queued',
        syncing: 'syncing',
        ready: `${source.snapshot?.documents ?? 0} texts`,
        failed: 'sync failed'
      }[source.state];
      list.append(el('p', '', `${source.repository} · ${state} · ${scope}`));
      if (source.error) list.append(el('p', 'finding', source.error.message));
    }
    if (!shared.available && !sources.length) list.append(el('p', 'muted', 'No GitHub corpus connected.'));
  };
  const connect = button(
    'Connect repository',
    async () => {
      connect.disabled = true;
      url.disabled = true;
      try {
        await api(path, 'POST', {url: url.value.trim(), ...(projectId && {project_id: projectId})});
        url.value = '';
        await refresh();
      } finally {
        url.disabled = false;
        connect.disabled = !url.value.trim();
      }
    },
    'primary'
  );
  connect.disabled = true;
  url.addEventListener('input', () => {
    connect.disabled = !url.value.trim();
  });
  url.addEventListener('keydown', event => {
    if (event.key === 'Enter' && !connect.disabled) connect.click();
  });
  // The corpus list, then connecting another: its field, then one action bar with Refresh and Connect, last.
  panel.append(el('summary', '', 'Tibetan concordance corpora'), list);
  if (!disabled) panel.append(field('GitHub repository URL', url));
  panel.append(actionBar(button('Refresh status', refresh, 'quiet'), disabled ? null : connect));
  panel.addEventListener('toggle', () => {
    if (panel.open) void refresh().catch(report);
  });
  container.append(panel);
}
