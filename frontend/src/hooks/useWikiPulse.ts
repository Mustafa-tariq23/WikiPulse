import { useCallback, useEffect, useRef, useState } from 'react'

import {
  type ConnectionState,
  type NormalizedEdit,
  type SetFilterMessage,
  type StatsSnapshot,
  type StreamSource,
  type StreamState,
  parseServerMessage,
} from '../types/events'

const DEFAULT_WS_URL = 'ws://localhost:8000/ws'
const DEFAULT_MAX_EDITS = 200
const INITIAL_RECONNECT_MS = 1000
const MAX_RECONNECT_MS = 15000
const STABLE_CONNECTION_MS = 30000

export interface UseWikiPulseOptions {
  wsUrl?: string
  maxEdits?: number
}

export interface UseWikiPulseResult {
  connectionState: ConnectionState
  streamSource: StreamSource
  streamState: StreamState
  stats: StatsSnapshot | null
  edits: NormalizedEdit[]
  activeWikis: string[]
  selectedWiki: string | null
  setWikiFilter: (wiki: string | null) => void
  reconnectCount: number
}

function dedupeAndBoundEdits(edits: NormalizedEdit[], maxEdits: number): NormalizedEdit[] {
  const seen = new Set<string>()
  const unique: NormalizedEdit[] = []
  for (const edit of edits) {
    if (seen.has(edit.event_id)) {
      continue
    }
    seen.add(edit.event_id)
    unique.push(edit)
    if (unique.length >= maxEdits) {
      break
    }
  }
  return unique
}

export function resolveWsUrl(explicitUrl?: string): string {
  const candidate = explicitUrl ?? import.meta.env.VITE_WS_URL
  if (typeof candidate === 'string' && candidate.trim().length > 0) {
    return candidate.trim()
  }
  return DEFAULT_WS_URL
}

/**
 * Centralized single-WebSocket client hook for WikiPulse.
 * Manages reconnect backoff, strict unmount cleanup, snapshot replacement, and wiki filtering.
 */
export function useWikiPulse(options: UseWikiPulseOptions = {}): UseWikiPulseResult {
  const wsUrl = resolveWsUrl(options.wsUrl)
  const maxEdits = options.maxEdits ?? DEFAULT_MAX_EDITS

  const [connectionState, setConnectionState] = useState<ConnectionState>('connecting')
  const [streamSource, setStreamSource] = useState<StreamSource>('live')
  const [streamState, setStreamState] = useState<StreamState>('idle')
  const [stats, setStats] = useState<StatsSnapshot | null>(null)
  const [edits, setEdits] = useState<NormalizedEdit[]>([])
  const [activeWikis, setActiveWikis] = useState<string[]>([])
  const [selectedWiki, setSelectedWiki] = useState<string | null>(null)
  const [reconnectCount, setReconnectCount] = useState(0)

  const wsRef = useRef<WebSocket | null>(null)
  const selectedWikiRef = useRef<string | null>(null)
  const reconnectAttemptRef = useRef(0)

  const sendFilterOverSocket = useCallback((ws: WebSocket | null, wiki: string | null) => {
    if (!ws || ws.readyState !== WebSocket.OPEN) {
      return
    }
    const payload: SetFilterMessage = { type: 'set_filter', wiki }
    ws.send(JSON.stringify(payload))
  }, [])

  const setWikiFilter = useCallback(
    (wiki: string | null) => {
      const normalized = typeof wiki === 'string' && wiki.trim().length > 0 ? wiki.trim() : null
      selectedWikiRef.current = normalized
      setSelectedWiki(normalized)
      sendFilterOverSocket(wsRef.current, normalized)
    },
    [sendFilterOverSocket],
  )

  useEffect(() => {
    let disposed = false
    let reconnectTimer: ReturnType<typeof setTimeout> | null = null
    let stabilityTimer: ReturnType<typeof setTimeout> | null = null

    const clearReconnectTimer = () => {
      if (reconnectTimer !== null) {
        clearTimeout(reconnectTimer)
        reconnectTimer = null
      }
    }

    const clearStabilityTimer = () => {
      if (stabilityTimer !== null) {
        clearTimeout(stabilityTimer)
        stabilityTimer = null
      }
    }

    const connect = () => {
      if (disposed) {
        return
      }
      setConnectionState(reconnectAttemptRef.current > 0 ? 'reconnecting' : 'connecting')

      const ws = new WebSocket(wsUrl)
      wsRef.current = ws

      ws.onopen = () => {
        if (disposed) {
          ws.close()
          return
        }
        setConnectionState('connected')
        if (selectedWikiRef.current !== null) {
          sendFilterOverSocket(ws, selectedWikiRef.current)
        }
        // Only reset exponential backoff after the connection remains stable.
        clearStabilityTimer()
        stabilityTimer = setTimeout(() => {
          stabilityTimer = null
          if (!disposed) {
            reconnectAttemptRef.current = 0
          }
        }, STABLE_CONNECTION_MS)
      }

      ws.onmessage = (event: MessageEvent) => {
        if (disposed || typeof event.data !== 'string') {
          return
        }
        const message = parseServerMessage(event.data)
        if (!message) {
          return
        }

        switch (message.type) {
          case 'snapshot': {
            const snap = message.data
            // Replace stale state cleanly when receiving a snapshot (connect, reconnect, or set_filter).
            setStats(snap.stats)
            setActiveWikis(snap.active_wikis)
            setStreamSource(snap.stream_source)
            setStreamState(snap.stream_state)
            setEdits(dedupeAndBoundEdits(snap.recent_edits, maxEdits))
            break
          }
          case 'edit': {
            const incoming = message.data
            const activeFilter = selectedWikiRef.current
            if (activeFilter !== null && incoming.wiki !== activeFilter) {
              break
            }
            setEdits((prev) => {
              if (prev.some((item) => item.event_id === incoming.event_id)) {
                return prev
              }
              return [incoming, ...prev].slice(0, maxEdits)
            })
            break
          }
          case 'stats': {
            const nextStats = message.data
            setStats(nextStats)
            setActiveWikis(nextStats.active_wikis)
            break
          }
          case 'status': {
            setStreamSource(message.data.stream_source)
            setStreamState(message.data.stream_state)
            break
          }
        }
      }

      ws.onerror = () => {
        // Close handling and backoff happen deterministically in onclose.
      }

      ws.onclose = () => {
        clearStabilityTimer()
        if (wsRef.current === ws) {
          wsRef.current = null
        }
        if (disposed) {
          setConnectionState('disconnected')
          return
        }

        const attempt = reconnectAttemptRef.current
        const delayMs = Math.min(INITIAL_RECONNECT_MS * 2 ** attempt, MAX_RECONNECT_MS)
        reconnectAttemptRef.current = attempt + 1
        setReconnectCount((c) => c + 1)
        setConnectionState('reconnecting')

        clearReconnectTimer()
        reconnectTimer = setTimeout(connect, delayMs)
      }
    }

    connect()

    return () => {
      disposed = true
      clearReconnectTimer()
      clearStabilityTimer()
      const current = wsRef.current
      wsRef.current = null
      if (current) {
        current.onopen = null
        current.onmessage = null
        current.onerror = null
        current.onclose = null
        current.close()
      }
    }
  }, [wsUrl, maxEdits, sendFilterOverSocket])

  return {
    connectionState,
    streamSource,
    streamState,
    stats,
    edits,
    activeWikis,
    selectedWiki,
    setWikiFilter,
    reconnectCount,
  }
}
