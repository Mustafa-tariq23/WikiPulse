import type { NormalizedEdit } from '../types/events'
import { formatLengthDelta, formatTimestamp, getSafeUrl } from '../utils/format'

/**
 * WikiPulse LiveFeed (Milestone 1.4).
 *
 * Provenance: Evolves `starter/LiveFeed.tsx` (kept untouched in `starter/` as reference).
 * Preserves the wiki-filtered live edit stream showing `title`, `wiki`, `user`, and
 * optional `comment`, while lifting WebSocket management into `useWikiPulse`, replacing
 * `key={index}` with `key={edit.event_id}`, enforcing strict types, bounding memory, and
 * adding event-type, bot/minor, length-delta, and timestamp metadata.
 */

export interface LiveFeedProps {
  edits: NormalizedEdit[]
  selectedWiki: string | null
  maxEdits: number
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

export function LiveFeed({ edits, selectedWiki, maxEdits }: LiveFeedProps) {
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
            const deltaClass =
              edit.length_delta === null
                ? ''
                : edit.length_delta > 0
                  ? 'delta-positive'
                  : edit.length_delta < 0
                    ? 'delta-negative'
                    : 'delta-neutral'

            return (
              <li
                key={edit.event_id}
                className={edit.type === 'new' ? 'feed-item feed-item-new' : 'feed-item'}
              >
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
              </li>
            )
          })}
        </ul>
      )}
    </section>
  )
}
