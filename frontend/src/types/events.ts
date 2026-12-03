export type TimestampSource = 'event_timestamp' | 'meta_dt' | 'ingest_time'

export type StreamSource = 'live' | 'replay' | 'none'

export type StreamState =
  | 'idle'
  | 'connecting'
  | 'connected'
  | 'reconnecting'
  | 'replaying'
  | 'completed'
  | 'disconnected'

export type ConnectionState = 'connecting' | 'connected' | 'reconnecting' | 'disconnected'

export type PulseSummaryStatus = 'ready' | 'unavailable' | 'empty' | 'error'

export type VandalismClassification =
  | 'likely_suspicious'
  | 'needs_review'
  | 'insufficient_evidence'

export type AssessmentSource = 'ai' | 'heuristic'

export interface PulseSummary {
  text: string
  generated_at: number
  status: PulseSummaryStatus
  scope: 'global'
  window_minutes: number
  edits_per_minute: number
  edits_last_5m: number
  error?: string | null
}

export interface VandalismAssessment {
  event_id: string
  wiki: string
  classification: VandalismClassification
  confidence: number
  reason: string
  signals: string[]
  metadata_limitation: string
  assessed_at: number
  source: AssessmentSource
}

export interface NormalizedEdit {
  event_id: string
  type: string
  wiki: string
  title: string
  title_url: string | null
  user: string
  comment: string
  namespace: number
  timestamp: number
  timestamp_source: TimestampSource
  bot: boolean
  minor: boolean
  length_old: number | null
  length_new: number | null
  length_delta: number | null
  revision_old: number | null
  revision_new: number | null
  log_type: string | null
  log_action: string | null
}

export interface TopPage {
  wiki: string
  title: string
  title_url: string | null
  count: number
  last_edited: number
}

export interface EpmHistoryPoint {
  minute: string
  count: number
}

export interface StatsSnapshot {
  edits_per_minute: number
  edits_last_5m: number
  epm_history: EpmHistoryPoint[]
  top_pages: TopPage[]
  active_wikis: string[]
  wiki_filter: string | null
  as_of: number
  epm_window_seconds: number
  top_pages_window_seconds: number
}

export interface SnapshotPayload {
  stats: StatsSnapshot
  recent_edits: NormalizedEdit[]
  active_wikis: string[]
  stream_source: StreamSource
  stream_state: StreamState
  summary?: PulseSummary | null
  vandalism_assessments?: Record<string, VandalismAssessment>
}

export interface StatusPayload {
  stream_source: StreamSource
  stream_state: StreamState
}

export type ServerMessage =
  | { type: 'snapshot'; data: SnapshotPayload }
  | { type: 'edit'; data: NormalizedEdit }
  | { type: 'stats'; data: StatsSnapshot }
  | { type: 'status'; data: StatusPayload }
  | { type: 'summary'; data: PulseSummary }
  | { type: 'vandalism_update'; data: VandalismAssessment }

export interface SetFilterMessage {
  type: 'set_filter'
  wiki: string | null
}

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === 'object' && value !== null && !Array.isArray(value)
}

function isNormalizedEdit(value: unknown): value is NormalizedEdit {
  return (
    isRecord(value) &&
    typeof value.event_id === 'string' &&
    typeof value.type === 'string' &&
    typeof value.wiki === 'string' &&
    typeof value.title === 'string' &&
    typeof value.user === 'string' &&
    typeof value.timestamp === 'number'
  )
}

function isStatsSnapshot(value: unknown): value is StatsSnapshot {
  return (
    isRecord(value) &&
    typeof value.edits_per_minute === 'number' &&
    typeof value.edits_last_5m === 'number' &&
    Array.isArray(value.epm_history) &&
    Array.isArray(value.top_pages) &&
    Array.isArray(value.active_wikis)
  )
}

const PULSE_SUMMARY_STATUSES: ReadonlySet<string> = new Set([
  'ready',
  'unavailable',
  'empty',
  'error',
])

const VANDALISM_CLASSIFICATIONS: ReadonlySet<string> = new Set([
  'likely_suspicious',
  'needs_review',
  'insufficient_evidence',
])

