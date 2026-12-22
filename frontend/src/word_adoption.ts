import {button, el} from './client';
import type {SegmentState, Token} from './types';

export function wordAdoption(state: SegmentState, adopt: () => Promise<void>) {
  const preferred = state.preferred_source_tokens;
  if (!preferred) return null;
  const root = el('section', 'pane-section word-adoption');
  const comparison = el('details');
  comparison.append(el('summary', '', 'Compare word groupings'));
  const words = (tokens: Token[]) => {
    const line = el('p', 'word-grouping tibetan');
    for (const token of tokens) {
      const word = el('span', token.kind === 'whitespace' ? '' : 'source-word', token.text);

      line.append(word);
    }
    return line;
  };
  comparison.append(
    el('h4', '', 'This edition'),
    words(state.source_tokens?.tokens ?? []),
    el('h4', '', 'Preferred grouping'),
    words(preferred.tokens)
  );
  const apply = button(
    'Adopt preferred grouping',
    async () => {
      apply.disabled = true;
      try {
        await adopt();
      } finally {
        apply.disabled = false;
      }
    },
    'quiet'
  );
  root.append(
    el('h3', 'pane-section-label', 'Newer word grouping'),
    comparison,
    el(
      'p',
      'muted',
      'Adopting it leaves the translation and its marks as they are. The passage is then a draft to accept.'
    ),
    apply
  );
  return root;
}
