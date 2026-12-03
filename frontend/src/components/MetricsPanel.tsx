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
  const scopeLabel = selectedWiki ?? 'All wikis'

  return (
    <section className="metrics-section" aria-label="Rolling metrics">
      <div className="kpi-grid">
        <article className="panel kpi-card">
          <div className="kpi-header">
            <span className="kpi-label">Edits / min</span>
            <span className="scope-chip">{scopeLabel}</span>
          </div>
          <div className="kpi-value tabular-nums" data-testid="metric-epm">
            {formatCount(epm)}
          </div>
          <p className="kpi-meta">Rolling 60s window</p>
        </article>

        <article className="panel kpi-card">
          <div className="kpi-header">
            <span className="kpi-label">Edits (5m)</span>
            <span className="scope-chip">{scopeLabel}</span>
          </div>
          <div className="kpi-value tabular-nums" data-testid="metric-5m">
            {formatCount(edits5m)}
          </div>
          <p className="kpi-meta">Rolling 300s window</p>
        </article>

        <article className="panel kpi-card">
          <div className="kpi-header">
            <span className="kpi-label">Active Wikis</span>
            <span className="scope-chip">Global 5m</span>
          </div>
          <div className="kpi-value tabular-nums" data-testid="metric-wikis">
            {formatCount(activeWikisCount)}
          </div>
          <p className="kpi-meta">
            {stats && stats.as_of > 0 ? `As of ${formatTimestamp(stats.as_of)}` : 'Waiting for events'}
          </p>
        </article>
      </div>

      <article className="panel history-card">
        <div className="panel-header">
          <div>
            <h2>EPM History (Last 10 Minutes)</h2>
            <p className="panel-subtitle">
              Per-minute edit volume ({scopeLabel})
            </p>
          </div>
          {history.length > 0 && (
            <span className="history-peak tabular-nums">Peak {formatCount(maxHistoryCount)}/min</span>
          )}
        </div>

        {history.length === 0 ? (
          <div className="empty-state compact">No minute buckets recorded yet.</div>
        ) : (
          <div className="history-chart-wrap">
            <svg
              className="history-chart"
              viewBox="0 0 400 84"
              role="img"
              aria-label="Edits per minute over the last 10 minutes"
            >
              <line x1="0" y1="68" x2="400" y2="68" className="chart-baseline" />
              {history.map((point, index) => {
                const slotWidth = 400 / history.length
                const barWidth = Math.max(12, slotWidth - 8)
                const x = index * slotWidth + (slotWidth - barWidth) / 2
                const ratio = maxHistoryCount > 0 ? point.count / maxHistoryCount : 0
                const barHeight = point.count > 0 ? Math.max(4, Math.round(ratio * 58)) : 2
                const y = 68 - barHeight
                const isLatest = index === history.length - 1
                return (
                  <g key={point.minute}>
                    <rect
                      x={x}
                      y={y}
                      width={barWidth}
                      height={barHeight}
                      rx={3}
                      className={isLatest ? 'chart-bar chart-bar-latest' : 'chart-bar'}
                    >
                      <title>{`${formatMinuteLabel(point.minute)} UTC: ${point.count} edits`}</title>
                    </rect>
                    {(index === 0 || index === history.length - 1 || index === Math.floor(history.length / 2)) && (
                      <text
                        x={x + barWidth / 2}
                        y={81}
                        textAnchor="middle"
                        className="chart-label"
                      >
                        {formatMinuteLabel(point.minute)}
                      </text>
                    )}
                  </g>
                )
              })}
            </svg>
          </div>
        )}
      </article>
    </section>
  )
}
