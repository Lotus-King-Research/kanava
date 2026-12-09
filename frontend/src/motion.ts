/** Script motion reads the same tokens as CSS (styles/tokens.css): one curve, three
 * durations, all zero when the reader prefers reduced motion. */
export type Pace = 'fast' | 'base' | 'slow';
// The production minifier may rewrite 240ms as .24s, so accept either unit.
const milliseconds = (value: string) => {
  const time = value.trim(),
    amount = parseFloat(time);
  return Number.isFinite(amount)
    ? time.endsWith('ms')
      ? amount
      : time.endsWith('s')
        ? amount * 1000
        : amount
    : 0;
};
export function motion(pace: Pace = 'base'): KeyframeAnimationOptions {
  const tokens = getComputedStyle(document.documentElement);
  return {
    duration: milliseconds(tokens.getPropertyValue(`--motion-${pace}`)),
    easing: tokens.getPropertyValue('--motion-curve').trim() || 'ease-out'
  };
}
