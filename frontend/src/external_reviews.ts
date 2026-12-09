import {api, button, el} from './client';
import {timestamp} from './dates';

type FourParts = {question: string; alternatives: string; evidence: string; decision: string};
type Data = Record<string, unknown>;
interface Currentness {
  input_stale: boolean;
  output_stale: boolean;
  reasons: string[];
  current_binding: string | null;
}
interface Verification extends FourParts {
  verification_id: string;
  reviewer_id: string;
  outcome: string;
  confidence: number;
  severity: string;
  context_id: string;
  cited_reference_ids: string[];
  independence: 'self_check' | 'independent_declared_identity';
  stale: boolean;
  effective: boolean;
  resolved: boolean;
  created_at?: string;
  [key: string]: unknown;
}
interface ReviewRecord extends FourParts {
  record_id: string;
  run_id: string;
  segment_id: number;
  reviewer_id: string;
  context_id: string;
  outcome: string;
  confidence: number;
  severity: string;
  created_at: string;
  updated_at: string;
  entity_version?: number;
  currentness?: Currentness;
  reviewer?: Data;
  binding?: Data;
  evidence_context_id?: string;
  cited_reference_ids: string[];
  exact_edit: Data | null;
  correction: Data | null;
  correction_history?: Data[];
  verifications?: Verification[];
  shared_analysis_ids?: string[];
  independently_verified?: boolean;
  unresolved_verification_ids?: string[];
  reading?: Data;
  shared_analyses?: Data[];
  verification_uncertain?: boolean;
  verification_source_limited?: boolean;
  [key: string]: unknown;
}
interface RecordPage {
  items: ReviewRecord[];
  total: number;
  next_offset: number | null;
}
interface EvidenceItem {
  reference_id: string;
  kind: string;
  record_ref: string;
  content?: unknown;
  content_fragment?: string;
  part: number;
  parts: number;
  [key: string]: unknown;
}
interface EvidencePage {
  items: EvidenceItem[];
  total: number;
  next_offset: number | null;
  page_bytes: number;
  byte_limit: number;
  execution_delivery_receipt: false;
  [key: string]: unknown;
}

const labels = ['question', 'alternatives', 'evidence', 'decision'] as const;
const humanize = (value: string) => value.replaceAll('_', ' ');
const object = (value: unknown): Data =>
  value && typeof value === 'object' && !Array.isArray(value) ? (value as Data) : {};
const text = (value: unknown) => (typeof value === 'string' ? value : '');
const exact = (value: unknown) => el('pre', 'external-review-exact', JSON.stringify(value, null, 2));
const disclosure = (label: string, className = '') => {
  const node = el('details', 'external-review-disclosure ' + className),
    body = el('div', 'external-review-detail-body');
  node.append(el('summary', '', label), body);
  return {node, body};
};
const currentness = (value?: Currentness) =>
  !value
    ? 'Review status unknown'
    : value.output_stale
      ? 'Review out of date'
      : value.input_stale
        ? 'Earlier input · correction is current'
        : 'Review current';
const reasons = (value?: Currentness) => (value?.reasons ?? []).map(humanize).join(' · ');
const outcome = (value: string) =>
  (
    ({
      keep: 'Keep current wording',
      correct: 'Correction supported',
      supported_ambiguity: 'Supported ambiguity',
      needs_investigation: 'Needs investigation',
      source_limited: 'Source limitation'
    }) as Record<string, string>
  )[value] ?? humanize(value);

function parts(value: FourParts) {
  const root = el('div', 'external-review-parts');
  for (const key of labels) {
    const section = el('section', 'external-review-part');
    section.dataset.reviewAnchor = key;
    section.append(
      el('h5', '', key[0].toUpperCase() + key.slice(1)),
      el('p', 'external-review-prose', value[key])
    );
    root.append(section);
  }
  return root;
}

