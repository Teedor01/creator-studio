import { clsx, type ClassValue } from 'clsx'
import { twMerge } from 'tailwind-merge'

export function cn(...inputs: ClassValue[]) {
  return twMerge(clsx(inputs))
}

export function formatDate(iso?: string | null): string {
  if (!iso) return '-'
  const d = new Date(iso)
  return d.toLocaleString(undefined, { month: 'short', day: 'numeric', hour: '2-digit', minute: '2-digit' })
}

export function formatClock(totalSeconds: number): string {
  const s = Math.max(0, Math.floor(totalSeconds))
  const h = Math.floor(s / 3600)
  const m = Math.floor((s % 3600) / 60)
  const sec = s % 60
  const mm = String(m).padStart(2, '0')
  const ss = String(sec).padStart(2, '0')
  return h > 0 ? `${h}:${mm}:${ss}` : `${mm}:${ss}`
}

export function formatBytes(n?: number | null): string {
  if (!n) return '-'
  if (n < 1024) return `${n} B`
  if (n < 1024 * 1024) return `${(n / 1024).toFixed(0)} KB`
  return `${(n / 1024 / 1024).toFixed(1)} MB`
}

export const shortId = (id?: string | null) => (id ? id.slice(0, 8) : '-')

export function snap(v: number, multiple = 16) {
  return Math.max(multiple, Math.round(v / multiple) * multiple)
}

/** Mirror of the backend rule: frames rounded to 4k+1. */
export function framesFor(durationSeconds: number, fps: number): number {
  const n = Math.max(1, Math.round(durationSeconds * fps))
  const k = Math.max(1, Math.round((n - 1) / 4))
  return Math.min(1025, 4 * k + 1)
}

export function uuid(): string {
  return typeof crypto !== 'undefined' && 'randomUUID' in crypto
    ? crypto.randomUUID()
    : Math.random().toString(36).slice(2) + Date.now().toString(36)
}


/** A plain-language problem with a size the user typed, using their own number, or null if it is fine. */
export function sizeProblem(label: string, value: number, min: number, max: number, what: string): string | null {
  if (!Number.isFinite(value) || value < min || value > max) {
    return `${label} ${Number.isFinite(value) && value !== 0 ? value.toLocaleString('en-US') : '(empty)'} is outside the allowed range of ${min.toLocaleString('en-US')} to ${max.toLocaleString('en-US')} pixels for ${what}.`
  }
  return null
}
