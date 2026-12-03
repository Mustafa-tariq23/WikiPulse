import type { TopPage } from '../types/events'
import { formatCount, getSafeUrl } from '../utils/format'

export interface TopPagesCardProps {
  topPages: TopPage[]
  selectedWiki: string | null
}

export function TopPagesCard({ topPages, selectedWiki }: TopPagesCardProps) {
  const maxCount = topPages.reduce((max, page) => Math.max(max, page.count), 0)

  return (
    <section className="panel top-pages-card" aria-label="Top 10 most-edited pages">
      <div className="panel-header">
        <div>
          <h2>Top 10 Most-Edited Pages</h2>
          <p className="panel-subtitle">
            Rolling 5-minute window {selectedWiki ? `· ${selectedWiki}` : '· All wikis'}
          </p>
        </div>
        <span className="count-pill tabular-nums">{topPages.length}</span>
      </div>

      {topPages.length === 0 ? (
        <div className="empty-state">No edits recorded in the last 5 minutes.</div>
      ) : (
        <ol className="top-pages-list">
          {topPages.map((page, index) => {
            const safeUrl = getSafeUrl(page.title_url)
            const widthPct = maxCount > 0 ? Math.max(6, Math.round((page.count / maxCount) * 100)) : 0
            return (
              <li key={`${page.wiki}::${page.title}`} className="top-page-item">
                <span className="top-page-rank tabular-nums">{index + 1}</span>
                <div className="top-page-main">
                  <div className="top-page-title-row">
                    {safeUrl ? (
                      <a
                        href={safeUrl}
                        target="_blank"
                        rel="noopener noreferrer"
                        className="top-page-link"
                        title={page.title}
                      >
                        {page.title}
                      </a>
                    ) : (
                      <span className="top-page-title" title={page.title}>
                        {page.title}
                      </span>
                    )}
                    <span className="wiki-badge">{page.wiki}</span>
                  </div>
                  <div className="top-page-bar-track" aria-hidden="true">
                    <div className="top-page-bar-fill" style={{ width: `${widthPct}%` }} />
                  </div>
                </div>
                <span className="top-page-count tabular-nums">{formatCount(page.count)}</span>
              </li>
            )
          })}
        </ol>
      )}
    </section>
  )
}
