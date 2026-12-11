import {describe, expect, it} from 'vitest';
import {readingDifferences, syllables} from '../../frontend/src/golden_diff';

// The reading cards and the Choose view's tiles mark the syllables a reading does not share with the others.

describe('syllables', () => {
  it('splits a reading after each tsheg, keeping the tsheg with its syllable', () => {
    expect(syllables('བཀྲ་ཤིས་བདེ་ལེགས')).toEqual(['བཀྲ་', 'ཤིས་', 'བདེ་', 'ལེགས']);
  });
  it('gives an omission no syllables', () => {
    expect(syllables('')).toEqual([]);
  });
});

describe('readingDifferences', () => {
  it('compares readings of one length syllable by syllable', () => {
    const {differs, partial} = readingDifferences(['ཆོས་ཀྱི་དབྱིངས', 'ཆོད་ཀྱི་དབྱིང']);
    expect(differs).toEqual([
      [true, false, true],
      [true, false, true]
    ]);
    expect(partial).toBe(true);
  });
  it('does not mark a syllable that differs only by its closing tsheg', () => {
    expect(readingDifferences(['བདེ་བ་', 'བདེ་བ']).differs).toEqual([
      [false, false],
      [false, false]
    ]);
  });
  it('marks only the added syllable between what longer and shorter readings share', () => {
    const {differs, partial} = readingDifferences(['བདེ་བ་པོ', 'བདེ་བ་ཆེན་པོ']);
    expect(differs).toEqual([
      [false, false, false],
      [false, false, true, false]
    ]);
    expect(partial).toBe(true);
  });
  it('marks nothing as partial when the readings share no syllable', () => {
    expect(readingDifferences(['ཀ', 'ཁ']).partial).toBe(false);
    const omission = readingDifferences(['', 'དྷརྨ་ཀཱིརྟི་']);
    expect(omission.differs).toEqual([[], [true, true]]);
    expect(omission.partial).toBe(false);
  });
});