/** Keep native scroll position and the first visible stable section when a poll adds content above it. */
function retainPosition(root: HTMLElement, change: () => void) {
  const anchors: {node: HTMLElement; scroll: HTMLElement; top: number}[] = [];
  for (let scroll = root.parentElement; scroll; scroll = scroll.parentElement) {
    if (
      scroll.scrollHeight <= scroll.clientHeight ||
      !/(auto|scroll)/.test(getComputedStyle(scroll).overflowY)
    )
      continue;
    const bounds = scroll.getBoundingClientRect();
    const anchor = [...root.querySelectorAll<HTMLElement>('[data-review-anchor]')].find(node => {
      const rect = node.getBoundingClientRect();
      return rect.bottom > bounds.top && rect.top < bounds.bottom;
    });
    if (anchor) anchors.push({node: anchor, scroll, top: anchor.getBoundingClientRect().top});
  }
  change();
  for (const {node, scroll, top} of anchors)
    if (node.isConnected) scroll.scrollTop += node.getBoundingClientRect().top - top;
}

/** Pinned evidence is inspectable without recording a fictitious delivery to the external reviewer. */
class EvidencePanel {
  readonly node: HTMLDetailsElement;
  private body: HTMLDivElement;
  private list = el('div');
  private status = el('p', 'muted');
  private paging = el('div', 'external-review-paging');
  private loaded = 0;
  private pending = false;
  private seen = new Set<string>();
  constructor(
    private contextId: string,
    private citations: string[]
  ) {
    const pane = disclosure('Retained evidence', 'external-review-evidence');
    this.node = pane.node;
    this.body = pane.body;
    this.body.append(this.status, this.list, this.paging);
    this.node.addEventListener('toggle', () => {
      if (this.node.open && !this.loaded && !this.pending) void this.load(0);
    });
  }
  setCitations(citations: string[]) {
    this.citations = citations;
    for (const row of this.list.querySelectorAll<HTMLElement>('[data-reference-id]'))
      row.querySelector('h5')!.textContent =
        humanize(row.dataset.kind!) +
        (citations.includes(row.dataset.referenceId!) ? ' · cited' : '') +
        (Number(row.dataset.parts) > 1 ? ` · part ${row.dataset.part} of ${row.dataset.parts}` : '');
  }
  private async load(offset: number) {
    if (this.pending) return;
    this.pending = true;
    try {
      const page = await api<EvidencePage>(
        `/review-contexts/${encodeURIComponent(this.contextId)}/evidence?offset=${offset}&limit=20`
      );
      if (!this.node.isConnected) return;
      for (const item of page.items) {
        const key = `${item.reference_id}:${item.part}`;
        if (this.seen.has(key)) continue;
        this.seen.add(key);
        const row = el('article', 'external-evidence-item'),
          content = object(item.content);
        row.dataset.referenceId = item.reference_id;
        row.dataset.reviewAnchor = key;
        row.dataset.kind = item.kind;
        row.dataset.part = String(item.part);
        row.dataset.parts = String(item.parts);
        row.append(
          el(
            'h5',
            '',
            humanize(item.kind) +
              (this.citations.includes(item.reference_id) ? ' · cited' : '') +
              (item.parts > 1 ? ` · part ${item.part} of ${item.parts}` : '')
          )
        );
        if (item.content_fragment !== undefined)
          row.append(el('pre', 'external-review-exact', item.content_fragment));
        for (const key of [
          'title',
          'source_text',
          'target_text',
          'body',
          'anchor_text',
          'headword',
          'preferred',
          'definition',
          'context',
          'passage',
          'reading',
          'alt'
        ]) {
          const value = text(content[key]);
          if (!value) continue;
          const line = el('div', 'external-evidence-excerpt');
          line.append(el('small', 'muted', humanize(key)), el('p', 'external-review-prose', value));
          row.append(line);
        }
        if (content.state || content.anchor_status)
          row.append(
            el(
              'p',
              'muted',
              [text(content.state), content.anchor_status ? 'Anchor: ' + text(content.anchor_status) : '']
                .filter(Boolean)
                .join(' · ')
            )
          );
        if (Array.isArray(content.anchor_stale_reasons) && content.anchor_stale_reasons.length)
          row.append(el('p', 'finding', 'Stale anchor: ' + content.anchor_stale_reasons.join(' · ')));
        if (Array.isArray(content.unavailable) && content.unavailable.length)
          row.append(
            el(
              'p',
              'finding',
              `${content.unavailable.length} unavailable references or assets · see reference details.`
            )
          );
        if (
          Array.isArray(content.attachment_passages_outside_window) &&
          content.attachment_passages_outside_window.length
        ) {
          row.append(
            el(
              'p',
              'finding',
              `${content.attachment_passages_outside_window.length} attachment passages outside the review context.`
            )
          );
          for (const entry of content.attachment_passages_outside_window) {
            const attachment = object(entry);
            if (typeof attachment.artifact_url === 'string') {
              const url = new URL(attachment.artifact_url, location.origin);
              if (url.origin === location.origin && ['http:', 'https:'].includes(url.protocol)) {
                const link = el(
                  'a',
                  'external-evidence-link',
                  `Passage ${attachment.segment_id} · source retained, not delivered`
                );
                link.href = url.href;
                link.target = '_blank';
                link.rel = 'noopener';
                row.append(link);
              }
            }
          }
        }
        if (content.image_available === true && typeof content.artifact_url === 'string') {
          const url = new URL(content.artifact_url, location.origin);
          if (url.origin === location.origin && ['http:', 'https:'].includes(url.protocol)) {
            const picture = el('img', 'external-evidence-image');
            picture.src = url.href;
            picture.alt = text(content.alt) || 'Retained source image';
            picture.loading = 'lazy';
            row.append(picture);
          }
        }
        if (content.image_available === false) row.append(el('p', 'finding', 'Source image unavailable.'));
        const retained = disclosure(
          'Reference details · ' + item.reference_id + (item.parts > 1 ? ` · part ${item.part}` : '')
        );
        retained.body.append(exact(item));
        row.append(retained.node);
        this.list.append(row);
      }
      this.loaded = this.seen.size;
      this.status.textContent = `${this.loaded} of ${page.total} evidence parts loaded`;
      this.paging.replaceChildren();
      if (page.next_offset !== null)
        this.paging.append(button('More evidence', () => this.load(page.next_offset!), 'quiet'));
    } catch (error) {
      this.status.textContent = (error as Error).message;
      this.paging.replaceChildren(button('Retry evidence', () => this.load(offset), 'quiet'));
    } finally {
      this.pending = false;
    }
  }
}

