import { useState } from 'react'
import { Maximize2, RefreshCw, SlidersHorizontal } from 'lucide-react'
import { Button, IndeterminateBar, Modal, Spinner } from '@/components/ui'
import { useToast } from '@/components/ui/toast'
import { api, toErrorInfo } from '@/lib/api'
import { useFetch, useNow } from '@/lib/hooks'
import { cn, formatClock, uuid } from '@/lib/utils'
import type { Generation } from '@/lib/types'
import { CopyButton, DownloadButton, MissingFile, StatusBadge } from './common'
import { ErrorNotice, jobErrorInfo } from './ErrorNotice'

const STEPS = ['Sent', 'Queued', 'Running', 'Saved'] as const
const stepIndex = (g: Generation) =>
  g.status === 'completed' ? 4 : g.status === 'processing' ? 2 : g.status === 'queued' ? 1 : 0

export function ResultMedia({ g }: { g: Generation }) {
  const [zoom, setZoom] = useState<string | null>(null)
  const [broken, setBroken] = useState<Record<number, boolean>>({})
  const markBroken = (i: number) => setBroken((b) => ({ ...b, [i]: true }))
  const before = g.references?.find((r) => r.kind === 'image')
  if (g.media.length === 0) return null
  const isVideo = g.media[0].mime.startsWith('video')
  if (isVideo) {
    const m = g.media[0]
    return (
      <div className={cn('grid gap-3', before && g.mode === 'i2v' ? 'sm:grid-cols-2' : '')}>
        {before && g.mode === 'i2v' && (
          <figure className="space-y-1">
            <figcaption className="studio-label">Before</figcaption>
            <img src={before.url} alt="Source image" className="w-full rounded-md border border-line object-contain bg-black" />
          </figure>
        )}
        <figure className="space-y-1">
          {before && g.mode === 'i2v' && <figcaption className="studio-label">After</figcaption>}
          {broken[m.index] ? (
            <div className="aspect-video overflow-hidden rounded-md border border-line"><MissingFile detail="The video is no longer on disk. Use Regenerate to create it again." /></div>
          ) : (
            <video src={m.url} controls loop playsInline className="w-full rounded-md border border-line bg-black" onError={() => markBroken(m.index)} />
          )}
        </figure>
      </div>
    )
  }
  return (
    <>
      <div className={cn('grid gap-3', g.media.length > 1 ? 'grid-cols-2' : 'grid-cols-1')}>
        {g.media.map((m) => (
          <div key={m.index} className="group relative overflow-hidden rounded-md border border-line bg-black">
            {broken[m.index] ? (
              <div className="aspect-square"><MissingFile detail="The image is no longer on disk. Use Regenerate to create it again." /></div>
            ) : (
              <img src={m.url} alt={g.prompt.slice(0, 80)} className="w-full object-contain" onError={() => markBroken(m.index)} />
            )}
            <Button size="icon" variant="secondary" className="absolute right-2 top-2 h-8 w-8 opacity-0 transition-opacity focus:opacity-100 group-hover:opacity-100" onClick={() => setZoom(m.url)} aria-label="View full size">
              <Maximize2 className="h-4 w-4" />
            </Button>
          </div>
        ))}
      </div>
      <Modal open={!!zoom} onClose={() => setZoom(null)} title="Full size" size="xl">
        {zoom && <img src={zoom} alt="Full size result" className="mx-auto max-h-[80vh] object-contain" />}
      </Modal>
    </>
  )
}

