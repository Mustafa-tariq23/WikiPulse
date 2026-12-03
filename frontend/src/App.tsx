import { Header } from './components/Header'
import { LiveFeed } from './components/LiveFeed'
import { MetricsPanel } from './components/MetricsPanel'
import { PulseSummaryCard } from './components/PulseSummaryCard'
import { TopPagesCard } from './components/TopPagesCard'
import { useWikiPulse } from './hooks/useWikiPulse'
import type { ConnectionState, StreamSource, StreamState } from './types/events'

const MAX_FEED_ITEMS = 200

interface StatusBannerInfo {
  tone: 'danger' | 'warning' | 'replay' | 'info'
  text: string
}

function getStatusBanner(
  connectionState: ConnectionState,
  streamSource: StreamSource,
  streamState: StreamState,
  reconnectCount: number,
): StatusBannerInfo | null {
  if (connectionState === 'disconnected') {
    return {
      tone: 'danger',
      text: 'WebSocket disconnected — live updates are paused and displayed metrics may be stale.',
    }
  }
  if (connectionState === 'reconnecting') {
    const attemptSuffix = reconnectCount > 0 ? ` (attempt #${reconnectCount})` : ''
    return {
      tone: 'warning',
      text: `WebSocket reconnecting${attemptSuffix} — displayed metrics may be stale until resync completes.`,
    }
  }
  if (streamState === 'disconnected') {
    return {
      tone: 'danger',
      text: 'Upstream Wikimedia stream disconnected — metrics may be stale.',
    }
  }
  if (streamState === 'reconnecting') {
    return {
      tone: 'warning',
      text: 'Reconnecting to upstream Wikimedia stream — displayed telemetry may lag.',
    }
  }
  if (streamSource === 'replay') {
    if (streamState === 'completed') {
      return {
        tone: 'info',
        text: 'Offline replay complete — displaying final window from sample_events.jsonl.',
      }
    }
    return {
      tone: 'replay',
      text: 'Replay mode active — streaming recorded events from sample_events.jsonl (not live Wikimedia traffic).',
    }
  }
  return null
}

export default function App() {
  const {
    connectionState,
    streamSource,
    streamState,
    stats,
    edits,
    activeWikis,
    selectedWiki,
    setWikiFilter,
    reconnectCount,
    summary,
    vandalismAssessments,
  } = useWikiPulse({ maxEdits: MAX_FEED_ITEMS })

  const banner = getStatusBanner(connectionState, streamSource, streamState, reconnectCount)

  return (
    <div className="dashboard-shell">
      <Header
        connectionState={connectionState}
        streamSource={streamSource}
        streamState={streamState}
        activeWikis={activeWikis}
        selectedWiki={selectedWiki}
        onSelectWiki={setWikiFilter}
        reconnectCount={reconnectCount}
      />

      {banner && (
        <div
          className={`status-banner status-banner-${banner.tone}`}
          role="status"
          aria-live="polite"
          data-testid="status-banner"
        >
          {banner.text}
        </div>
      )}

      <main className="dashboard-main">
        <MetricsPanel
          stats={stats}
          selectedWiki={selectedWiki}
          activeWikisCount={activeWikis.length}
        />

        <PulseSummaryCard summary={summary} />

        <div className="content-grid">
          <TopPagesCard
            topPages={stats?.top_pages ?? []}
            selectedWiki={selectedWiki}
          />
          <LiveFeed
            edits={edits}
            selectedWiki={selectedWiki}
            maxEdits={MAX_FEED_ITEMS}
            vandalismAssessments={vandalismAssessments}
          />
        </div>
      </main>
    </div>
  )
}
