import type { StatsSnapshot } from '../types/events'
import { formatCount, formatMinuteLabel, formatTimestamp } from '../utils/format'

export interface MetricsPanelProps {
  stats: StatsSnapshot | null
  selectedWiki: string | null
  activeWikisCount: number
}

export function MetricsPanel({ stats, selectedWiki, activeWikisCount }: MetricsPanelProps) {
  const epm = stats?.edits_per_minute ?? 0
  const edits5m = stats?.edits_last_5m ?? 0
  const history = stats?.epm_history ?? []
  const maxHistoryCount = history.reduce((max, pt) => Math.max(max, pt.count), 0)
  const latestCount = history.length > 0 ? history[history.length - 1].count : 0
  const midIndex = Math.floor(history.length / 2)

  return (
    <section className="metrics-strip" aria-label="Rolling metrics">
      <div className="kpi-cell">
        <div className="kpi-header">
          <span className="kpi-label">Edits / min</span>
          {selectedWiki && <span className="kpi-scope">{selectedWiki}</span>}
        </div>
        <div className="kpi-value tabular-nums" data-testid="metric-epm">
          {formatCount(epm)}
        </div>
        <p className="kpi-meta">Rolling 60s window</p>
      </div>

      <div className="kpi-cell">
        <div className="kpi-header">
          <span className="kpi-label">Edits (5m)</span>
          {selectedWiki && <span className="kpi-scope">{selectedWiki}</span>}
        </div>
        <div className="kpi-value tabular-nums" data-testid="metric-5m">
          {formatCount(edits5m)}
        </div>
        <p className="kpi-meta">Rolling 300s window</p>
      </div>

      <div className="kpi-cell">
        <div className="kpi-header">
          <span className="kpi-label">Active Wikis</span>
          <span className="kpi-scope">Global 5m</span>
        </div>
        <div className="kpi-value tabular-nums" data-testid="metric-wikis">
          {formatCount(activeWikisCount)}
        </div>
        <p className="kpi-meta">
          {stats && stats.as_of > 0 ? `As of ${formatTimestamp(stats.as_of)}` : 'Waiting for events'}
        </p>
      </div>

      <div className="history-cell">
        <div className="history-header">
          <div className="history-title-group">
            <h2>EPM History (Last 10 Minutes)</h2>
            {selectedWiki && <span className="history-subtitle">{selectedWiki}</span>}
          </div>
          {history.length > 0 && (
            <span className="history-peak tabular-nums">Peak {formatCount(maxHistoryCount)}/min</span>
          )}
        </div>

        {history.length === 0 ? (
          <div className="empty-state compact">No minute buckets recorded yet.</div>
        ) : (
          <div className="history-chart-wrap">
            <div
              className="history-bars"
              role="img"
              aria-label={`Edits per minute over the last ${history.length} minutes, peak ${formatCount(maxHistoryCount)} per minute, latest ${formatCount(latestCount)} per minute`}
            >
              {history.map((point, index) => {
                const ratio = maxHistoryCount > 0 ? point.count / maxHistoryCount : 0
                const heightPct = point.count > 0 ? Math.max(8, Math.round(ratio * 100)) : 4
                const isLatest = index === history.length - 1
                const label = `${formatMinuteLabel(point.minute)} UTC: ${formatCount(point.count)} edits`
                return (
                  <div key={point.minute} className="history-bar-slot" title={label}>
                    <div
                      className={isLatest ? 'history-bar history-bar-latest' : 'history-bar'}
                      style={{ height: `${heightPct}%` }}
                    />
                  </div>
                )
              })}
            </div>
            <div className="history-axis tabular-nums" aria-hidden="true">
              <span>{formatMinuteLabel(history[0].minute)}</span>
              {history.length >= 3 && <span>{formatMinuteLabel(history[midIndex].minute)}</span>}
              {history.length >= 2 && (
                <span>{formatMinuteLabel(history[history.length - 1].minute)}</span>
              )}
            </div>
          </div>
        )}
      </div>
    </section>
  )
}
