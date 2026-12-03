import { fireEvent, render, screen } from '@testing-library/react'
import { describe, expect, it, vi } from 'vitest'

import { Header } from '../components/Header'
import { LiveFeed } from '../components/LiveFeed'
import { MetricsPanel } from '../components/MetricsPanel'
import { TopPagesCard } from '../components/TopPagesCard'
import type { NormalizedEdit, StatsSnapshot } from '../types/events'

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
})
