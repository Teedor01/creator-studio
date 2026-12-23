import { useState } from 'react'
import { AlertTriangle, Check, Copy, RefreshCw } from 'lucide-react'
import { Button, Spinner } from '@/components/ui'
import { toErrorInfo } from '@/lib/api'
import type { ErrorInfo, Generation } from '@/lib/types'
import { cn } from '@/lib/utils'

const CATEGORY_LABEL: Record<string, string> = {
  validation_error: 'Validation error',
  api_error: 'API error',
  network_error: 'Network error',
  timeout: 'Timeout',
  configuration_error: 'Configuration error',
  internal_error: 'Internal error',
}

const SOURCE_LABEL: Record<string, string> = {
  crynux: 'reported by Crynux', studio_polling: "the studio's own wait limit", http_request: 'no answer from Crynux',
}

const STAGE_LABEL: Record<string, string> = {
  submit: 'submitting the task', poll: 'checking task status', generation: 'running on Crynux', download: 'downloading the result',
  validate: 'checking the result file', input: 'preparing inputs', internal: 'inside the studio', startup: 'studio restart',
}

/** Everything known about a failure, as plain text, for pasting into a bug report or a message. */
export function errorReport(info: ErrorInfo, context?: Record<string, string | null | undefined>): string {
  const lines = [info.message]
  const facts: [string, unknown][] = [
    ['category', info.category], ['code', info.code], ['stage', info.stage], ['source', info.source], ['timeout kind', info.timeout_kind],
    ['crynux http status', info.upstream_status ?? info.status], ['crynux said', info.upstream_message], ['hint', info.hint],
    ...Object.entries(context ?? {}),
  ]
  for (const [k, v] of facts) if (v !== undefined && v !== null && v !== '') lines.push(`${k}: ${v}`)
  if (info.details) lines.push(`details: ${JSON.stringify(info.details, null, 2)}`)
  return lines.join('\n')
}

interface Props {
  error: ErrorInfo | Error | unknown
  title?: string
  onRetry?: () => void
  retryLabel?: string
  tone?: 'error' | 'warning'
  context?: Record<string, string | null | undefined>
  className?: string
}

/** Shows what failed and why, in the service's own words, with a next step. Never a bare "something went wrong". */
export function ErrorNotice({ error, title, onRetry, retryLabel = 'Try again', tone = 'error', context, className }: Props) {
  const info = error && typeof error === 'object' && 'message' in (error as object) && !(error instanceof Error) ? (error as ErrorInfo) : toErrorInfo(error)
  const [copied, setCopied] = useState(false)
  const status = info.upstream_status ?? info.status
  const meta = [
    info.category ? CATEGORY_LABEL[info.category] ?? info.category : null,
    info.source ? SOURCE_LABEL[info.source] ?? info.source : null,
    status ? `HTTP ${status}` : null,
    info.code ? `code: ${info.code}` : null,
    info.stage ? `while ${STAGE_LABEL[info.stage] ?? info.stage}` : null,
  ].filter(Boolean)
  const palette = tone === 'warning' ? 'border-accent/40 bg-accent/10' : 'border-bad/30 bg-bad/10'
  return (
    <div role="alert" className={cn('space-y-2.5 rounded-md border p-4 text-sm', palette, className)}>
      <div className="flex items-start gap-2">
        <AlertTriangle className={cn('mt-0.5 h-4 w-4 shrink-0', tone === 'warning' ? 'text-accent' : 'text-bad')} />
        <div className="min-w-0 space-y-1.5">
          {title && <p className="font-medium">{title}</p>}
          <p className="whitespace-pre-wrap break-words text-bone/95" data-testid="error-message">{info.message}</p>
          {info.hint && <p className="text-bone/80"><span className="font-medium">What to do: </span>{info.hint}</p>}
          {meta.length > 0 && <p className="timecode break-words text-xs text-mute">{meta.join(' · ')}</p>}
        </div>
      </div>
      {info.details != null && (
        <details className="text-xs">
          <summary className="cursor-pointer text-mute">Technical details</summary>
          <pre className="timecode mt-2 max-h-48 overflow-auto rounded bg-ink p-3">{JSON.stringify(info.details, null, 2)}</pre>
        </details>
      )}
      <div className="flex flex-wrap gap-2">
        {onRetry && <Button size="sm" variant="secondary" onClick={onRetry}><RefreshCw className="h-4 w-4" />{retryLabel}</Button>}
        <Button
          size="sm"
          variant="ghost"
          onClick={async () => {
            try {
              await navigator.clipboard.writeText(errorReport(info, context))
              setCopied(true)
              window.setTimeout(() => setCopied(false), 1500)
            } catch {
              /* clipboard unavailable */
            }
          }}
        >
          {copied ? <Check className="h-4 w-4 text-ok" /> : <Copy className="h-4 w-4" />}{copied ? 'Copied' : 'Copy error details'}
        </Button>
      </div>
    </div>
  )
}


/** The recorded reason a job failed, in full, as structured info. */
export function jobErrorInfo(g: Generation): ErrorInfo {
  return {
    ...(g.error_info ?? {}),
    message: g.error_message ?? 'No error message was recorded for this job.',
    code: g.error_code ?? g.error_info?.code ?? null,
  }
}

/** Shown when a page's data could not be loaded. A plain network outage is covered by the global banner instead. */
export function LoadError({ error, onRetry }: { error: unknown; onRetry?: () => void }) {
  const info = toErrorInfo(error)
  if (info.code === 'network') return <div className="flex justify-center py-16"><Spinner /></div>
  return <ErrorNotice error={info} title="Could not load this page" onRetry={onRetry} />
}
