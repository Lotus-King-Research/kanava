/** A link to a project: its edition and its mode, Translate (editor), Read (reader) or Publish (publish). */
export interface ProjectLink {project: string; edition?: string; view?: 'editor' | 'reader' | 'publish'}
const views = ['editor', 'reader', 'publish'];
const id = (value: string) => /^[A-Za-z0-9_-]{1,160}$/.test(value);

/** URL syntax is only a first check; the native project response establishes edition membership. */
export function readProjectLink(href = location.href): ProjectLink | null {
  const params = new URL(href).searchParams;
  if (!['project', 'edition', 'view'].some(key => params.has(key))) return null;
  const project = params.get('project'), edition = params.get('edition'), view = params.get('view');
  if (['project', 'edition', 'view'].some(key => params.getAll(key).length > 1) || !project || !id(project) ||
      edition !== null && !id(edition) || view !== null && !views.includes(view)) throw new Error('Invalid project link. Use project and edition IDs and view=editor, view=reader or view=publish.');
  return {project, ...(edition ? {edition} : {}), ...(view ? {view: view as NonNullable<ProjectLink['view']>} : {})};
}

export function projectURL(place: ProjectLink | null): string {
  const url = new URL(location.href);
  for (const key of ['project', 'edition', 'view'] as const) {if (place?.[key]) url.searchParams.set(key, place[key]); else url.searchParams.delete(key);}
  return url.pathname + url.search + url.hash;
}