export function JobPanel({ id, onRegenerated, onDetails }: { id: string; onRegenerated: (newId: string) => void; onDetails?: (id: string) => void }) {
  const { data: g, error } = useFetch(() => api.get<Generation>(`/api/generations/${id}`), [id], {
    interval: (d) => (d && (d.status === 'completed' || d.status === 'failed') ? null : 2000),
  })
  const toast = useToast()
  const [busy, setBusy] = useState(false)
  const [retryError, setRetryError] = useState<ReturnType<typeof toErrorInfo> | null>(null)
  const active = !!g && g.status !== 'completed' && g.status !== 'failed'
  const now = useNow(active)

  async function regenerate(sameSeed: boolean) {
    setBusy(true)
    setRetryError(null)
    try {
      const n = await api.post<Generation>(`/api/generations/${id}/regenerate`, { same_seed: sameSeed, client_request_id: uuid() })
      onRegenerated(n.id)
    } catch (e) {
      setRetryError(toErrorInfo(e))
    } finally {
      setBusy(false)
    }
  }

  if (error && !g) return <ErrorNotice error={error} title="Could not load this job" />
  if (!g) return <div className="flex justify-center p-10"><Spinner /></div>

  const elapsed = g.duration_seconds ?? (now - new Date(g.created_at + (g.created_at.endsWith('Z') ? '' : 'Z')).getTime()) / 1000
  const idx = stepIndex(g)

  return (
    <div className="space-y-4" aria-live="polite">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div className="flex items-center gap-3">
          <StatusBadge status={g.status} />
          <span className="timecode text-2xl" aria-label="Elapsed time">{formatClock(elapsed)}</span>
        </div>
        <div className="flex items-center gap-1 text-xs text-mute">
          {g.crynux_task_id && <span className="timecode">task {g.crynux_task_id.slice(0, 12)}</span>}
          {onDetails && <Button size="sm" variant="ghost" onClick={() => onDetails(g.id)}><SlidersHorizontal className="h-4 w-4" />Details</Button>}
        </div>
      </div>

      {g.status !== 'failed' && (
        <ol className="grid grid-cols-4 gap-2 text-xs">
          {STEPS.map((s, i) => (
            <li key={s} className={cn('border-t-2 pt-1.5', i < idx ? 'border-ok text-bone' : i === idx ? 'border-accent text-bone' : 'border-line text-mute')}>
              {s}
              {i === idx && g.phase && g.status !== 'completed' && g.phase.toLowerCase() !== s.toLowerCase() && <span className="block text-mute">{g.phase}</span>}
            </li>
          ))}
        </ol>
      )}
      {active && (
        <div className="space-y-2">
          <IndeterminateBar />
          <p className="text-xs text-mute">
            {g.status === 'pending' ? 'Sending to Crynux...' : g.status === 'queued' ? `Waiting for a node on the Crynux network.${g.kind === 'video' ? ' Video can take several minutes.' : ''}` : 'A node is generating your result.'}
          </p>
        </div>
      )}

      {active && g.error_info?.transient && (
        <ErrorNotice tone="warning" title={`Having trouble checking the task status (attempt ${g.error_info.attempt ?? 1}). Retrying automatically.`}
          error={{ ...g.error_info, message: g.error_info.message ?? 'Status check failed.' }} />
      )}

      {g.status === 'failed' && (
        <>
          <ErrorNotice title="This generation failed" error={jobErrorInfo(g)} onRetry={() => regenerate(true)} retryLabel="Try again"
            context={{ job: g.id, 'crynux task': g.crynux_task_id, model: g.model }} />
          {retryError && <ErrorNotice error={retryError} title="Could not start the retry" />}
        </>
      )}

      {g.status === 'completed' && (
        <>
          <ResultMedia g={g} />
          <div className="flex flex-wrap gap-2">
            {g.media.map((m) => (
              <DownloadButton key={m.index} url={m.download_url} filename={`crynux-${g.id.slice(0, 8)}-${m.index + 1}`} label={`Download${g.media.length > 1 ? ` ${m.index + 1}` : ''}`} />
            ))}
            <Button size="sm" loading={busy} onClick={() => regenerate(false)}><RefreshCw className="h-4 w-4" />Regenerate</Button>
            <CopyButton text={g.prompt} label="Copy prompt" />
            {retryError && <div className="basis-full"><ErrorNotice error={retryError} title="Could not regenerate" /></div>}
          </div>
        </>
      )}
    </div>
  )
}
