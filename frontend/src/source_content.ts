import {el} from './client';
import type {SourceContent, SourceJoin} from './types';

/** Inline the former passage boundary while keeping exact selectable text and scalar offsets. */
export function renderSourceText(
  node: HTMLElement,
  chars: string[],
  joins: SourceJoin[] = [],
  start = 0,
  end = chars.length
) {
  node.replaceChildren();
  let cursor = start;
  for (const [joinStart, joinEnd] of joins) {
    const from = Math.max(start, joinStart),
      to = Math.min(end, joinEnd);
    if (from >= to) continue;
    node.append(
      chars.slice(cursor, from).join(''),
      el('span', 'source-inline-join', chars.slice(from, to).join(''))
    );
    cursor = to;
  }
  node.append(chars.slice(cursor, end).join(''));
}

/** Original object metadata is separate from selectable, exact source text. */
export function sourceHeader(content?: SourceContent) {
  if (!content) return null;
  const header = el('header', 'source-object-header');
  if (content.heading) header.append(el('h2', 'source-wrapper-heading', content.heading));
  const roles = [...new Set(content.roles?.length ? content.roles : [content.role])];
  header.append(
    el(
      'p',
      'source-object-identity',
      [
        content.external_pair_id,
        ...roles,
        ...(content.kind === 'text'
          ? []
          : [
              content.kind === 'empty'
                ? 'Empty source object'
                : `${content.kind[0].toUpperCase()}${content.kind.slice(1)} source object`
            ])
      ].join(' · ')
    )
  );
  return header;
}

export function sourceObject(text: HTMLElement, content?: SourceContent) {
  if (!content?.assets.length) return text;
  const root = el('div', 'source-object');
  root.append(text);
  const essential = content.kind === 'image' || content.kind === 'graphic';
  const evidence = essential ? root : el('details', 'note-evidence');
  if (!essential) {
    evidence.append(el('summary', '', 'Source evidence'));
    root.append(evidence);
  }
  for (const asset of content.assets) {
    const figure = el('figure', 'source-facsimile');
    const image = el('img');
    image.src = `/api/artifacts/${encodeURIComponent(asset.sha256)}`;
    image.alt = asset.alt;
    image.loading = 'lazy';
    image.decoding = 'async';
    figure.append(image);
    evidence.append(figure);
  }
  return root;
}
