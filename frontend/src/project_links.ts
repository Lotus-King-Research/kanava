/** A link to a project: its edition and its mode, Translate (editor), Read (reader) or Publish (publish), the passage, and
 * the places over the text: a place, its section, a child place opened from it, and the project it shows when that is
 * not the open one (Settings for another project). */
export interface ProjectLink {
  project: string;
  edition?: string;
  view?: 'editor' | 'reader' | 'publish';
  passage?: number | null;
  place?: string;
  section?: string;
  child?: string;
  of?: string;
}
const views = ['editor', 'reader', 'publish'];
const places = [
  'library',
  'glossary',
  'guidelines',
  'references',
  'notes',
  'processing',
  'search',
  'source',
  'settings'
];
const keys = ['project', 'edition', 'view', 'passage', 'place', 'section', 'child', 'of'] as const;
const id = (value: string) => /^[A-Za-z0-9_-]{1,160}$/.test(value);
const word = (value: string) => /^[a-z][a-z-]{0,40}$/.test(value);

/** URL syntax is only a first check; the native project response establishes edition membership. */
export function readProjectLink(href = location.href): ProjectLink | null {
  const params = new URL(href).searchParams;
  if (!['project', 'edition', 'view'].some(key => params.has(key))) return null;
  const get = (key: string) => params.get(key);
  const project = get('project'),
    edition = get('edition'),
    view = get('view'),
    passage = get('passage'),
    place = get('place'),
    section = get('section'),
    child = get('child'),
    of = get('of');
  if (
    keys.some(key => params.getAll(key).length > 1) ||
    !project ||
    !id(project) ||
    (edition !== null && !id(edition)) ||
    (view !== null && !views.includes(view)) ||
    (passage !== null && !/^[1-9]\d{0,6}$/.test(passage)) ||
    (place !== null && !places.includes(place)) ||
    (child !== null && !places.includes(child)) ||
    (section !== null && !word(section)) ||
    (of !== null && !id(of))
  )
    throw new Error(
      'Invalid project link. Use project and edition IDs, view=editor, view=reader or view=publish, and a known place.'
    );
  return {
    project,
    ...(edition ? {edition} : {}),
    ...(view ? {view: view as NonNullable<ProjectLink['view']>} : {}),
    ...(passage ? {passage: Number(passage)} : {}),
    ...(place ? {place} : {}),
    ...(section ? {section} : {}),
    ...(child ? {child} : {}),
    ...(of ? {of} : {})
  };
}

export function projectURL(place: (Partial<ProjectLink> & {project: string}) | null): string {
  const url = new URL(location.href);
  for (const key of keys) {
    const value = place?.[key];
    if (value !== undefined && value !== null && value !== '') url.searchParams.set(key, String(value));
    else url.searchParams.delete(key);
  }
  return url.pathname + url.search + url.hash;
}
