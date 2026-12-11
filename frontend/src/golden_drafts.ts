import {recoveryStorage} from './account';

/** A reading picked at a variant and not yet recorded, with what was written for each reading picked there, so going
 * back to a reading brings its reason back too. */
export interface ReadingDraft {
  reading: number;
  reasons: Record<string, string>;
}
interface Site {
  variant_id: number;
  /** The variant's stable key: its place (`variant_id`) moves on when an editor adds a variant before it. */
  site?: string;
  /** The edition's reading at the variant now. */
  reading: number;
  decision: {reading: number; reason: string} | null;
}

/** Changes not yet recorded, by variant, kept in this browser per account and preparation: another variant, a turned
 * page, the other view, Close or a reload never loses them, and the Text view and the Deck share them. Each change is
 * written at once and merged into what is stored, so two windows never wipe each other's drafts. Recording a reading
 * at the variant clears its draft. A draft is kept under the variant's site, which stays when added variants renumber
 * the ones after them (a collation variant's site is its first number, so older drafts still find it). */
const key = (preparation: string) => 'golden-drafts:' + preparation;
const siteKey = (site: Pick<Site, 'variant_id' | 'site'>) => site.site ?? String(site.variant_id);

function stored(preparation: string): Record<string, ReadingDraft> {
  try {
    const value = JSON.parse(recoveryStorage.getItem(key(preparation)) ?? '{}') as unknown;
    return value && typeof value === 'object' ? (value as Record<string, ReadingDraft>) : {};
  } catch {
    return {};
  }
}

/** A stored draft as this version writes it; anything else (an older or damaged entry) counts as none. */
const valid = (draft: ReadingDraft | undefined) =>
  draft && Number.isInteger(draft.reading) && draft.reasons && typeof draft.reasons === 'object'
    ? draft
    : undefined;

export function readingDraft(
  preparation: string,
  site: Pick<Site, 'variant_id' | 'site'>
): ReadingDraft | undefined {
  return valid(stored(preparation)[siteKey(site)]);
}

/** The reason the editor would record with `reading`: what they wrote for it, else the recorded reason when it is the
 * recorded reading, else nothing. */
export function draftReason(site: Site, reading: number, draft = undefined as ReadingDraft | undefined) {
  return draft?.reasons[String(reading)] ?? (site.decision?.reading === reading ? site.decision.reason : '');
}

/** Whether the variant has a change that is not recorded: another reading picked, or another reason written for it. */
export function pendingChange(site: Site, draft: ReadingDraft | undefined) {
  if (!draft) return false;
  if (draft.reading !== site.reading) return true;
  const recorded = site.decision?.reading === draft.reading ? site.decision.reason : '';
  return draftReason(site, draft.reading, draft).trim() !== recorded.trim();
}

/** Keeps the editor's pick and reason at a variant. A draft that holds nothing beyond what is recorded is removed. */
export function keepDraft(preparation: string, site: Site, reading: number, reason?: string) {
  const all = stored(preparation),
    id = siteKey(site);
  const draft: ReadingDraft = {reading, reasons: {...(valid(all[id])?.reasons ?? {})}};
  if (reason !== undefined) draft.reasons[String(reading)] = reason;
  // Reasons equal to what is recorded (or empty where nothing is) add nothing.
  for (const [at, text] of Object.entries(draft.reasons))
    if (text.trim() === (site.decision?.reading === Number(at) ? site.decision.reason : '').trim())
      delete draft.reasons[at];
  if (draft.reading === site.reading && !Object.keys(draft.reasons).length) delete all[id];
  else all[id] = draft;
  write(preparation, all);
}

/** Drops the draft at a variant: once its reading is recorded, or when the editor discards it. */
export function clearDraft(preparation: string, site: Pick<Site, 'variant_id' | 'site'>) {
  const all = stored(preparation),
    id = siteKey(site);
  if (!(id in all)) return;
  delete all[id];
  write(preparation, all);
}

/** Which of these variants have a change that is not recorded. */
export function pendingVariants(preparation: string, sites: readonly Site[]) {
  const all = stored(preparation);
  return new Set(
    sites.filter(site => pendingChange(site, valid(all[siteKey(site)]))).map(site => site.variant_id)
  );
}

function write(preparation: string, all: Record<string, ReadingDraft>) {
  try {
    if (Object.keys(all).length) recoveryStorage.setItem(key(preparation), JSON.stringify(all));
    else recoveryStorage.removeItem(key(preparation));
  } catch {
    // A full or unavailable storage keeps the draft for this session only: the view still holds it.
  }
}
