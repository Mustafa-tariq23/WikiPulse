import { describe, expect, it } from 'vitest'

import { parseServerMessage } from '../types/events'
import {
  formatLengthDelta,
  formatMinuteLabel,
  formatSignalLabel,
  formatTimestamp,
  getSafeUrl,
} from '../utils/format'

describe('parseServerMessage', () => {
  it('parses valid snapshot, edit, stats, and status messages', () => {
    const snap = parseServerMessage(
      JSON.stringify({
        type: 'snapshot',
        data: {
          stats: {
            edits_per_minute: 12,
            edits_last_5m: 50,
            epm_history: [],
            top_pages: [],
            active_wikis: ['enwiki'],
            wiki_filter: null,
            as_of: 1794996000,
            epm_window_seconds: 60,
            top_pages_window_seconds: 300,
          },
          recent_edits: [],
          active_wikis: ['enwiki'],
          stream_source: 'replay',
          stream_state: 'replaying',
        },
      }),
    )
    expect(snap?.type).toBe('snapshot')

    const edit = parseServerMessage(
      JSON.stringify({
        type: 'edit',
        data: {
          event_id: 'e1',
          type: 'edit',
          wiki: 'enwiki',
          title: 'Mars',
          title_url: null,
          user: 'U1',
          comment: '',
          namespace: 0,
          timestamp: 1794996000,
          timestamp_source: 'event_timestamp',
          bot: false,
          minor: false,
          length_old: null,
          length_new: null,
          length_delta: null,
          revision_old: null,
          revision_new: null,
          log_type: null,
          log_action: null,
        },
      }),
    )
    expect(edit?.type).toBe('edit')

    const status = parseServerMessage(
      JSON.stringify({
        type: 'status',
        data: { stream_source: 'live', stream_state: 'connected' },
      }),
    )
    expect(status?.type).toBe('status')
  })

  it('parses valid summary, vandalism_update, and snapshot with AI payloads', () => {
    const summaryMsg = parseServerMessage(
      JSON.stringify({
        type: 'summary',
        data: {
          text: 'English Wikipedia leads recent activity.',
          generated_at: 1794996050,
          status: 'ready',
          scope: 'global',
          window_minutes: 5,
          edits_per_minute: 22,
          edits_last_5m: 98,
          error: null,
        },
      }),
    )
    expect(summaryMsg?.type).toBe('summary')

    const assessment = {
      event_id: 'ev-99',
      wiki: 'enwiki',
      classification: 'likely_suspicious',
      confidence: 0.84,
      reason: 'Large content deletion without summary; diff unavailable.',
      signals: ['page_blanking_or_near_blanking'],
      metadata_limitation: 'Metadata only; no article diff.',
      assessed_at: 1794996055,
      source: 'ai',
    }
    const vandalismMsg = parseServerMessage(
      JSON.stringify({ type: 'vandalism_update', data: assessment }),
    )
    expect(vandalismMsg?.type).toBe('vandalism_update')

    const snapWithAi = parseServerMessage(
      JSON.stringify({
        type: 'snapshot',
        data: {
          stats: {
            edits_per_minute: 12,
            edits_last_5m: 50,
            epm_history: [],
            top_pages: [],
            active_wikis: ['enwiki'],
            wiki_filter: null,
            as_of: 1794996000,
            epm_window_seconds: 60,
            top_pages_window_seconds: 300,
          },
          recent_edits: [],
          active_wikis: ['enwiki'],
          stream_source: 'replay',
          stream_state: 'replaying',
          summary: {
            text: 'Active editing observed.',
            generated_at: 1794996050,
            status: 'ready',
            scope: 'global',
            window_minutes: 5,
            edits_per_minute: 12,
            edits_last_5m: 50,
            error: null,
          },
          vandalism_assessments: {
            'ev-99': assessment,
          },
        },
      }),
    )
    expect(snapWithAi?.type).toBe('snapshot')
    if (snapWithAi?.type === 'snapshot') {
      expect(snapWithAi.data.summary?.status).toBe('ready')
      expect(snapWithAi.data.vandalism_assessments?.['ev-99']?.classification).toBe(
        'likely_suspicious',
      )
    }
  })

  it('safely returns null on invalid JSON or malformed message envelopes', () => {
    expect(parseServerMessage('{broken json')).toBeNull()
    expect(parseServerMessage('[]')).toBeNull()
    expect(parseServerMessage(JSON.stringify({ type: 'unknown', data: {} }))).toBeNull()
    expect(parseServerMessage(JSON.stringify({ type: 'edit', data: { bad: true } }))).toBeNull()
    expect(parseServerMessage(JSON.stringify({ type: 'stats', data: null }))).toBeNull()

    // Invalid summary status or mistyped fields
    expect(
      parseServerMessage(
        JSON.stringify({
          type: 'summary',
          data: {
            text: 'hi',
            generated_at: 1794996000,
            status: 'bogus_status',
            scope: 'global',
            window_minutes: 5,
            edits_per_minute: 1,
            edits_last_5m: 1,
          },
        }),
      ),
    ).toBeNull()
    expect(
      parseServerMessage(
        JSON.stringify({
          type: 'summary',
          data: {
            text: 123,
            generated_at: 1794996000,
            status: 'ready',
            scope: 'global',
            window_minutes: 5,
            edits_per_minute: 1,
            edits_last_5m: 1,
          },
        }),
      ),
    ).toBeNull()

    // Invalid vandalism classification, confidence out of range, or non-string signals
    const validBase = {
      event_id: 'e1',
      wiki: 'enwiki',
      classification: 'needs_review',
      confidence: 0.6,
      reason: 'short reason',
      signals: ['large_content_deletion'],
      metadata_limitation: 'metadata only',
      assessed_at: 1794996000,
      source: 'ai',
    }
    expect(
      parseServerMessage(
        JSON.stringify({
          type: 'vandalism_update',
          data: { ...validBase, classification: 'confirmed_vandalism' },
        }),
      ),
    ).toBeNull()
    expect(
      parseServerMessage(
        JSON.stringify({
          type: 'vandalism_update',
          data: { ...validBase, confidence: 1.5 },
        }),
      ),
    ).toBeNull()
    expect(
      parseServerMessage(
        JSON.stringify({
          type: 'vandalism_update',
          data: { ...validBase, signals: [123] },
        }),
      ),
    ).toBeNull()
    expect(
      parseServerMessage(
        JSON.stringify({
          type: 'vandalism_update',
          data: { ...validBase, event_id: '' },
        }),
      ),
    ).toBeNull()
  })
})

