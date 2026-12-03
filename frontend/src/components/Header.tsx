import type { ConnectionState, StreamSource, StreamState } from '../types/events'

export interface HeaderProps {
  connectionState: ConnectionState
  streamSource: StreamSource
  streamState: StreamState
  activeWikis: string[]
  selectedWiki: string | null
  onSelectWiki: (wiki: string | null) => void
  reconnectCount: number
}

const STREAM_STATE_LABELS: Record<StreamState, string> = {
  idle: 'Idle',
  connecting: 'Connecting',
  connected: 'Connected',
  reconnecting: 'Reconnecting',
  replaying: 'Replaying',
  completed: 'Replay Complete',
  disconnected: 'Disconnected',
}

const WS_STATE_LABELS: Record<ConnectionState, string> = {
  connecting: 'WS Connecting',
  connected: 'WS Connected',
  reconnecting: 'WS Reconnecting',
  disconnected: 'WS Disconnected',
}

export function Header({
  connectionState,
  streamSource,
  streamState,
  activeWikis,
  selectedWiki,
  onSelectWiki,
  reconnectCount,
}: HeaderProps) {
  const wikiOptions =
    selectedWiki && !activeWikis.includes(selectedWiki)
      ? [selectedWiki, ...activeWikis]
      : activeWikis

  const modeLabel =
    streamSource === 'replay'
      ? 'REPLAY MODE'
      : streamSource === 'live'
        ? 'LIVE STREAM'
        : 'STREAM OFF'

  return (
    <header className="dashboard-header">
      <div className="header-brand">
        <div className="brand-mark" aria-hidden="true">
          WP
        </div>
        <div>
          <div className="brand-title-row">
            <h1>WikiPulse</h1>
            <span className={`mode-badge mode-${streamSource}`} data-testid="mode-badge">
              {modeLabel}
            </span>
          </div>
          <p className="brand-subtitle">Real-time Wikimedia RecentChanges Monitor</p>
        </div>
      </div>

      <div className="header-controls">
        <div className="status-group" role="status" aria-live="polite">
          <span className={`status-pill status-${connectionState}`} data-testid="ws-status">
            <span className="status-dot" aria-hidden="true" />
            {WS_STATE_LABELS[connectionState]}
            {connectionState === 'reconnecting' && reconnectCount > 0 ? ` (#${reconnectCount})` : ''}
          </span>
          <span className={`status-pill stream-${streamState}`} data-testid="stream-status">
            Stream: {STREAM_STATE_LABELS[streamState]}
          </span>
        </div>

        <div className="wiki-filter-group">
          <label htmlFor="wiki-filter-select" className="filter-label">
            Wiki
          </label>
          <select
            id="wiki-filter-select"
            className="wiki-select"
            value={selectedWiki ?? ''}
            onChange={(event) => onSelectWiki(event.target.value || null)}
          >
            <option value="">All wikis</option>
            {wikiOptions.map((wiki) => (
              <option key={wiki} value={wiki}>
                {wiki}
              </option>
            ))}
          </select>
          {selectedWiki !== null && (
            <button
              type="button"
              className="clear-filter-btn"
              onClick={() => onSelectWiki(null)}
            >
              Clear
            </button>
          )}
        </div>
      </div>
    </header>
  )
}
