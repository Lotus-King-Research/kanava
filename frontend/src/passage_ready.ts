import {api, editorTiming, notify, notifyUndo, operation} from './client';
import type {DraftSession} from './drafts';
import {passageLabel} from './labels';
import {cap, counted, spell, type PassageSummary} from './passage_conversation';
import {openSuggestions} from './reviews';
import type {Draft, Pair, SegmentState} from './types';

/** Mark Ready and what the inspector's foot says about it (weak spots T4, U2). Ready is the person's decision, and it
 * says what it does: the foot names the points still open, Ready records each of them as kept by that decision
 * (passage_points.py), and the notice that follows offers Undo. Nothing asks first. The row's ring only shows whether
 * the passage is Ready. The rules are the backend's Ready operation; this is the flow around it. */

export type DraftApproval = {revision: number; sequence: number};

/** The points Mark Ready would keep: those nobody answered, and those the translator was asked about. */
export const openPoints = (state: SegmentState) =>
  (state.points ?? []).filter(point => !point.decision || point.decision.outcome === 'ask');

/** What the Ready flow needs from the workbench. */
export interface ReadyHost {
  /** The translation edition open now. */
  edition(): string | undefined;
  active(): number | null;
  /** The active passage's state, as activate last read it. */
  state(): SegmentState | null;
  flush(): Promise<void>;
  activate(id: number): Promise<void>;
  session(id: number): DraftSession | undefined;
  editableSession(id: number, eid: string): Promise<DraftSession>;
  /** Mark Ready on an edited passage first accepts the edit. */
  acceptsOnReady(state: SegmentState): boolean;
  /** Ready started or finished on a passage: the foot's button and the row's ring follow. */
  busy(id: number, busy: boolean): void;
  /** Ready was saved or removed: the row, the counts and, when advancing, the next passage follow. */
  settled(id: number, eid: string, ready: boolean, advance: boolean): Promise<void>;
}

