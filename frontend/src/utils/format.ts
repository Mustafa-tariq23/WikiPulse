/**
 * Formatting and URL safety helpers for WikiPulse UI components.
 */

export function formatTimestamp(epochSeconds: number): string {
  if (!Number.isFinite(epochSeconds) || epochSeconds <= 0) {
    return '--:--:--'
  }
  const date = new Date(epochSeconds * 1000)
  return date.toISOString().slice(11, 19) + ' UTC'
}

export function formatMinuteLabel(isoMinute: string): string {
  if (!isoMinute || isoMinute.length < 16) {
    return isoMinute || '--:--'
  }
  return isoMinute.slice(11, 16)
}

export function formatLengthDelta(delta: number | null): string | null {
  if (delta === null || !Number.isFinite(delta)) {
    return null
  }
  return delta > 0 ? `+${delta}` : `${delta}`
}

export function formatCount(value: number): string {
  if (!Number.isFinite(value)) {
    return '0'
  }
  return value.toLocaleString('en-US')
}

/**
 * Allow only http/https URLs for external Wikipedia links to prevent javascript:/data: XSS.
 */
export function getSafeUrl(rawUrl: string | null): string | null {
  if (!rawUrl) {
    return null
  }
  const trimmed = rawUrl.trim()
  if (!trimmed) {
    return null
  }
  try {
    const parsed = new URL(trimmed)
    if (parsed.protocol === 'http:' || parsed.protocol === 'https:') {
      return parsed.toString()
    }
    return null
  } catch {
    return null
  }
}
