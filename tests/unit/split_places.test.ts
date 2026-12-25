import {describe, expect, it} from 'vitest';
import {likelyPlace, splitPlace, splitPlaces, moveCuts} from '../../frontend/src/split_places';

const line = 'བདག་ཡིད་དྭངས་བས་སྐྱབས་སུ་མཆི༔ ལན་གསུམ༔';
const parts = (text: string, at: number | null) =>
  at === null ? null : [Array.from(text).slice(0, at).join(''), Array.from(text).slice(at).join('')];
const chosen = (text: string, words: string) => {
  const start = Array.from(text.slice(0, text.indexOf(words))).length;
  return {start, end: start + Array.from(words).length};
};

describe('where a passage can divide', () => {
  it('is before each syllable but the first, never inside one', () => {
    const firsts = splitPlaces(line).map(at => Array.from(line)[at]);
    expect(firsts.join(' ')).toBe('ཡ ད བ ས ས མ ལ ག');
  });
  it('leaves text on both sides: signs and spaces at either end are not a passage', () => {
    expect(splitPlaces('༄༅། །བཀྲ་ཤིས། །')).toHaveLength(1);
    expect(splitPlaces('བཀྲ།')).toEqual([]);
    expect(splitPlaces('')).toEqual([]);
  });
});

describe('where a selection divides its passage', () => {
  it('is after it: the space the translator marked', () => {
    expect(parts(line, splitPlace(line, chosen(line, ' ')))).toEqual(['བདག་ཡིད་དྭངས་བས་སྐྱབས་སུ་མཆི༔ ', 'ལན་གསུམ༔']);
  });
  it('is at the end of the syllable the selection ends in', () => {
    expect(parts(line, splitPlace(line, chosen(line, 'ཡི')))?.[1]).toMatch(/^དྭངས་/u);
  });
  it('is before it when nothing follows: what is selected becomes the new passage', () => {
    expect(parts(line, splitPlace(line, chosen(line, 'ལན་གསུམ༔')))?.[1]).toBe('ལན་གསུམ༔');
  });
  it('is nowhere when the whole passage is selected', () => {
    expect(splitPlace(line, {start: 0, end: Array.from(line).length})).toBeNull();
  });
});

describe('the place offered first', () => {
  it('is the end of a clause, or the syllable nearest the middle where there is none', () => {
    expect(parts(line, likelyPlace(line))?.[1]).toBe('ལན་གསུམ༔');
    expect(parts('ཀ་ཁ་ག་ང་', likelyPlace('ཀ་ཁ་ག་ང་'))?.[1]).toBe('ག་ང་');
    expect(likelyPlace('བཀྲ།')).toBeNull();
  });
});

it('an edit moves the divisions after it and drops one inside what it replaced', () => {
  expect(moveCuts('ཀཁགང', 'ཀXཁགང', [1, 3])).toEqual([1, 4]);
  expect(moveCuts('ཀཁགང', 'ཀང', [2])).toEqual([]);
  expect(moveCuts('ཀཁགང', 'ཀཁགངཅ', [2])).toEqual([2]);
});
