import { act, renderHook } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

import { useWikiPulse } from '../hooks/useWikiPulse'
import type {
  NormalizedEdit,
  PulseSummary,
  SnapshotPayload,
  StatsSnapshot,
  VandalismAssessment,
} from '../types/events'

class MockWebSocket {
  static OPEN = 1
  static CLOSED = 3
  static instances: MockWebSocket[] = []

  readonly url: string
  readyState = MockWebSocket.OPEN
  sentMessages: string[] = []
  closed = false

  onopen: ((ev: Event) => void) | null = null
  onmessage: ((ev: MessageEvent) => void) | null = null
  onerror: ((ev: Event) => void) | null = null
  onclose: ((ev: CloseEvent) => void) | null = null

  constructor(url: string) {
    this.url = url
    MockWebSocket.instances.push(this)
  }

  send(data: string) {
    this.sentMessages.push(data)
  }

  close() {
    this.closed = true
    this.readyState = MockWebSocket.CLOSED
  }

  emitOpen() {
    this.readyState = MockWebSocket.OPEN
    this.onopen?.(new Event('open'))
  }

  emitMessage(payload: unknown) {
    const raw = typeof payload === 'string' ? payload : JSON.stringify(payload)
    this.onmessage?.(new MessageEvent('message', { data: raw }))
  }

  emitClose() {
    this.readyState = MockWebSocket.CLOSED
    this.onclose?.(new CloseEvent('close'))
  }
}

function makeEdit(id: string, wiki = 'enwiki', title = `Page ${id}`): NormalizedEdit {
  return {
    event_id: id,
    type: 'edit',
    wiki,
    title,
    title_url: `https://en.wikipedia.org/wiki/${encodeURIComponent(title)}`,
    user: 'Editor1',
    comment: 'copyedit',
    namespace: 0,
    timestamp: 1794996000,
    timestamp_source: 'event_timestamp',
    bot: false,
    minor: false,
    length_old: 100,
    length_new: 120,
    length_delta: 20,
    revision_old: 1,
    revision_new: 2,
    log_type: null,
    log_action: null,
  }
}

function makeStats(epm: number, wikiFilter: string | null = null): StatsSnapshot {
  return {
    edits_per_minute: epm,
    edits_last_5m: epm * 2,
    epm_history: [{ minute: '2026-11-18T10:00:00Z', count: epm }],
    top_pages: [
      {
        wiki: wikiFilter ?? 'enwiki',
        title: 'Artificial intelligence',
        title_url: 'https://en.wikipedia.org/wiki/Artificial_intelligence',
        count: epm,
        last_edited: 1794996000,
      },
    ],
    active_wikis: ['enwiki', 'frwiki'],
    wiki_filter: wikiFilter,
    as_of: 1794996000,
    epm_window_seconds: 60,
    top_pages_window_seconds: 300,
  }
}

function makeSnapshot(
  edits: NormalizedEdit[],
  epm: number,
  wikiFilter: string | null = null,
  extras: Partial<Pick<SnapshotPayload, 'summary' | 'vandalism_assessments'>> = {},
): SnapshotPayload {
  return {
    stats: makeStats(epm, wikiFilter),
    recent_edits: edits,
    active_wikis: ['enwiki', 'frwiki'],
    stream_source: 'replay',
    stream_state: 'replaying',
    ...extras,
  }
}

function makeSummary(text: string, status: PulseSummary['status'] = 'ready'): PulseSummary {
  return {
    text,
    generated_at: 1794996050,
    status,
    scope: 'global',
    window_minutes: 5,
    edits_per_minute: 12,
    edits_last_5m: 44,
    error: null,
  }
}

function makeAssessment(
  eventId: string,
  wiki = 'enwiki',
  classification: VandalismAssessment['classification'] = 'needs_review',
): VandalismAssessment {
  return {
    event_id: eventId,
    wiki,
    classification,
    confidence: 0.72,
    reason: 'Large deletion observed in metadata.',
    signals: ['large_content_deletion'],
    metadata_limitation: 'Metadata only; article diff unavailable.',
    assessed_at: 1794996055,
    source: 'ai',
  }
}

