import {capture, readText, textPoint} from './text';
import type {SegmentState, Token} from './types';

export function clearAlignmentHighlight() {
  CSS.highlights?.delete('kanava-aligned');
  CSS.highlights?.delete('kanava-group');
}
export function highlightAlignment(
  state: SegmentState,
  source: HTMLElement,
  target: HTMLElement,
  selected: HTMLElement
) {
  clearAlignmentHighlight();
  const range = capture(selected);
  if (!range || range.start === range.end) return;
  const groups = state.draft
    ? state.draft.alignment_valid
      ? state.draft.alignment
      : null
    : state.head?.alignment;
  if (
    !groups ||
    readText(source) !== state.segment.source_text ||
    readText(target) !== (state.draft?.text ?? state.head?.target_text ?? '')
  )
    return;
  const sourceSide = selected === source,
    left = sourceSide ? (state.source_tokens?.tokens ?? []) : state.target_tokens,
    right = sourceSide ? state.target_tokens : (state.source_tokens?.tokens ?? []);
  const chosen = new Set(
    left
      .filter(t => t.kind !== 'whitespace' && t.start < range.end && t.end > range.start)
      .map(t => t.token_id)
  );
  const matched = new Set<number>();
  for (const group of groups) {
    const own = sourceSide ? group.source_token_ids : group.target_token_ids;
    if (own.some(id => chosen.has(id)))
      for (const id of sourceSide ? group.target_token_ids : group.source_token_ids) matched.add(id);
  }
  const opposite = sourceSide ? target : source,
    ranges = right
      .filter(t => matched.has(t.token_id))
      .map((token: Token) => {
        const start = textPoint(opposite, token.start),
          end = textPoint(opposite, token.end),
          r = document.createRange();
        r.setStart(...start);
        r.setEnd(...end);
        return r;
      });
  if (ranges.length && typeof Highlight !== 'undefined')
    CSS.highlights.set('kanava-aligned', new Highlight(...ranges));
}
