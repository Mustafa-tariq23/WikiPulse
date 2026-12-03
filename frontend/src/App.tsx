import { Header } from './components/Header'
import { LiveFeed } from './components/LiveFeed'
import { MetricsPanel } from './components/MetricsPanel'
import { PulseSummaryCard } from './components/PulseSummaryCard'
import { TopPagesCard } from './components/TopPagesCard'
import { useWikiPulse } from './hooks/useWikiPulse'

const MAX_FEED_ITEMS = 200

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
