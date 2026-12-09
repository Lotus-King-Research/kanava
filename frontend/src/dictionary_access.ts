import {api, el, field} from './client';
import {autosave} from './autosave';

export interface DictionaryAccess {
  organization: {data: {sources: string[]}; version: number};
  project: {data: {sources: string[]}; version: number};
  allowed_sources: string[];
  sources: {label: string; title: string}[];
}

export function dictionaryChoices(access: DictionaryAccess, organization = false) {
  const root = el('details');
  root.append(
    el(
      'summary',
      '',
      organization ? 'Organization Reference dictionary allowlist' : 'Reference dictionaries for agents'
    ),
    el(
      'p',
      'muted',
      'The Organization glossary supplies authoritative terminology. Reference dictionaries are the separate author dictionaries.'
    ),
    el(
      'p',
      'muted',
      organization
        ? 'Choose which Reference dictionaries projects may allow agents to consult.'
        : 'Agents may consult only the selected Reference dictionaries.'
    )
  );
  const selected = new Set((organization ? access.organization : access.project).data.sources);
  const sources = organization
    ? access.sources
    : access.sources.filter(source => access.organization.data.sources.includes(source.label));
  const fields = sources.map(source => {
    const check = el('input');
    check.type = 'checkbox';
    check.checked = selected.has(source.label);
    check.dataset.source = source.label;
    root.append(field(`Allow ${source.title} for agents`, check));
    return check;
  });
  if (!sources.length && !organization)
    root.append(el('p', 'muted', 'Your organization has not enabled any Reference dictionaries.'));
  const policy = el('p', 'muted');
  root.append(policy);
  const value = () => fields.filter(check => check.checked).map(check => check.dataset.source!);
  const update = () => {
    policy.textContent = value().length
      ? 'The Organization glossary remains authoritative.'
      : 'Use the Organization glossary and your own language knowledge. Do not consult any other dictionary or glossary.';
  };
  fields.forEach(check => check.addEventListener('change', update));
  update();
  return {root, fields, value};
}

export async function mountDictionaryAccess(container: HTMLElement, projectId?: string) {
  const access = await api<DictionaryAccess>(
    '/dictionaries/access' + (projectId ? '?' + new URLSearchParams({project_id: projectId}) : '')
  );
  if (!container.isConnected) return;
  const choices = dictionaryChoices(access, !projectId);
  let version = (projectId ? access.project : access.organization).version;
  container.append(choices.root);
  autosave(
    choices.fields,
    async () => {
      const saved = await api<{version: number}>(
        `/settings/${projectId ?? 'global'}/reference_dictionaries`,
        'PUT',
        {expected_version: version, data: {sources: choices.value()}}
      );
      version = saved.version;
    },
    {within: container}
  );
}
