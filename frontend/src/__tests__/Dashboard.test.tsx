import { fireEvent, render, screen } from '@testing-library/react'
import { describe, expect, it, vi } from 'vitest'

import { Header } from '../components/Header'
import { LiveFeed } from '../components/LiveFeed'
import { MetricsPanel } from '../components/MetricsPanel'
import { PulseSummaryCard } from '../components/PulseSummaryCard'
import { TopPagesCard } from '../components/TopPagesCard'
import type {
  NormalizedEdit,
  PulseSummary,
  StatsSnapshot,
  VandalismAssessment,
} from '../types/events'

function makeEdit(overrides: Partial<NormalizedEdit> = {}): NormalizedEdit {
  return {
    event_id: 'ev-1',
    type: 'edit',
    wiki: 'enwiki',
    title: 'Artificial intelligence',
    title_url: 'https://en.wikipedia.org/wiki/Artificial_intelligence',
    user: 'ExampleEditor',
    comment: 'Updated citations',
    namespace: 0,
    timestamp: 1794996000,
    timestamp_source: 'event_timestamp',
    bot: false,
    minor: false,
    length_old: 1000,
    length_new: 1120,
    length_delta: 120,
    revision_old: 10,
    revision_new: 11,
    log_type: null,
    log_action: null,
    ...overrides,
  }
}

