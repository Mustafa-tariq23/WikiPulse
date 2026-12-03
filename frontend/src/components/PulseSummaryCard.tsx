import type { PulseSummary, PulseSummaryStatus } from '../types/events'
import { formatCount, formatTimestamp } from '../utils/format'

export interface PulseSummaryCardProps {
  summary: PulseSummary | null
}

const STATUS_LABELS: Record<PulseSummaryStatus, string> = {
  ready: 'AI Active',
  unavailable: 'AI Unavailable',
  empty: 'No Activity',
  error: 'Temporarily Unavailable',
}

function getDisplayCopy(summary: PulseSummary | null): string {
  if (summary === null) {
    return 'Waiting for the backend to publish an AI activity summary.'
  }
  switch (summary.status) {
    case 'ready':
      return summary.text
    case 'unavailable':
      return 'AI pulse summary is unavailable because an AI provider key is not configured on the backend.'
    case 'empty':
      return 'No recent Wikimedia edit activity in the current window to summarize.'
    case 'error':
      return 'AI pulse summary is temporarily unavailable due to a provider error. Monitoring continues normally.'
  }
}

export function PulseSummaryCard({ summary }: PulseSummaryCardProps) {
  const status = summary?.status ?? null
  const badgeLabel = status ? STATUS_LABELS[status] : 'Pending'
  const statusClass = status ? `summary-status summary-status-${status}` : 'summary-status'
  const cardClass =
    status === 'ready' ? 'panel pulse-summary-card pulse-summary-ready' : 'panel pulse-summary-card'

  return (
    <section className={cardClass} aria-label="AI Pulse Summary">
      <div className="panel-header">
        <div>
          <div className="summary-title-row">
            <h2>AI Pulse Summary</h2>
            <span className="summary-scope">Global · {summary?.window_minutes ?? 5}m</span>
          </div>
          <p className="panel-subtitle">
            Shared plain-English overview across all wikis (not scoped by the wiki filter)
          </p>
        </div>

        <span className={statusClass} data-testid="pulse-summary-status">
          <span className="summary-status-dot" aria-hidden="true" />
          {badgeLabel}
        </span>
      </div>

      <p
        className={
          status === 'ready' ? 'pulse-summary-body' : 'pulse-summary-body pulse-summary-muted'
        }
        data-testid="pulse-summary-text"
      >
        {getDisplayCopy(summary)}
      </p>

      {summary !== null && summary.status === 'ready' && (
        <div className="pulse-summary-meta tabular-nums">
          <span>Generated {formatTimestamp(summary.generated_at)}</span>
          <span>Global EPM: {formatCount(summary.edits_per_minute)}</span>
          <span>Global 5m edits: {formatCount(summary.edits_last_5m)}</span>
        </div>
      )}
    </section>
  )
}
