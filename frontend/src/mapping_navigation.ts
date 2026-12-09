import {button, el} from './client';
import {readText, textPoint} from './text';
import type {Alignment, SegmentState, Token} from './types';

export function mappingNavigation(
  state: SegmentState,
  groups: () => Alignment[],
  nodes: () => {source: HTMLElement; target: HTMLElement} | null,
  current: () => boolean,
  choose: (group: Alignment) => void
) {
  const root = el('div', 'panel-actions mapping-navigation'),
    status = el('span', 'muted');
  status.role = 'status';
  status.setAttribute('aria-live', 'polite');
  let selected: Alignment | null = null;
  const sourceTokens = state.source_tokens?.tokens ?? [];
  const starts = (tokens: Token[]) => new Map(tokens.map(token => [token.token_id, token.start]));
  const sourceStarts = starts(sourceTokens),
    targetStarts = starts(state.target_tokens);
  const minimum = (ids: number[], offsets: Map<number, number>) =>
    ids.reduce((at, id) => Math.min(at, offsets.get(id) ?? Infinity), Infinity);
  const ordered = () =>
    groups()
      .map((group, index) => ({group, index}))
      .sort((a, b) => {
        const source =
          minimum(a.group.source_token_ids, sourceStarts) - minimum(b.group.source_token_ids, sourceStarts);
        return (
          (Number.isNaN(source) ? 0 : source) ||
          minimum(a.group.target_token_ids, targetStarts) - minimum(b.group.target_token_ids, targetStarts) ||
          a.index - b.index
        );
      });
  const refresh = () => {
    const items = ordered(),
      position = items.findIndex(item => item.group === selected);
    previous.disabled = !items.length || position === 0;
    next.disabled = !items.length || position === items.length - 1;
    status.textContent =
      position < 0
        ? `${items.length} ${items.length === 1 ? 'link' : 'links'} · source order`
        : `Link ${position + 1} of ${items.length} · ${selected!.kind.replaceAll('_', ' ')}`;
  };
  const show = (index: number) => {
    const group = groups()[index],
      text = nodes();
    if (!root.isConnected || !group || !text || !current()) return;
    if (
      readText(text.source) !== state.segment.source_text ||
      readText(text.target) !== (state.draft?.text ?? state.head?.target_text ?? '')
    ) {
      CSS.highlights?.delete('kanava-group');
      status.textContent = 'Text changed. Refresh Alignment before navigating.';
      return;
    }
    choose(group);
    selected = group;
    refresh();
    const ranges: Range[] = [];
    for (const [node, tokens, ids] of [
      [text.source, sourceTokens, group.source_token_ids],
      [text.target, state.target_tokens, group.target_token_ids]
    ] as const) {
      const wanted = new Set(ids);
      for (const token of tokens) {
        if (!wanted.has(token.token_id)) continue;
        const range = document.createRange();
        range.setStart(...textPoint(node, token.start));
        range.setEnd(...textPoint(node, token.end));
        ranges.push(range);
      }
    }
    if (typeof Highlight !== 'undefined' && CSS.highlights)
      CSS.highlights.set('kanava-group', new Highlight(...ranges));
  };
  const step = (direction: number) => {
    const items = ordered();
    if (!items.length) return;
    const position = items.findIndex(item => item.group === selected);
    const next =
      position < 0
        ? direction > 0
          ? 0
          : items.length - 1
        : Math.max(0, Math.min(items.length - 1, position + direction));
    show(items[next].index);
  };
  const previous = button('Previous link', () => step(-1), 'quiet');
  const next = button('Next link', () => step(1), 'quiet');
  previous.title = 'Ctrl/⌘ + Alt + ←';
  next.title = 'Ctrl/⌘ + Alt + →';
  root.append(previous, next, status);
  root.addEventListener('kanava-mapping-step', event => {
    const direction = (event as CustomEvent<number>).detail;
    if (direction === 1 || direction === -1) step(direction);
  });
  refresh();
  return {root, show, refresh};
}
