import type {
  NormalizedEdit,
  VandalismAssessment,
  VandalismClassification,
} from '../types/events'
import { formatLengthDelta, formatSignalLabel, formatTimestamp, getSafeUrl } from '../utils/format'

/**
 * WikiPulse LiveFeed (Milestone 1.5B).
 *
 * Provenance: Evolves `starter/LiveFeed.tsx` (kept untouched in `starter/` as reference).
 * Preserves the wiki-filtered live edit stream showing `title`, `wiki`, `user`, and
 * optional `comment`, while lifting WebSocket management into `useWikiPulse`, replacing
 * `key={index}` with `key={edit.event_id}`, enforcing strict types, bounding memory, and
 * adding event-type, bot/minor, length-delta, timestamp, and AI vandalism metadata.
 */

export interface LiveFeedProps {
  edits: NormalizedEdit[]
  selectedWiki: string | null
  maxEdits: number
  vandalismAssessments?: Record<string, VandalismAssessment>
}

const CLASSIFICATION_LABELS: Record<VandalismClassification, string> = {
  likely_suspicious: 'Likely suspicious',
  needs_review: 'Needs review',
  insufficient_evidence: 'Insufficient evidence',
}

function getTypeBadgeClass(eventType: string): string {
  switch (eventType) {
    case 'new':
      return 'type-badge type-new'
    case 'edit':
      return 'type-badge type-edit'
    case 'log':
      return 'type-badge type-log'
    default:
      return 'type-badge type-other'
  }
}

export function LiveFeed({
  edits,
  selectedWiki,
  maxEdits,
  vandalismAssessments = {},
}: LiveFeedProps) {
  const shown = selectedWiki ? edits.filter((edit) => edit.wiki === selectedWiki) : edits

  return (
    <section className="panel live-feed-card" aria-label="Live edit feed">
      <div className="panel-header">
        <div>
          <h2>Live Edit Feed</h2>
          <p className="panel-subtitle">
            Reverse chronological · showing {shown.length} of up to {maxEdits} buffered events
            {selectedWiki ? ` · ${selectedWiki}` : ''}
          </p>
        </div>
        <span className="count-pill tabular-nums">{shown.length}</span>
      </div>

      {shown.length === 0 ? (
        <div className="empty-state">
          {selectedWiki
            ? `No recent events buffered for ${selectedWiki}.`
            : 'Waiting for incoming Wikimedia events...'}
        </div>
      ) : (
        <ul className="feed-list">
          {shown.map((edit) => {
            const safeUrl = getSafeUrl(edit.title_url)
            const deltaText = formatLengthDelta(edit.length_delta)
            const assessment = vandalismAssessments[edit.event_id]
            const deltaClass =
              edit.length_delta === null
                ? ''
                : edit.length_delta > 0
                  ? 'delta-positive'
                  : edit.length_delta < 0
                    ? 'delta-negative'
                    : 'delta-neutral'

            const itemClasses = [
              'feed-item',
              edit.type === 'new' ? 'feed-item-new' : '',
              assessment ? `feed-item-${assessment.classification}` : '',
            ]
              .filter(Boolean)
              .join(' ')

            return (
              <li key={edit.event_id} className={itemClasses}>
                <div className="feed-item-top">
                  <div className="feed-badges">
                    <span className={getTypeBadgeClass(edit.type)}>
                      {edit.type === 'new' ? 'NEW PAGE' : edit.type.toUpperCase()}
                    </span>
                    <span className="wiki-badge">{edit.wiki}</span>
                    {edit.bot && <span className="meta-badge badge-bot">BOT</span>}
                    {edit.minor && <span className="meta-badge badge-minor">MINOR</span>}
                    {edit.namespace !== 0 && (
                      <span className="meta-badge badge-ns">ns:{edit.namespace}</span>
                    )}
                    {edit.log_type && (
                      <span className="meta-badge badge-log">
                        {edit.log_type}
                        {edit.log_action ? `/${edit.log_action}` : ''}
                      </span>
                    )}
                    {assessment && (
                      <span
                        className={`assessment-badge assessment-${assessment.classification}`}
                        data-testid={`assessment-badge-${edit.event_id}`}
                      >
                        {CLASSIFICATION_LABELS[assessment.classification]} ·{' '}
                        {Math.round(assessment.confidence * 100)}%
                      </span>
                    )}
                  </div>

                  <div className="feed-right-meta tabular-nums">
                    {deltaText !== null && (
                      <span className={`delta-badge ${deltaClass}`}>{deltaText} B</span>
                    )}
                    <time className="feed-time">{formatTimestamp(edit.timestamp)}</time>
                  </div>
                </div>

                <div className="feed-title-row">
                  {safeUrl ? (
                    <a
                      href={safeUrl}
                      target="_blank"
                      rel="noopener noreferrer"
                      className="feed-title-link"
                    >
                      {edit.title}
                    </a>
                  ) : (
                    <span className="feed-title-text">{edit.title}</span>
                  )}
                  <span className="feed-user">by {edit.user}</span>
                </div>

                {edit.comment && <p className="feed-comment">{edit.comment}</p>}

                {assessment && (
                  <div
                    className={`assessment-box assessment-box-${assessment.classification}`}
                    data-testid={`assessment-box-${edit.event_id}`}
                  >
                    <div className="assessment-header">
                      <span className="assessment-title">
                        AI Metadata Assessment ({CLASSIFICATION_LABELS[assessment.classification]})
                      </span>
                      <span className="assessment-confidence tabular-nums">
                        Confidence: {Math.round(assessment.confidence * 100)}%
                      </span>
                    </div>
                    <p className="assessment-reason">{assessment.reason}</p>
                    {assessment.signals.length > 0 && (
                      <div className="assessment-signals">
                        {assessment.signals.map((signal) => (
                          <span key={signal} className="signal-chip">
                            {formatSignalLabel(signal)}
                          </span>
                        ))}
                      </div>
                    )}
                    <details className="assessment-limitation">
                      <summary>Metadata-only assessment note</summary>
                      <p>{assessment.metadata_limitation}</p>
                    </details>
                  </div>
                )}
              </li>
            )
          })}
        </ul>
      )}
    </section>
  )
}
