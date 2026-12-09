/** The compact width the stylesheets use (styles/tokens.css). */
export const compact = '(width < 900px)';
/** A pair stacks when the text area is narrower than 60 rem (the `text` container query in styles/features). */
export const stackedPairs = (width: number) =>
  width < 60 * parseFloat(getComputedStyle(document.documentElement).fontSize);