describe('format helpers and URL sanitization', () => {
  it('blocks non-http/https URLs and preserves valid links', () => {
    expect(getSafeUrl('https://en.wikipedia.org/wiki/Mars')).toBe(
      'https://en.wikipedia.org/wiki/Mars',
    )
    expect(getSafeUrl('http://example.org/page')).toBe('http://example.org/page')
    expect(getSafeUrl('javascript:alert(1)')).toBeNull()
    expect(getSafeUrl('data:text/html,<script>alert(1)</script>')).toBeNull()
    expect(getSafeUrl('not a url')).toBeNull()
    expect(getSafeUrl(null)).toBeNull()
  })

  it('formats timestamps, minute labels, and byte deltas', () => {
    expect(formatTimestamp(1794996000)).toBe('10:00:00 UTC')
    expect(formatTimestamp(0)).toBe('--:--:--')
    expect(formatMinuteLabel('2026-11-18T10:05:00Z')).toBe('10:05')
    expect(formatLengthDelta(42)).toBe('+42')
    expect(formatLengthDelta(-15)).toBe('-15')
    expect(formatLengthDelta(0)).toBe('0')
    expect(formatLengthDelta(null)).toBeNull()
  })

  it('maps backend signal identifiers to readable labels with a safe fallback', () => {
    expect(formatSignalLabel('page_blanking_or_near_blanking')).toBe(
      'Page blanking or near-blanking',
    )
    expect(formatSignalLabel('large_content_deletion')).toBe('Large content deletion')
    expect(formatSignalLabel('very_large_negative_delta')).toBe('Very large negative edit')
    expect(formatSignalLabel('unusual_repeated_editing')).toBe('Unusual repeated editing')
    expect(formatSignalLabel('custom_future-signal')).toBe('Custom future signal')
    expect(formatSignalLabel('   ')).toBe('Observed signal')
  })
})