class ReviewCard {
  readonly root = el('article', 'external-review-card');
  private heading = el('h4');
  private meta = el('p', 'external-review-meta muted');
  private state = el('p', 'external-review-currentness');
  private dependencies = el('p', 'finding');
  private prose: HTMLElement;
  private support = el('div');
  private evidence: EvidencePanel;
  private correction = disclosure('Correction', 'external-review-correction');
  private verification = disclosure('Verification', 'external-review-verifications');
  private history = disclosure('Attribution, binding and history', 'external-review-history');
  private reading = disclosure('Initial source reading', 'external-review-reading');
  private signature = '';
  private historyLoaded = false;
  private contextId: string;
  private verificationSignature = '';
  private correctionSignature = '';
  private supportSignature = '';
  private readingSignature = '';
  private record: ReviewRecord;
  constructor(record: ReviewRecord, navigate?: () => void | Promise<void>) {
    this.record = record;
    this.contextId = record.evidence_context_id ?? record.context_id;
    this.root.dataset.reviewRecord = record.record_id;
    this.prose = parts(record);
    this.evidence = new EvidencePanel(this.contextId, record.cited_reference_ids);
    const header = el('div', 'external-review-card-header');
    header.append(this.heading);
    if (navigate) header.append(button('Current passage', navigate, 'quiet'));
    this.root.append(
      header,
      this.meta,
      this.state,
      this.dependencies,
      this.prose,
      this.support,
      this.evidence.node,
      this.reading.node,
      this.correction.node,
      this.verification.node,
      this.history.node
    );
    this.history.node.addEventListener('toggle', () => {
      if (this.history.node.open && !this.historyLoaded) void this.loadHistory();
    });
    this.update(record);
  }
  update(record: ReviewRecord) {
    const signature = JSON.stringify(record);
    if (signature === this.signature) return;
    this.signature = signature;
    this.record = record;
    this.heading.textContent = outcome(record.outcome);
    const session = record.reviewer;
    this.meta.replaceChildren(
      el(
        'span',
        '',
        `${record.reviewer_id} · external session${session?.tool ? ' · ' + text(session.tool) : ''}${session?.model ? ' / ' + text(session.model) : ''} · confidence ${record.confidence} · severity ${humanize(record.severity)} · `
      ),
      timestamp(record.updated_at)
    );
    this.state.textContent =
      currentness(record.currentness) +
      (record.independently_verified ? ' · verified by a separate declared identity' : '');
    this.state.dataset.current = record.currentness ? String(!record.currentness.output_stale) : 'unknown';
    this.dependencies.textContent = [
      reasons(record.currentness),
      record.verification_uncertain ? 'Verification uncertain' : '',
      record.verification_source_limited ? 'Verification limited by source' : ''
    ]
      .filter(Boolean)
      .join(' · ');
    this.dependencies.hidden = !this.dependencies.textContent;
    labels.forEach((key, index) => {
      const node = this.prose.children[index].querySelector('p')!;
      if (node.textContent !== record[key]) node.textContent = record[key];
    });
    const contextId = record.evidence_context_id ?? record.context_id;
    if (contextId !== this.contextId) {
      this.contextId = contextId;
      const evidence = new EvidencePanel(contextId, record.cited_reference_ids);
      this.evidence.node.replaceWith(evidence.node);
      this.evidence = evidence;
    }
    this.evidence.setCitations(record.cited_reference_ids);
    const supportSignature = JSON.stringify(record.shared_analyses ?? []);
    if (supportSignature !== this.supportSignature) {
      this.supportSignature = supportSignature;
      this.support.replaceChildren();
      for (const shared of record.shared_analyses ?? []) {
        const pane = disclosure(
          'Shared analysis · passages ' +
            (Array.isArray(shared.segment_ids) ? shared.segment_ids.join(', ') : '')
        );
        pane.body.append(
          el('p', 'external-review-prose', text(shared.analysis)),
          el('small', 'muted', text(shared.analysis_id))
        );
        this.support.append(pane.node);
      }
    }
    const readingSignature = JSON.stringify(record.reading ?? null);
    if (readingSignature !== this.readingSignature) {
      this.readingSignature = readingSignature;
      this.reading.body.replaceChildren();
      if (record.reading)
        this.reading.body.append(
          el('p', 'external-review-prose', text(record.reading.initial_analysis)),
          el('p', 'muted', 'Prior exposure: ' + humanize(text(record.reading.prior_exposure)))
        );
      else this.reading.body.append(el('p', 'muted', 'Initial reading unavailable.'));
    }
    const correctionSignature = JSON.stringify([
      record.exact_edit,
      record.correction,
      record.correction_history
    ]);
    if (correctionSignature !== this.correctionSignature) {
      this.correctionSignature = correctionSignature;
      this.correction.body.replaceChildren();
      const change = record.exact_edit,
        applied = record.correction;
      this.correction.body.append(
        el(
          'p',
          'muted',
          applied
            ? 'Correction applied to draft.'
            : change
              ? 'Proposed correction · application unrecorded.'
              : 'No correction.'
        )
      );
      if (change)
        this.correction.body.append(
          el('small', 'muted', 'Before'),
          el('p', 'external-review-prose before', text(change.old_text)),
          el('small', 'muted', 'After'),
          el('p', 'external-review-prose after', text(change.new_text))
        );
      if (applied) this.correction.body.append(exact(applied));
      for (const earlier of record.correction_history ?? []) {
        if (applied?.proposal_id === earlier.proposal_id) continue;
        const retained = disclosure(
          `Earlier correction · draft ${earlier.draft_sequence} · ${text(earlier.editor_id)}`
        );
        retained.body.append(exact(earlier));
        for (const [key, label] of [
          ['input_binding_ref', 'Recorded input binding'],
          ['output_binding_ref', 'Applied output binding']
        ]) {
          if (typeof earlier[key] === 'string') {
            const link = el('a', 'external-evidence-link', label);
            link.href = '/api/artifacts/' + encodeURIComponent(earlier[key]);
            link.target = '_blank';
            link.rel = 'noopener';
            retained.body.append(link);
          }
        }
        this.correction.body.append(retained.node);
      }
    }
    const verificationSignature = JSON.stringify([record.verifications, record.unresolved_verification_ids]);
    if (verificationSignature !== this.verificationSignature) {
      this.verificationSignature = verificationSignature;
      this.verification.body.replaceChildren();
      for (const value of record.verifications ?? []) {
        const row = el('article', 'external-verification');
        row.dataset.reviewAnchor = value.verification_id;
        const independence =
          value.independence === 'independent_declared_identity' ? 'Separate verification' : 'Self-check';
        const status = value.stale
          ? 'Outdated verification · output, decision or evidence changed'
          : value.resolved
            ? 'Resolved by adjudication'
            : value.effective
              ? 'Current verification'
              : 'Superseded verification';
        row.append(
          el('h5', '', `${independence} · ${humanize(value.outcome)}`),
          el(
            'p',
            'muted',
            `${value.reviewer_id}${value.independence === 'independent_declared_identity' ? ' · distinct declared identity' : ''} · confidence ${value.confidence} · severity ${humanize(value.severity)}`
          ),
          el('p', 'muted', status),
          parts(value)
        );
        if (record.unresolved_verification_ids?.includes(value.verification_id))
          row.append(el('p', 'finding', 'Disagreement unresolved'));
        const detail = disclosure('Verification attribution and evidence');
        const evidence = new EvidencePanel(value.context_id, value.cited_reference_ids);
        detail.body.append(exact(value), evidence.node);
        row.append(detail.node);
        this.verification.body.append(row);
      }
      if (!record.verifications?.length)
        this.verification.body.append(el('p', 'muted', 'No verification recorded.'));
    }
    this.historyLoaded = false;
    if (this.history.node.open) void this.loadHistory();
  }
  private async loadHistory() {
    this.historyLoaded = true;
    try {
      const value = await api<unknown>(`/review-records/${encodeURIComponent(this.record.record_id)}`);
      if (this.root.isConnected) {
        this.history.body.replaceChildren(exact(value));
        const previous = object(value).previous_record_ref;
        if (typeof previous === 'string') {
          const link = el('a', '', 'Previous retained version');
          link.href = '/api/artifacts/' + encodeURIComponent(previous);
          link.target = '_blank';
          link.rel = 'noopener';
          this.history.body.append(link);
        }
      }
    } catch (error) {
      this.historyLoaded = false;
      this.history.body.replaceChildren(el('p', 'finding', (error as Error).message));
    }
  }
  matches(record: ReviewRecord) {
    return this.signature === JSON.stringify(record);
  }
  deferUpdate() {
    this.state.textContent = 'Update pending';
    this.state.dataset.current = 'unknown';
  }
}