export class PassageReady {
  private flights = new Set<string>();
  constructor(private readonly host: ReadyHost) {}
  /** Whether Ready is being recorded on the passage now. */
  busy(eid: string | undefined, id: number | null) {
    return this.flights.has(`${eid}:${id}`);
  }
  /** Marks the passage Ready, or reopens its review when it is Ready. With an approval, the working draft is accepted
   * and marked Ready in one step. */
  async mark(id: number, advance = true, approval?: DraftApproval) {
    const eid = this.host.edition();
    if (!eid) return;
    await this.flight(id, eid, () => this.once(id, eid, advance, editorTiming('ready'), false, approval));
  }
  /** Accepts the passage's draft as its revision and leaves Ready alone: a review can then be asked of the wording. */
  async accept(id: number) {
    const eid = this.host.edition();
    if (!eid) return;
    await this.flight(id, eid, async () => {
      const host = this.host;
      await host.flush();
      if (host.edition() !== eid) return;
      // Read after the save: wording typed back to the accepted one leaves nothing to accept.
      await host.activate(id);
      if (host.edition() !== eid || host.active() !== id) return;
      if (!host.state()?.accept_on_ready) {
        notify('Nothing to accept: this is the accepted wording.');
        return;
      }
      await this.acceptDraft(id, eid, 'Accepted as it stands');
      if (host.edition() !== eid) return;
      notify('Draft accepted.');
      if (host.active() === id) await host.activate(id);
    });
  }
  private async flight(id: number, eid: string, work: () => Promise<void>) {
    const key = `${eid}:${id}`;
    if (this.flights.has(key)) return;
    this.flights.add(key);
    this.host.busy(id, true);
    try {
      await work();
    } finally {
      this.flights.delete(key);
      this.host.busy(id, false);
    }
  }
  /** Ready stays bound to the edition and passage it started on: a switch while it works ends it there. */
  private async once(
    id: number,
    eid: string,
    advance: boolean,
    timing: ReturnType<typeof editorTiming>,
    accepted = false,
    approval?: DraftApproval
  ): Promise<void> {
    const host = this.host;
    if (host.edition() !== eid) return;
    const seen = host.active() === id ? host.state() : null;
    await host.flush();
    if (host.edition() !== eid) return;
    // The server compares both versions in the write. A saved draft already on screen
    // needs no extra round trip and cannot be replaced by a newer draft from another window.
    const useSeen =
      seen?.segment.segment_id === id &&
      seen.accept_on_ready &&
      seen.draft &&
      seen.draft.sequence === host.session(id)?.sequence;
    if (!useSeen) await host.activate(id);
    if (host.edition() !== eid || host.active() !== id) return;
    const state = useSeen ? seen : host.state();
    if (!state || state.segment.segment_id !== id) return;
    if (!approval && !accepted && state.accept_on_ready && state.draft) {
      // Accept the exact locally saved draft in the same transaction as Ready. An edit
      // from another window between flush and activate must never become our approval.
      const session = host.session(id);
      if (!session || session.conflicted || session.dirty || session.composing)
        throw new Error('The draft changed. Review the current draft before marking Ready.');
      approval = {sequence: session.sequence, revision: session.revision};
    }
    if (
      approval &&
      (approval.sequence !== state.draft?.sequence || approval.revision !== (state.head?.revision ?? 0))
    ) {
      throw new Error('The draft changed. Review the current draft before marking Ready.');
    }
    const edited = !approval && !accepted && host.acceptsOnReady(state);
    const accept = async (): Promise<void> => {
      await this.acceptDraft(id, eid, 'Accepted when marked Ready');
      return this.once(id, eid, advance, timing, true);
    };
    if (!state.head && !approval) {
      if (edited) return accept();
      throw new Error('Translate this passage before marking Ready.');
    }
    // After accepting, Ready is set, never toggled: another window may already have marked the new revision Ready.
    const target = !!approval || accepted || !state.ready;
    if (accepted && state.ready) return this.done(id, eid, true, advance, 0, state.head!.revision);
    let result: {revision?: number; kept?: number; pair?: Pair; draft?: Draft};
    try {
      // Ready keeps the wording on whatever is still open, as the foot said before it was pressed (Q14).
      result = await api(`/editions/${eid}/segments/${id}/ready`, 'POST', {
        revision: approval?.revision ?? state.head!.revision,
        acknowledge_findings: target,
        ready: target,
        ...(approval ? {accept_draft: {sequence: approval.sequence}} : {})
      });
    } catch (error) {
      // The backend's code for a draft that was never accepted (its name is from when each word was linked).
      if (edited && (error as {code?: string}).code === 'ALIGNMENT_INCOMPLETE') return accept();
      throw error;
    }
    timing('save');
    if (result.pair && result.draft && host.edition() === eid) {
      const session = host.session(id);
      if (session && session.sequence < result.draft.sequence) session.replace(result.draft, result.pair);
    }
    await this.done(id, eid, target, advance, result.kept ?? 0, result.revision ?? state.head!.revision);
    if (target && advance) timing('advance');
  }
  private async done(
    id: number,
    eid: string,
    ready: boolean,
    advance: boolean,
    kept: number,
    revision: number
  ) {
    if (this.host.edition() !== eid) return;
    if (ready)
      notifyUndo(
        `${passageLabel(id)} marked Ready.${kept ? ` ${cap(counted(kept, 'point', 'points'))} recorded as kept.` : ''}`,
        () => this.flight(id, eid, () => this.undo(id, eid, revision))
      );
    else notify('Ready marking removed.');
    await this.host.settled(id, eid, ready, advance);
  }
  /** Undo takes back that one Ready, on the revision it was given, from wherever you are now. It never marks Ready. */
  private async undo(id: number, eid: string, revision: number) {
    await api(`/editions/${eid}/segments/${id}/ready`, 'POST', {
      revision,
      acknowledge_findings: false,
      ready: false
    });
    notify('Ready marking removed.');
    await this.host.settled(id, eid, false, false);
  }
  /** Accepts the passage's edited text as its revision. */
  private async acceptDraft(id: number, eid: string, reason: string) {
    const session = await this.host.editableSession(id, eid);
    await session.flush();
    if (session.conflicted)
      throw new Error('This passage changed in another window. Check it before accepting it.');
    const result = await api<{revision: Pair; draft: Draft}>(
      `/editions/${eid}/segments/${id}/commit`,
      'POST',
      {
        operation_id: operation(),
        expected_sequence: session.sequence,
        expected_parent_revision: session.revision,
        reason
      }
    );
    session.replace(result.draft, result.revision);
  }
}