describe('Dashboard components', () => {
  it('renders empty states cleanly without crashing', () => {
    const onSelectWiki = vi.fn()
    render(
      <>
        <Header
          connectionState="connecting"
          streamSource="replay"
          streamState="idle"
          activeWikis={[]}
          selectedWiki={null}
          onSelectWiki={onSelectWiki}
          reconnectCount={0}
        />
        <MetricsPanel stats={null} selectedWiki={null} activeWikisCount={0} />
        <TopPagesCard topPages={[]} selectedWiki={null} />
        <LiveFeed edits={[]} selectedWiki={null} maxEdits={200} />
      </>,
    )

    expect(screen.getByTestId('mode-badge')).toHaveTextContent('REPLAY MODE')
    expect(screen.getByTestId('metric-epm')).toHaveTextContent('0')
    expect(screen.getByText('No minute buckets recorded yet.')).toBeInTheDocument()
    expect(screen.getByText('No edits recorded in the last 5 minutes.')).toBeInTheDocument()
    expect(screen.getByText('Waiting for incoming Wikimedia events...')).toBeInTheDocument()
  })

  it('renders metrics, top 10 pages, badges, and triggers wiki filter selection', () => {
    const onSelectWiki = vi.fn()
    const stats: StatsSnapshot = {
      edits_per_minute: 42,
      edits_last_5m: 198,
      epm_history: [
        { minute: '2026-11-18T10:09:00Z', count: 30 },
        { minute: '2026-11-18T10:10:00Z', count: 42 },
      ],
      top_pages: [
        {
          wiki: 'enwiki',
          title: 'Mars',
          title_url: 'https://en.wikipedia.org/wiki/Mars',
          count: 18,
          last_edited: 1794996600,
        },
      ],
      active_wikis: ['enwiki', 'frwiki'],
      wiki_filter: null,
      as_of: 1794996600,
      epm_window_seconds: 60,
      top_pages_window_seconds: 300,
    }

    const edits: NormalizedEdit[] = [
      makeEdit({ event_id: 'e-new', type: 'new', title: 'Quantum computing', bot: true, minor: true }),
      makeEdit({ event_id: 'e-edit', type: 'edit', wiki: 'frwiki', title: 'Paris' }),
    ]

    render(
      <>
        <Header
          connectionState="connected"
          streamSource="live"
          streamState="connected"
          activeWikis={['enwiki', 'frwiki']}
          selectedWiki={null}
          onSelectWiki={onSelectWiki}
          reconnectCount={0}
        />
        <MetricsPanel stats={stats} selectedWiki={null} activeWikisCount={2} />
        <TopPagesCard topPages={stats.top_pages} selectedWiki={null} />
        <LiveFeed edits={edits} selectedWiki={null} maxEdits={200} />
      </>,
    )

    expect(screen.getByTestId('mode-badge')).toHaveTextContent('LIVE STREAM')
    expect(screen.getByTestId('metric-epm')).toHaveTextContent('42')
    expect(screen.getByTestId('metric-5m')).toHaveTextContent('198')
    expect(screen.getByText('NEW PAGE')).toBeInTheDocument()
    expect(screen.getByText('BOT')).toBeInTheDocument()
    expect(screen.getByText('MINOR')).toBeInTheDocument()
    expect(screen.getByRole('link', { name: 'Mars' })).toHaveAttribute(
      'href',
      'https://en.wikipedia.org/wiki/Mars',
    )

    fireEvent.change(screen.getByLabelText('Wiki'), { target: { value: 'frwiki' } })
    expect(onSelectWiki).toHaveBeenCalledWith('frwiki')
  })

  it('safely renders XSS payloads as literal text and blocks javascript: URLs', () => {
    const xssEdits: NormalizedEdit[] = [
      makeEdit({
        event_id: 'xss-1',
        title: 'Changement climatique',
        title_url: 'javascript:alert("xss")',
        comment: '<script>alert("xss")</script> Updated description of the article.',
      }),
      makeEdit({
        event_id: 'xss-2',
        title: 'Climate change',
        comment: '<img src=x onerror=alert("xss")> Minor formatting changes.',
      }),
    ]

    const { container } = render(<LiveFeed edits={xssEdits} selectedWiki={null} maxEdits={200} />)

    expect(container.querySelector('script')).toBeNull()
    expect(container.querySelector('img')).toBeNull()
    expect(screen.queryByRole('link', { name: 'Changement climatique' })).toBeNull()
    expect(
      screen.getByText('<script>alert("xss")</script> Updated description of the article.'),
    ).toBeInTheDocument()
    expect(
      screen.getByText('<img src=x onerror=alert("xss")> Minor formatting changes.'),
    ).toBeInTheDocument()
  })

  it('renders PulseSummaryCard initial state and all four backend statuses', () => {
    const baseSummary: PulseSummary = {
      text: 'Activity is concentrated on Artificial intelligence.',
      generated_at: 1794996050,
      status: 'ready',
      scope: 'global',
      window_minutes: 5,
      edits_per_minute: 34,
      edits_last_5m: 120,
      error: null,
    }

    const { rerender } = render(<PulseSummaryCard summary={null} />)
    expect(screen.getByTestId('pulse-summary-status')).toHaveTextContent('Pending')
    expect(screen.getByTestId('pulse-summary-text')).toHaveTextContent(
      'Waiting for the backend to publish an AI activity summary.',
    )

    rerender(<PulseSummaryCard summary={baseSummary} />)
    expect(screen.getByTestId('pulse-summary-status')).toHaveTextContent('AI Active')
    expect(screen.getByTestId('pulse-summary-text')).toHaveTextContent(
      'Activity is concentrated on Artificial intelligence.',
    )
    expect(screen.getByText('Global EPM: 34')).toBeInTheDocument()
    expect(screen.getByText('Global 5m edits: 120')).toBeInTheDocument()

    rerender(<PulseSummaryCard summary={{ ...baseSummary, status: 'unavailable' }} />)
    expect(screen.getByTestId('pulse-summary-status')).toHaveTextContent('AI Unavailable')
    expect(screen.getByTestId('pulse-summary-text')).toHaveTextContent('not configured')
    expect(screen.queryByText(/Global EPM:/)).toBeNull()
    expect(screen.queryByText(/Generated /)).toBeNull()

    rerender(<PulseSummaryCard summary={{ ...baseSummary, status: 'empty' }} />)
    expect(screen.getByTestId('pulse-summary-status')).toHaveTextContent('No Activity')
    expect(screen.getByTestId('pulse-summary-text')).toHaveTextContent('No recent Wikimedia')
    expect(screen.queryByText(/Global EPM:/)).toBeNull()

    rerender(<PulseSummaryCard summary={{ ...baseSummary, status: 'error', error: 'LLMTimeoutError' }} />)
    expect(screen.getByTestId('pulse-summary-status')).toHaveTextContent('Temporarily Unavailable')
    expect(screen.getByTestId('pulse-summary-text')).toHaveTextContent('temporarily unavailable')
    expect(screen.queryByText(/Global EPM:/)).toBeNull()
  })

  it('renders vandalism assessments with labels, confidence, reasons, and leaves ordinary edits unchanged', () => {
    const edits: NormalizedEdit[] = [
      makeEdit({ event_id: 'v-1', title: 'Solar energy' }),
      makeEdit({ event_id: 'v-2', title: 'Mars' }),
      makeEdit({ event_id: 'v-3', title: 'London' }),
      makeEdit({ event_id: 'ordinary-1', title: 'Quantum computing' }),
    ]
    const assessments: Record<string, VandalismAssessment> = {
      'v-1': {
        event_id: 'v-1',
        wiki: 'enwiki',
        classification: 'likely_suspicious',
        confidence: 0.86,
        reason: 'Near-total page blanking without summary.',
        signals: ['page_blanking_or_near_blanking'],
        metadata_limitation: 'Metadata only; diff is unavailable.',
        assessed_at: 1794996050,
        source: 'ai',
      },
      'v-2': {
        event_id: 'v-2',
        wiki: 'enwiki',
        classification: 'needs_review',
        confidence: 0.61,
        reason: 'Large negative byte delta observed.',
        signals: ['very_large_negative_delta'],
        metadata_limitation: 'Metadata only; diff is unavailable.',
        assessed_at: 1794996051,
        source: 'ai',
      },
      'v-3': {
        event_id: 'v-3',
        wiki: 'enwiki',
        classification: 'insufficient_evidence',
        confidence: 0.3,
        reason: 'Metadata alone cannot determine intent.',
        signals: ['unusual_repeated_editing'],
        metadata_limitation: 'Metadata only; diff is unavailable.',
        assessed_at: 1794996052,
        source: 'ai',
      },
    }

    render(
      <LiveFeed
        edits={edits}
        selectedWiki={null}
        maxEdits={200}
        vandalismAssessments={assessments}
      />,
    )

    expect(screen.getByTestId('assessment-badge-v-1')).toHaveTextContent('Likely suspicious · 86%')
    expect(screen.getByTestId('assessment-badge-v-2')).toHaveTextContent('Needs review · 61%')
    expect(screen.getByTestId('assessment-badge-v-3')).toHaveTextContent('Insufficient evidence · 30%')
    expect(screen.getByText('Near-total page blanking without summary.')).toBeInTheDocument()
    expect(screen.getByText('Large negative byte delta observed.')).toBeInTheDocument()
    expect(screen.getByText('Metadata alone cannot determine intent.')).toBeInTheDocument()
    expect(screen.getByText('Page blanking or near-blanking')).toBeInTheDocument()
    expect(screen.getByText('Very large negative edit')).toBeInTheDocument()
    expect(screen.getByText('Unusual repeated editing')).toBeInTheDocument()
    expect(screen.getAllByText('Metadata-only assessment note')).toHaveLength(3)

    // Ordinary unassessed edit has no assessment badge/box and is not labeled "safe"
    expect(screen.queryByTestId('assessment-badge-ordinary-1')).toBeNull()
    expect(screen.queryByTestId('assessment-box-ordinary-1')).toBeNull()
    expect(screen.getByText('Quantum computing')).toBeInTheDocument()
  })
})
