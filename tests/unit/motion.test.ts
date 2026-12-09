import {afterEach, beforeEach, describe, expect, it, vi} from 'vitest';
import {stackedPairs} from '../../frontend/src/breakpoints';
import {motion} from '../../frontend/src/motion';

// The tokens as the stylesheet would give them to a script.
let tokens: Record<string, string> = {};
beforeEach(() => {
  vi.stubGlobal('document', {documentElement: {}});
  vi.stubGlobal('getComputedStyle', () => ({
    fontSize: '16px',
    getPropertyValue: (name: string) => tokens[name] ?? ''
  }));
});
afterEach(() => {
  vi.unstubAllGlobals();
  tokens = {};
});

describe('motion', () => {
  it('reads a duration in milliseconds or in seconds, as the minifier may write it', () => {
    tokens = {
      '--motion-base': ' 240ms',
      '--motion-slow': '.36s',
      '--motion-curve': ' cubic-bezier(.2, 0, 0, 1) '
    };
    expect(motion()).toEqual({duration: 240, easing: 'cubic-bezier(.2, 0, 0, 1)'});
    expect(motion('slow').duration).toBe(360);
  });
  it('moves at once when reduced motion zeroes the durations, or a token is missing', () => {
    tokens = {'--motion-fast': '0s'};
    expect(motion('fast')).toEqual({duration: 0, easing: 'ease-out'});
    expect(motion('base').duration).toBe(0);
  });
});

describe('stackedPairs', () => {
  it('stacks a pair when the text is narrower than 60 rem', () => {
    expect(stackedPairs(959)).toBe(true);
    expect(stackedPairs(960)).toBe(false);
  });
});
