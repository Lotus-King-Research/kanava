import {describe, expect, it, vi} from 'vitest';
import {
  connectionMessage,
  describe as chip,
  type ProcessingSummary,
  reason,
  segmentationStatus
} from '../../frontend/src/processing_status';

// The chip's words need no elements; client.ts is for the processing panel alone.
vi.mock('../../frontend/src/client', () => ({}));

type Job = NonNullable<ProcessingSummary['active']>;
const job = (more: Partial<Job>): Job => ({
  job_id: 'j1',
  kind: 'pipeline',
  state: 'running',
  stage: null,
  segment: null,
  completed: 0,
  total: 0,
  failed: 0,
  error: null,
  ...more
});
const summary = (
  state: ProcessingSummary['state'],
  more: Partial<ProcessingSummary> = {}
): ProcessingSummary => ({
  state,
  counts: {running: 0, queued: 0, paused: 0, blocked: 0, failed: 0},
  active: null,
  attention: [],
  worker_running: true,
  ...more
});
const error = (code: string) => ({code, message: code});

describe('connectionMessage', () => {
  it('says whether the check covers reviews', () => {
    const connected = 'The translation AI is connected: Codex (1.2.3).';
    expect(connectionMessage({cli_version: '1.2.3', provider: 'codex', review_provider: 'codex'})).toBe(
      `${connected} Reviews use the same connection.`
    );
    expect(connectionMessage({cli_version: '1.2.3', provider: 'codex', review_provider: 'claude'})).toBe(
      `${connected} Reviews use Claude, which this check does not cover.`
    );
  });
  it('never takes a missing review connection as covered (#386)', () => {
    const uncovered =
      'The review connection is unknown or unavailable, so this check does not cover reviews.';
    expect(connectionMessage({cli_version: '0.9', provider: 'local', review_provider: null})).toBe(
      `The translation AI is connected: local (0.9). ${uncovered}`
    );
    // With neither connection named, the missing review connection still never counts as the same one.
    expect(connectionMessage({cli_version: '0.9'})).toBe(
      `The translation AI is connected: the AI (0.9). ${uncovered}`
    );
  });
});

describe('reason', () => {
  it('words a known code, writes an unknown one plainly, and says nothing without one', () => {
    expect(reason('RATE_LIMITED')).toBe('rate limited');
    expect(reason('QUOTA_GONE_AWAY')).toBe('quota gone away');
    expect(reason(undefined)).toBe('');
  });
});

describe('the chip', () => {
  it('is idle with no summary, or nothing to do', () => {
    expect(chip(null)).toEqual({text: 'Idle', tone: 'idle'});
    expect(chip(summary('idle'))).toEqual({text: 'Idle', tone: 'idle'});
  });
  it('gives why work is blocked, from the running job or the first one waiting', () => {
    expect(chip(summary('blocked', {active: job({error: error('AUTHENTICATION_REQUIRED')})}))).toEqual({
      text: 'Blocked · sign-in needed',
      tone: 'attention'
    });
    const waiting = {job_id: 'j2', kind: 'review', state: 'blocked', error: error('NETWORK_UNAVAILABLE')};
    expect(chip(summary('blocked', {attention: [waiting]})).text).toBe('Blocked · no network');
    expect(chip(summary('blocked')).text).toBe('Blocked · reason unknown');
  });
  it('counts failed passages', () => {
    expect(chip(summary('failed', {active: job({failed: 1})}))).toEqual({
      text: 'Failed · 1 passage',
      tone: 'attention'
    });
    expect(chip(summary('failed', {active: job({failed: 3})})).text).toBe('Failed · 3 passages');
    expect(chip(summary('failed')).text).toBe('Failed');
  });
  it('says processing is off when work waits and nothing runs it, paused or not', () => {
    expect(chip(summary('queued', {worker_running: false}))).toEqual({text: 'Processing off', tone: 'off'});
    expect(chip(summary('paused', {worker_running: false})).text).toBe('Processing off');
    expect(chip(summary('paused'))).toEqual({text: 'Paused', tone: 'idle'});
  });
  it('counts a run over the whole text by its stage', () => {
    expect(chip(summary('running', {active: job({stage: 'translation', completed: 3, total: 10})}))).toEqual({
      text: 'Translating 3 / 10',
      tone: 'busy'
    });
    expect(chip(summary('running', {active: job({stage: 'ai_review', completed: 9, total: 10})})).text).toBe(
      'Reviewing 9 / 10'
    );
  });
  it('names other work by its kind and passage', () => {
    expect(chip(summary('running', {active: job({kind: 'review', segment: 7})})).text).toBe(
      'Reviewing passage 7'
    );
    // The one work still queued under the kind word linking had.
    expect(chip(summary('running', {active: job({kind: 'alignment'})})).text).toBe(
      'Accepting imported English'
    );
    expect(chip(summary('running', {active: job({kind: 'something_new'})})).text).toBe('Working');
  });
  it('counts what is waiting', () => {
    const counts = {running: 0, queued: 4, paused: 0, blocked: 0, failed: 0};
    expect(chip(summary('queued', {counts}))).toEqual({text: 'Waiting · 4', tone: 'busy'});
  });
});

describe('segmentationStatus', () => {
  it('says what dividing a source into passages is doing', () => {
    const source = (processing: ProcessingSummary | null, total: number | null = null) => ({
      total,
      processing
    });
    expect(segmentationStatus(source(null, 0))).toBe('No passages.');
    expect(segmentationStatus(undefined)).toBe('Checking passage status…');
    expect(segmentationStatus(source(summary('running')))).toBe('Dividing into passages…');
    expect(segmentationStatus(source(summary('queued')))).toBe('Waiting to divide into passages.');
    expect(segmentationStatus(source(summary('queued', {worker_running: false})))).toBe('Processing is off.');
    expect(segmentationStatus(source(summary('paused')))).toBe('Dividing into passages · paused.');
    expect(
      segmentationStatus(source(summary('blocked', {active: job({error: error('RATE_LIMITED')})})))
    ).toBe('Dividing into passages · blocked · rate limited.');
    expect(segmentationStatus(source(summary('idle')))).toBe('Waiting to divide into passages.');
  });
});
