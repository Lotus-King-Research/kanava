import {afterEach, describe, expect, it, vi} from 'vitest';
import {projectURL, readProjectLink} from '../../frontend/src/project_links';

const at = (search: string) => `http://127.0.0.1:8743/${search}`;

describe('readProjectLink', () => {
  it('is no link without a project, edition or view', () => {
    expect(readProjectLink(at(''))).toBeNull();
    expect(readProjectLink(at('?place=library&debug=1'))).toBeNull();
  });
  it('reads every part of a link', () => {
    expect(
      readProjectLink(
        at(
          '?project=p-1&edition=e_2&view=reader&passage=12&place=settings&section=connections&child=notes&of=p-3'
        )
      )
    ).toEqual({
      project: 'p-1',
      edition: 'e_2',
      view: 'reader',
      passage: 12,
      place: 'settings',
      section: 'connections',
      child: 'notes',
      of: 'p-3'
    });
    expect(readProjectLink(at('?project=p1'))).toEqual({project: 'p1'});
  });
  it.each([
    ['an edition without its project', '?edition=e1'],
    ['a part given twice', '?project=p1&project=p2'],
    ['an ID with other characters', '?project=p%2F1'],
    ['an empty edition', '?project=p1&edition='],
    ['an unknown view', '?project=p1&view=print'],
    ['passage 0', '?project=p1&passage=0'],
    ['a passage with a leading zero', '?project=p1&passage=07'],
    ['a passage beyond seven digits', '?project=p1&passage=12345678'],
    ['an unknown place', '?project=p1&place=everything'],
    ['an unknown child place', '?project=p1&place=library&child=elsewhere'],
    ['a section in capitals', '?project=p1&place=settings&section=AI'],
    ['another project’s invalid ID', '?project=p1&place=settings&of=..']
  ])('refuses %s', (_, search) => {
    expect(() => readProjectLink(at(search))).toThrow('Invalid project link.');
  });
});

describe('projectURL', () => {
  afterEach(() => {
    vi.unstubAllGlobals();
  });

  it('writes a link over the address, keeping its other parameters and its hash', () => {
    vi.stubGlobal('location', {href: at('?project=old&passage=4&debug=1#top')});
    expect(projectURL({project: 'p1', edition: 'e1', view: 'editor', passage: null})).toBe(
      '/?project=p1&debug=1&edition=e1&view=editor#top'
    );
    expect(projectURL(null)).toBe('/?debug=1#top');
  });
  it('reads back as the link it wrote', () => {
    vi.stubGlobal('location', {href: at('')});
    const link = {project: 'p1', edition: 'e1', view: 'publish' as const, passage: 3, place: 'glossary'};
    expect(readProjectLink(at(projectURL(link).slice(1)))).toEqual(link);
  });
});
