/** The same two widths the stylesheets use (styles/tokens.css): compact · regular · wide. */
export const compact = '(width < 900px)';
export const wide = '(width >= 1600px)';
/** A pair stacks when the text area is narrower than 60 rem (the `text` container query in styles/features). */
export const stackedPairs = (width: number) => width < 60 * parseFloat(getComputedStyle(document.documentElement).fontSize);