describe('useWikiPulse', () => {
  beforeEach(() => {
    MockWebSocket.instances = []
    vi.useFakeTimers()
    vi.stubGlobal('WebSocket', MockWebSocket)
  })

  afterEach(() => {
    vi.useRealTimers()
    vi.unstubAllGlobals()
  })

  it('connects once, populates snapshot, prevents duplicate edits, caps buffer, and updates stats', () => {
    const { result } = renderHook(() => useWikiPulse({ wsUrl: 'ws://localhost:8000/ws', maxEdits: 3 }))
    expect(MockWebSocket.instances).toHaveLength(1)

    const ws = MockWebSocket.instances[0]
    act(() => {
      ws.emitOpen()
      ws.emitMessage({ type: 'snapshot', data: makeSnapshot([makeEdit('1'), makeEdit('2')], 10) })
    })

    expect(result.current.connectionState).toBe('connected')
    expect(result.current.streamSource).toBe('replay')
    expect(result.current.streamState).toBe('replaying')
    expect(result.current.stats?.edits_per_minute).toBe(10)
    expect(result.current.edits.map((e) => e.event_id)).toEqual(['1', '2'])

    // Malformed message is ignored safely; duplicate event_id is ignored; new edit prepends & caps at 3
    act(() => {
      ws.emitMessage('{not valid json')
      ws.emitMessage({ type: 'edit', data: makeEdit('1') })
      ws.emitMessage({ type: 'edit', data: makeEdit('3') })
      ws.emitMessage({ type: 'edit', data: makeEdit('4') })
      ws.emitMessage({ type: 'stats', data: makeStats(25) })
    })

    expect(result.current.edits.map((e) => e.event_id)).toEqual(['4', '3', '1'])
    expect(result.current.stats?.edits_per_minute).toBe(25)
  })

  it('sends set_filter over existing socket and replaces stale state on snapshot and reconnect', () => {
    const { result } = renderHook(() => useWikiPulse({ wsUrl: 'ws://localhost:8000/ws' }))
    const ws1 = MockWebSocket.instances[0]

    act(() => {
      ws1.emitOpen()
      ws1.emitMessage({ type: 'snapshot', data: makeSnapshot([makeEdit('old-1', 'enwiki')], 15) })
    })

    act(() => {
      result.current.setWikiFilter('frwiki')
    })

    expect(MockWebSocket.instances).toHaveLength(1)
    expect(ws1.sentMessages).toEqual([JSON.stringify({ type: 'set_filter', wiki: 'frwiki' })])

    // Snapshot after filter change replaces old edits instead of appending
    act(() => {
      ws1.emitMessage({
        type: 'snapshot',
        data: makeSnapshot([makeEdit('fr-1', 'frwiki')], 4, 'frwiki'),
      })
    })
    expect(result.current.edits.map((e) => e.event_id)).toEqual(['fr-1'])
    expect(result.current.stats?.wiki_filter).toBe('frwiki')

    // Simulate backend disconnect -> exponential backoff reconnect -> re-syncs filter & replaces stale state
    act(() => {
      ws1.emitClose()
    })
    expect(result.current.connectionState).toBe('reconnecting')
    expect(result.current.reconnectCount).toBe(1)

    act(() => {
      vi.advanceTimersByTime(1000)
    })
    expect(MockWebSocket.instances).toHaveLength(2)

    const ws2 = MockWebSocket.instances[1]
    act(() => {
      ws2.emitOpen()
    })
    expect(ws2.sentMessages).toEqual([JSON.stringify({ type: 'set_filter', wiki: 'frwiki' })])

    act(() => {
      ws2.emitMessage({
        type: 'snapshot',
        data: makeSnapshot([makeEdit('fr-fresh', 'frwiki')], 9, 'frwiki'),
      })
    })
    expect(result.current.connectionState).toBe('connected')
    expect(result.current.edits.map((e) => e.event_id)).toEqual(['fr-fresh'])
    expect(result.current.stats?.edits_per_minute).toBe(9)
  })

  it('cleans up open WebSocket and pending reconnect timers on unmount', () => {
    // 1. Open socket is closed on unmount
    const firstRender = renderHook(() => useWikiPulse({ wsUrl: 'ws://localhost:8000/ws' }))
    const openWs = MockWebSocket.instances[0]
    act(() => {
      openWs.emitOpen()
    })
    firstRender.unmount()
    expect(openWs.closed).toBe(true)

    // 2. Pending reconnect timer is cancelled on unmount after disconnect
    const secondRender = renderHook(() => useWikiPulse({ wsUrl: 'ws://localhost:8000/ws' }))
    const closedWs = MockWebSocket.instances[1]
    act(() => {
      closedWs.emitClose()
    })
    secondRender.unmount()

    act(() => {
      vi.advanceTimersByTime(30000)
    })
    // No new WebSocket opened after unmount
    expect(MockWebSocket.instances).toHaveLength(2)
  })

  it('escalates exponential backoff when connections open and immediately close', () => {
    renderHook(() => useWikiPulse({ wsUrl: 'ws://localhost:8000/ws' }))

    const expectedDelays = [1000, 2000, 4000, 8000, 15000, 15000]
    for (let i = 0; i < expectedDelays.length; i += 1) {
      const currentWs = MockWebSocket.instances[i]
      act(() => {
        currentWs.emitOpen()
        currentWs.emitClose()
      })

      const delay = expectedDelays[i]
      act(() => {
        vi.advanceTimersByTime(delay - 1)
      })
      expect(MockWebSocket.instances).toHaveLength(i + 1)

      act(() => {
        vi.advanceTimersByTime(1)
      })
      expect(MockWebSocket.instances).toHaveLength(i + 2)
    }
  })

  it('resets backoff only after remaining stably connected for 30 seconds and clears stability timer on unmount', () => {
    const { result, unmount } = renderHook(() => useWikiPulse({ wsUrl: 'ws://localhost:8000/ws' }))

    // Two short-lived open -> close cycles escalate backoff (1000ms, then 2000ms)
    act(() => {
      MockWebSocket.instances[0].emitOpen()
      MockWebSocket.instances[0].emitClose()
    })
    act(() => {
      vi.advanceTimersByTime(1000)
    })
    act(() => {
      MockWebSocket.instances[1].emitOpen()
      MockWebSocket.instances[1].emitClose()
    })
    act(() => {
      vi.advanceTimersByTime(2000)
    })
    expect(MockWebSocket.instances).toHaveLength(3)

    // Third connection stays open for 30s -> resets backoff back to 1000ms
    const stableWs = MockWebSocket.instances[2]
    act(() => {
      stableWs.emitOpen()
    })
    expect(result.current.connectionState).toBe('connected')

    act(() => {
      vi.advanceTimersByTime(30000)
    })

    act(() => {
      stableWs.emitClose()
    })
    act(() => {
      vi.advanceTimersByTime(999)
    })
    expect(MockWebSocket.instances).toHaveLength(3)
    act(() => {
      vi.advanceTimersByTime(1)
    })
    expect(MockWebSocket.instances).toHaveLength(4)

    // Unmount while stability timer is active clears all timers without leaking reconnects
    act(() => {
      MockWebSocket.instances[3].emitOpen()
    })
    unmount()
    act(() => {
      vi.advanceTimersByTime(60000)
    })
    expect(MockWebSocket.instances).toHaveLength(4)
  })

  it('handles global summary, pre-arrival vandalism updates, snapshot restoration, and bounded assessments', () => {
    const { result } = renderHook(() =>
      useWikiPulse({ wsUrl: 'ws://localhost:8000/ws', maxEdits: 2 }),
    )
    const ws = MockWebSocket.instances[0]

    // Snapshot restores summary and vandalism assessments
    const snapSummary = makeSummary('Initial global summary.')
    const snapAssessment = makeAssessment('ev-snap', 'enwiki', 'likely_suspicious')
    act(() => {
      ws.emitOpen()
      ws.emitMessage({
        type: 'snapshot',
        data: makeSnapshot([makeEdit('ev-snap')], 12, null, {
          summary: snapSummary,
          vandalism_assessments: { 'ev-snap': snapAssessment },
        }),
      })
    })
    expect(result.current.summary?.text).toBe('Initial global summary.')
    expect(result.current.vandalismAssessments['ev-snap']?.classification).toBe('likely_suspicious')

    // Assessment arriving BEFORE its corresponding edit is stored by event_id and preserved when edit arrives
    act(() => {
      ws.emitMessage({
        type: 'vandalism_update',
        data: makeAssessment('ev-early', 'enwiki', 'insufficient_evidence'),
      })
    })
    expect(result.current.vandalismAssessments['ev-early']?.classification).toBe(
      'insufficient_evidence',
    )

    act(() => {
      ws.emitMessage({ type: 'edit', data: makeEdit('ev-early', 'enwiki', 'Solar energy') })
      ws.emitMessage({ type: 'stats', data: makeStats(20) })
    })
    expect(result.current.vandalismAssessments['ev-early']?.classification).toBe(
      'insufficient_evidence',
    )

    // Assessment map stays bounded to maxEdits (2): adding a 3rd evicts oldest ('ev-snap')
    act(() => {
      ws.emitMessage({
        type: 'vandalism_update',
        data: makeAssessment('ev-third', 'enwiki', 'needs_review'),
      })
    })
    expect(Object.keys(result.current.vandalismAssessments)).toEqual(['ev-early', 'ev-third'])

    // Global summary updates and is NOT removed when filtering by wiki
    act(() => {
      result.current.setWikiFilter('frwiki')
      ws.emitMessage({
        type: 'summary',
        data: makeSummary('Global summary persists during frwiki filter.'),
      })
      ws.emitMessage({
        type: 'snapshot',
        data: makeSnapshot([makeEdit('fr-1', 'frwiki')], 5, 'frwiki', {
          summary: null,
          vandalism_assessments: {},
        }),
      })
      ws.emitMessage({
        type: 'summary',
        data: makeSummary('Global summary while filtered.'),
      })
    })
    expect(result.current.selectedWiki).toBe('frwiki')
    expect(result.current.summary?.text).toBe('Global summary while filtered.')
    expect(result.current.vandalismAssessments).toEqual({})
  })
})