/** What the foot says: where the passage stands, and what Mark Ready will do. */
export interface FootWords {
  head: string;
  sentence: string;
  working: boolean;
}
export interface FootContext {
  acceptsOnReady: boolean;
  /** Open notes on the passage, while the conversation has not counted its threads. */
  notes: number;
  /** Every passage in the view is Ready. */
  complete: boolean;
}
export function footWords(
  state: SegmentState | null,
  summary: PassageSummary | null,
  context: FootContext
): FootWords {
  const fix = state?.fix,
    active = !!fix && ['queued', 'running', 'paused', 'blocked', 'failed'].includes(fix.state ?? '');
  const running = active && ['queued', 'running'].includes(fix!.state ?? '');
  let head = '',
    sentence = '';
  if (!state) {
    head = '';
    sentence = '';
  } else if (!state.head) {
    head = 'Not translated yet';
    sentence = context.acceptsOnReady
      ? 'Mark Ready accepts this draft as its first revision.'
      : 'Translate this passage before marking Ready.';
  } else if (state.ready) {
    head = 'Ready';
    sentence = state.needs_policy_review
      ? 'The glossary or guidelines changed after approval.'
      : 'Reopen the review to work on this passage.';
  } else if (active) {
    head =
      fix!.state === 'paused'
        ? 'Revision paused'
        : fix!.state === 'blocked'
          ? 'Revision blocked'
          : fix!.state === 'failed'
            ? 'Revision failed'
            : fix!.stage === 'fix_review'
              ? 'The reviewer is checking the revision'
              : 'The translator is revising';
    sentence =
      fix!.error ||
      (fix!.state === 'paused'
        ? 'It continues when you resume it.'
        : running
          ? 'The review comes back here when the round is done.'
          : 'Try the round again, or settle the points yourself.');
  } else {
    const reviewed = state.reviews.some(review => review.reviewer_kind === 'ai');
    const points = openPoints(state),
      n = points.length,
      asked = points.filter(point => point.decision?.outcome === 'ask').length;
    // Until the conversation has counted its threads, the open points, suggestions and notes stand in.
    const yours = summary ? summary.yours : n - asked + openSuggestions(state),
      others = summary
        ? summary.yours + summary.translator + summary.open
        : openSuggestions(state) + context.notes;
    const translator = summary ? summary.translator : asked;
    // Ready is only ever the person's decision (E1, Q15): a reviewed passage is "Reviewed", never "Ready for review".
    head = summary?.writing
      ? 'The translator is writing a reply'
      : yours
        ? 'Waiting for you'
        : translator
          ? 'Waiting for the translator'
          : reviewed
            ? others
              ? 'Reviewed'
              : 'Reviewed · nothing open'
            : state.review_request === 'waiting'
              ? 'Waiting for the reviewer'
              : 'Not reviewed yet';
    const these = cap(counted(n, 'point', 'points'));
    const standing = !asked
      ? `${these} ${n === 1 ? 'is' : 'are'} yours`
      : asked === n
        ? `${these} ${n === 1 ? 'waits' : 'wait'} for the translator`
        : `${these} are open, ${spell(asked)} with the translator`;
    // Ready keeps the wording: it records the open points as kept, which it says before it is pressed (Q14).
    sentence = n
      ? `${standing}. Mark Ready keeps the wording and records ${n === 1 ? 'it' : n === 2 ? 'both' : `all ${spell(n)}`} as kept.`
      : others
        ? 'Mark Ready keeps the current wording.'
        : reviewed
          ? 'Nothing is open.'
          : state.review_request === 'waiting'
            ? 'The review comes back here when it is done.'
            : 'Ready records that you reviewed it yourself.';
  }
  if (state && context.complete) sentence = 'All passages in this view are Ready.';
  return {head, sentence, working: running};
}
