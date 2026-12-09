import {describe, expect, it} from 'vitest';
import {scalars, scalarToUtf16, utf16ToScalar} from '../../frontend/src/text';

// Offsets the library stores count Unicode scalars; the browser's ranges count UTF-16 code units.
const text = 'a𝄞 བོད་ b';

describe('offsets', () => {
  it('counts a character outside the Basic Multilingual Plane once', () => {
    expect(scalars(text)).toHaveLength(9);
    expect(text).toHaveLength(10);
  });
  it('turns a scalar offset into a UTF-16 offset and back', () => {
    expect(scalarToUtf16(text, 2)).toBe(3);
    expect(utf16ToScalar(text, 3)).toBe(2);
    for (let offset = 0; offset <= scalars(text).length; offset++)
      expect(utf16ToScalar(text, scalarToUtf16(text, offset))).toBe(offset);
  });
  it('counts Tibetan stacks letter by letter, as the library does', () => {
    expect(scalars('བསྒྲུབས')).toHaveLength(7);
    expect(scalarToUtf16('བསྒྲུབས', 4)).toBe(4);
  });
});