const ASSESSMENT_SOURCES: ReadonlySet<string> = new Set(['ai', 'heuristic'])

function isFiniteNumber(value: unknown): value is number {
  return typeof value === 'number' && Number.isFinite(value)
}

function isStringArray(value: unknown): value is string[] {
  return Array.isArray(value) && value.every((item) => typeof item === 'string')
}

export function isPulseSummary(value: unknown): value is PulseSummary {
  return (
    isRecord(value) &&
    typeof value.text === 'string' &&
    isFiniteNumber(value.generated_at) &&
    typeof value.status === 'string' &&
    PULSE_SUMMARY_STATUSES.has(value.status) &&
    value.scope === 'global' &&
    isFiniteNumber(value.window_minutes) &&
    isFiniteNumber(value.edits_per_minute) &&
    isFiniteNumber(value.edits_last_5m) &&
    (value.error === undefined || value.error === null || typeof value.error === 'string')
  )
}

export function isVandalismAssessment(value: unknown): value is VandalismAssessment {
  return (
    isRecord(value) &&
    typeof value.event_id === 'string' &&
    value.event_id.length > 0 &&
    typeof value.wiki === 'string' &&
    value.wiki.length > 0 &&
    typeof value.classification === 'string' &&
    VANDALISM_CLASSIFICATIONS.has(value.classification) &&
    isFiniteNumber(value.confidence) &&
    value.confidence >= 0 &&
    value.confidence <= 1 &&
    typeof value.reason === 'string' &&
    isStringArray(value.signals) &&
    typeof value.metadata_limitation === 'string' &&
    isFiniteNumber(value.assessed_at) &&
    typeof value.source === 'string' &&
    ASSESSMENT_SOURCES.has(value.source)
  )
}

function isVandalismAssessmentMap(
  value: unknown,
): value is Record<string, VandalismAssessment> {
  if (!isRecord(value)) {
    return false
  }
  return Object.entries(value).every(
    ([key, item]) => isVandalismAssessment(item) && item.event_id === key,
  )
}

function isSnapshotPayload(value: unknown): value is SnapshotPayload {
  return (
    isRecord(value) &&
    isStatsSnapshot(value.stats) &&
    Array.isArray(value.recent_edits) &&
    Array.isArray(value.active_wikis) &&
    typeof value.stream_source === 'string' &&
    typeof value.stream_state === 'string' &&
    (value.summary === undefined || value.summary === null || isPulseSummary(value.summary)) &&
    (value.vandalism_assessments === undefined ||
      isVandalismAssessmentMap(value.vandalism_assessments))
  )
}

function isStatusPayload(value: unknown): value is StatusPayload {
  return (
    isRecord(value) &&
    typeof value.stream_source === 'string' &&
    typeof value.stream_state === 'string'
  )
}

/**
 * Safely parse and structurally validate an incoming WebSocket JSON message.
 * Returns null if JSON is malformed or does not match a known message envelope.
 */
export function parseServerMessage(raw: string): ServerMessage | null {
  let parsed: unknown
  try {
    parsed = JSON.parse(raw)
  } catch {
    return null
  }

  if (!isRecord(parsed) || typeof parsed.type !== 'string') {
    return null
  }

  switch (parsed.type) {
    case 'snapshot':
      return isSnapshotPayload(parsed.data) ? { type: 'snapshot', data: parsed.data } : null
    case 'edit':
      return isNormalizedEdit(parsed.data) ? { type: 'edit', data: parsed.data } : null
    case 'stats':
      return isStatsSnapshot(parsed.data) ? { type: 'stats', data: parsed.data } : null
    case 'status':
      return isStatusPayload(parsed.data) ? { type: 'status', data: parsed.data } : null
    case 'summary':
      return isPulseSummary(parsed.data) ? { type: 'summary', data: parsed.data } : null
    case 'vandalism_update':
      return isVandalismAssessment(parsed.data)
        ? { type: 'vandalism_update', data: parsed.data }
        : null
    default:
      return null
  }
}
