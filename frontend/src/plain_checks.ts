import type {PointVoice} from './types';

/** Kanava's own checks in plain words (weak spots T9): what is wrong, then what to do. The check's name, which the
 * stored records use, goes in a detail line. An alignment check names its words (passage_points.py anchors it on them):
 * the English (`en`) or the Tibetan (`bo`). */
export interface PlainCheck {
  /** What the checks found, after "Checks" in the message's heading. */
  what: string;
  problem: string;
  fix: string;
  detail: string;
}

const named = (code: string | null) => (code ?? 'check').replaceAll('_', ' ').toLowerCase();
const quoted = (words: string | undefined) => (words ? `“${words}”` : '');
/** A reason as the end of a sentence: its own full stop is kept, and one is added where it has none. */
const sentence = (text: string) => (text.trim() ? text.trim().replace(/[.!?…]?$/, end => end || '.') : '');

export function plainCheck(voice: PointVoice, words: {en?: string; bo?: string}): PlainCheck {
  const reason = sentence(voice.note),
    detail = cap(named(voice.code));
  const term = voice.headword ? quoted(voice.headword) : 'its term',
    form = quoted(voice.form ?? undefined);
  switch (voice.code) {
    case 'TARGET_GRAMMAR_REVIEW':
      return {
        what: 'found added English',
        detail,
        problem: `${quoted(words.en) || 'These English words'} ${words.en ? 'has' : 'have'} no counterpart in the Tibetan.${reason ? ` ${reason}` : ''}`,
        fix: 'Keep the wording if the English needs it; otherwise take the words out.'
      };
    case 'SOURCE_IMPLICIT_REVIEW':
      return {
        what: 'found Tibetan left unsaid',
        detail,
        problem: `${quoted(words.bo) || 'These Tibetan words'} ${words.bo ? 'is' : 'are'} not said in the English.${reason ? ` ${reason}` : ''}`,
        fix: 'Keep the wording if the English already carries the meaning; otherwise translate the words.'
      };
    case 'TERMINOLOGY_REVIEW':
      return {
        what: 'found a glossary rendering missing',
        detail,
        problem: `The glossary renders ${term} as ${form || 'its preferred form'}, which is not in the translation.`,
        fix: 'Use that rendering, or keep the wording where the context or an inflected form calls for another.'
      };
    case 'DISCOURAGED_RENDERING':
      return {
        what: 'found a discouraged rendering',
        detail,
        problem: `${form || 'A rendering here'} is a rendering the glossary discourages for ${term}.`,
        fix: 'Use the glossary’s preferred rendering, or keep the wording where the context calls for it.'
      };
    case 'POLICY_CONFLICT':
      return {
        what: 'found a glossary conflict',
        detail,
        problem: reason || `The glossary gives conflicting renderings for ${term}.`,
        fix: 'Settle the conflict in the glossary; the wording here can stay as it is meanwhile.'
      };
    case 'BOUNDARY_UNCERTAIN':
      return {
        what: 'found uncertain word boundaries',
        detail,
        problem: `The Tibetan word boundaries here are uncertain.${reason ? ` ${reason}` : ''}`,
        fix: 'Check them with Word boundaries, then keep the wording or revise it.'
      };
    default:
      return {
        what: 'found something to look at',
        detail,
        problem: reason || 'A check asks you to look at this wording.',
        fix: ''
      };
  }
}

const cap = (text: string) => text.charAt(0).toUpperCase() + text.slice(1);