/** One read-only view of the API records, shared by the existing Review and passage Notes surfaces. */
export class ExternalReviewPane {
  readonly root = el('section', 'pane-section external-reviews');
  private status = el('p', 'external-review-status muted');
  private list = el('div');
  private update = button('Show review update', () => this.load(this.offset, true), 'quiet');
  private paging = el('div', 'external-review-paging');
  private cards = new Map<string, ReviewCard>();
  private timer = 0;
  private ticket = 0;
  private offset = 0;
  private loading = false;
  private alive = true;
  constructor(
    private editionId: string,
    private segmentId: number,
    private navigate?: () => void | Promise<void>
  ) {
    const header = el('div', 'pane-section-header');
    header.append(el('h3', 'pane-section-label', 'External review'));
    this.update.hidden = true;
    this.root.append(header, this.status, this.update, this.list, this.paging);
    // A passage with no external review shows no section for it (coherence review A5); it keeps polling, so a review
    // that arrives appears in place.
    this.root.dataset.empty = 'true';
    this.status.setAttribute('role', 'status');
    this.timer = window.setTimeout(() => void this.poll(), 0);
  }
  private async poll() {
    if (!this.alive || !this.root.isConnected) return;
    if (!this.loading && !this.root.closest('[hidden], [inert]')) await this.load(this.offset, false);
    if (this.alive && this.root.isConnected) this.timer = window.setTimeout(() => void this.poll(), 2000);
  }
  private async load(offset: number, explicit: boolean) {
    if (this.loading) return;
    this.loading = true;
    const ticket = ++this.ticket;
    try {
      const page = await api<RecordPage>(
        `/editions/${encodeURIComponent(this.editionId)}/segments/${this.segmentId}/external-reviews?offset=${offset}&limit=20`
      );
      if (!this.alive || !this.root.isConnected || ticket !== this.ticket) return;
      // Polls leave a focused disclosure/control or a selected passage of review prose intact.
      const selection = getSelection();
      if (
        !explicit &&
        (this.list.contains(document.activeElement) ||
          (selection && !selection.isCollapsed && this.list.contains(selection.anchorNode)))
      ) {
        const changed = page.items.filter(record => !this.cards.get(record.record_id)?.matches(record));
        if (changed.length || this.cards.size !== page.items.length) {
          this.update.hidden = false;
          this.status.textContent = 'Review update available.';
          for (const record of changed) this.cards.get(record.record_id)?.deferUpdate();
        }
        return;
      }
      retainPosition(this.root, () => {
        this.update.hidden = true;
        if (offset !== this.offset) {
          this.list.replaceChildren();
          this.cards.clear();
        }
        this.offset = offset;
        const present = new Set(page.items.map(record => record.record_id));
        for (const [id, card] of this.cards)
          if (!present.has(id)) {
            card.root.remove();
            this.cards.delete(id);
          }
        for (const record of page.items) {
          let card = this.cards.get(record.record_id);
          if (!card) {
            card = new ReviewCard(record, this.navigate);
            this.cards.set(record.record_id, card);
            this.list.append(card.root);
          } else card.update(record);
        }
        let previous: HTMLElement | null = null;
        for (const record of page.items) {
          const node = this.cards.get(record.record_id)!.root;
          if (previous ? previous.nextElementSibling !== node : this.list.firstElementChild !== node) {
            if (previous) previous.after(node);
            else this.list.prepend(node);
          }
          previous = node;
        }
        this.status.textContent = page.total
          ? `${offset + 1}–${offset + page.items.length} of ${page.total} review records · one page loaded`
          : 'No external review recorded for this passage.';
        if (page.total) delete this.root.dataset.empty;
        else this.root.dataset.empty = 'true';
        // The navigation controls are stable while a reader has keyboard focus there.
        if (explicit || !this.paging.contains(document.activeElement)) {
          const focused = this.paging.contains(document.activeElement);
          this.paging.replaceChildren();
          if (offset)
            this.paging.append(
              button('Previous reviews', () => this.load(Math.max(0, offset - 20), true), 'quiet')
            );
          if (page.next_offset !== null)
            this.paging.append(button('More reviews', () => this.load(page.next_offset!, true), 'quiet'));
          if (focused) this.paging.querySelector('button')?.focus({preventScroll: true});
        }
      });
    } catch (error) {
      if (ticket === this.ticket) this.status.textContent = (error as Error).message;
    } finally {
      if (ticket === this.ticket) this.loading = false;
    }
  }
  dispose() {
    this.alive = false;
    this.ticket++;
    clearTimeout(this.timer);
  }
}
