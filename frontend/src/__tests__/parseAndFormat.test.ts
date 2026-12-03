import { describe, expect, it } from 'vitest'

import { parseServerMessage } from '../types/events'
import { formatLengthDelta, formatMinuteLabel, formatTimestamp, getSafeUrl } from '../utils/format'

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

  it('safely returns null on invalid JSON or malformed message envelopes', () => {
    expect(parseServerMessage('{broken json')).toBeNull()
    expect(parseServerMessage('[]')).toBeNull()
    expect(parseServerMessage(JSON.stringify({ type: 'unknown', data: {} }))).toBeNull()
    expect(parseServerMessage(JSON.stringify({ type: 'edit', data: { bad: true } }))).toBeNull()
    expect(parseServerMessage(JSON.stringify({ type: 'stats', data: null }))).toBeNull()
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
})
