import { useState } from 'react'
import { Check, Copy, Download, FlaskConical, ImageOff, Play } from 'lucide-react'
import { Badge, Button } from '@/components/ui'
import { useToast } from '@/components/ui/toast'
import { downloadFile, toErrorInfo } from '@/lib/api'
import { cn, formatDate } from '@/lib/utils'
import type { ErrorInfo } from '@/lib/types'
import { ErrorNotice } from './ErrorNotice'
import type { Generation, Status } from '@/lib/types'

const TONES: Record<Status, 'neutral' | 'info' | 'accent' | 'ok' | 'bad'> = {
  pending: 'neutral', queued: 'info', processing: 'accent', completed: 'ok', failed: 'bad',
}
const LABELS: Record<Status, string> = {
  pending: 'Pending', queued: 'Queued', processing: 'Processing', completed: 'Completed', failed: 'Failed',
}

export function StatusBadge({ status }: { status: Status }) {
  return <Badge tone={TONES[status]}>{LABELS[status]}</Badge>
}

export function CopyButton({ text, label = 'Copy', size = 'sm' }: { text: string; label?: string; size?: 'sm' | 'md' }) {
  const [done, setDone] = useState(false)
  const toast = useToast()
  return (
    <Button
      size={size}
      variant="ghost"
      onClick={async () => {
        try {
          await navigator.clipboard.writeText(text)
          setDone(true)
          window.setTimeout(() => setDone(false), 1500)
        } catch {
          toast('Could not copy. Select the text and copy it manually.', 'error')
        }
      }}
    >
      {done ? <Check className="h-4 w-4 text-ok" /> : <Copy className="h-4 w-4" />}
      {done ? 'Copied' : label}
    </Button>
  )
}

export function MissingFile({ className, detail }: { className?: string; detail?: string }) {
  return (
    <div className={cn('flex h-full w-full flex-col items-center justify-center gap-1 bg-raised p-3 text-center text-xs text-mute', className)}>
      <ImageOff className="h-5 w-5" />
      <span className="font-medium text-bone/80">File missing</span>
      {detail && <span>{detail}</span>}
    </div>
  )
}

/** Thumbnail for a creation: first image, or a muted paused video frame. */
export function MediaThumb({ g, className }: { g: Generation; className?: string }) {
  const m = g.media[0]
  const [broken, setBroken] = useState(false)
  const base = 'h-full w-full object-cover'
  if (g.status === 'completed' && m) {
    if (broken) return <MissingFile className={className} />
    return m.mime.startsWith('video') ? (
      <div className={cn('relative h-full w-full', className)}>
        <video src={m.url + '#t=0.1'} preload="metadata" muted playsInline className={base} onError={() => setBroken(true)} />
        <span className="absolute bottom-2 right-2 rounded bg-black/60 p-1"><Play className="h-3 w-3" /></span>
      </div>
    ) : (
      <img src={m.url} alt={g.prompt.slice(0, 80)} loading="lazy" className={cn(base, className)} onError={() => setBroken(true)} />
    )
  }
  return (
    <div className={cn('flex h-full w-full items-center justify-center bg-raised p-3 text-center text-xs text-mute', className)}>
      {g.status === 'failed' ? 'No output' : 'Generating'}
    </div>
  )
}

export function CreationCard({ g, onOpen }: { g: Generation; onOpen: (id: string) => void }) {
  const portrait = (g.height ?? 0) > (g.width ?? 0)
  return (
    <button onClick={() => onOpen(g.id)} className="group flex flex-col justify-start overflow-hidden rounded-lg border border-line bg-panel text-left transition-colors hover:border-mute/60">
      <div className={cn('relative w-full overflow-hidden bg-raised', portrait ? 'aspect-[4/5]' : 'aspect-video')}>
        <MediaThumb g={g} />
        <div className="absolute left-2 top-2 flex gap-1 rounded-md bg-ink/85 p-1 backdrop-blur-sm">
          <StatusBadge status={g.status} />
          {g.is_experiment && <Badge tone="info"><FlaskConical className="h-3 w-3" />Experiment</Badge>}
        </div>
      </div>
      <div className="space-y-1 p-3">
        <p className="line-clamp-2 text-sm">{g.prompt || '(no prompt)'}</p>
        <p className="truncate text-xs text-mute">{g.model.split('/').pop()}</p>
        <p className="text-xs text-mute/80">{formatDate(g.created_at)}</p>
      </div>
    </button>
  )
}

export function Section({ title, hint, children, action }: { title: string; hint?: string; children: React.ReactNode; action?: React.ReactNode }) {
  return (
    <section className="space-y-3 rounded-lg border border-line bg-panel p-4">
      <div className="flex items-start justify-between gap-3">
        <div>
          <h2 className="text-sm font-semibold">{title}</h2>
          {hint && <p className="mt-0.5 text-xs text-mute">{hint}</p>}
        </div>
        {action}
      </div>
      {children}
    </section>
  )
}

export function NumField({ label, value, onChange, placeholder, min, max, step, hint }: { label: string; value: number | null; onChange: (v: number | null) => void; placeholder?: string; min?: number; max?: number; step?: number; hint?: string }) {
  return (
    <label className="block space-y-1.5">
      <span className="studio-label block">{label}</span>
      <input
        type="number" value={value ?? ''} placeholder={placeholder} min={min} max={max} step={step}
        onChange={(e) => onChange(e.target.value === '' ? null : Number(e.target.value))}
        className="h-10 w-full rounded-md px-3 text-sm"
      />
      {hint && <span className="block text-xs text-mute/80">{hint}</span>}
    </label>
  )
}


/** Downloads through fetch so a missing or failing file produces a real explanation, not a broken download. */
export function DownloadButton({ url, filename, label = 'Download', variant = 'primary' }: { url: string; filename: string; label?: string; variant?: 'primary' | 'secondary' }) {
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<ErrorInfo | null>(null)
  const run = async () => {
    setBusy(true)
    setError(null)
    try {
      await downloadFile(url, filename)
    } catch (e) {
      setError(toErrorInfo(e))
    } finally {
      setBusy(false)
    }
  }
  return (
    <>
      <Button size="sm" variant={variant} loading={busy} onClick={run}><Download className="h-4 w-4" />{label}</Button>
      {error && <div className="basis-full"><ErrorNotice error={error} onRetry={run} /></div>}
    </>
  )
}
