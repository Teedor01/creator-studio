import { useEffect, useState } from 'react'
import { useNavigate } from 'react-router-dom'
import { Clapperboard, FlaskConical, RefreshCw, Trash2 } from 'lucide-react'
import { Button, Field, Modal, Spinner, Textarea } from '@/components/ui'
import { useToast } from '@/components/ui/toast'
import { api, errorMessage } from '@/lib/api'
import { MAX_IMAGE_BYTES, imageTooLargeMessage } from '@/lib/limits'
import { useFetch } from '@/lib/hooks'
import { formatBytes, formatClock, formatDate, uuid } from '@/lib/utils'
import type { Experiment, Generation, StudioSeed } from '@/lib/types'
import { CopyButton, DownloadButton, StatusBadge } from './common'
import { ErrorNotice, jobErrorInfo } from './ErrorNotice'
import { ResultMedia } from './JobPanel'

const HIDE = new Set(['model', 'prompt', 'negative_prompt', 'client_request_id', 'image', 'last_image', 'keyframes', 'references', 'video', 'mask_video', 'audio', 'animate', 'prompt_id'])

function Row({ k, v }: { k: string; v: React.ReactNode }) {
  return (
    <div className="flex justify-between gap-4 py-1 text-sm">
      <dt className="shrink-0 text-mute">{k}</dt>
      <dd className="min-w-0 break-words text-right">{v}</dd>
    </div>
  )
}

export function CreationDialog({ id, onClose, onChanged, onOpen }: { id: string | null; onClose: () => void; onChanged?: () => void; onOpen?: (id: string) => void }) {
  const { data: g, loading, reload } = useFetch(
    () => (id ? api.get<Generation>(`/api/generations/${id}`) : Promise.resolve(null)),
    [id],
    { interval: (d) => (d && (d.status === 'completed' || d.status === 'failed') ? null : 2500) },
  )
  const toast = useToast()
  const nav = useNavigate()
  const [confirmDelete, setConfirmDelete] = useState(false)
  const [busy, setBusy] = useState(false)
  const [inputProblem, setInputProblem] = useState<string | null>(null)
  const [exp, setExp] = useState<Experiment>({ hypothesis: '', observations: '', worked: '', failed: '' })
  const [expOpen, setExpOpen] = useState(false)

  useEffect(() => {
    setConfirmDelete(false)
    setInputProblem(null)
    setExpOpen(!!g?.experiment)
    if (g?.experiment) setExp(g.experiment)
    else setExp({ hypothesis: '', observations: '', worked: '', failed: '' })
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [g?.id, !!g?.experiment])

  async function run<T>(fn: () => Promise<T>, ok?: string): Promise<T | undefined> {
    setBusy(true)
    try {
      const r = await fn()
      if (ok) toast(ok)
      return r
    } catch (e) {
      toast(errorMessage(e), 'error')
    } finally {
      setBusy(false)
    }
  }

  function useInStudio() {
    if (!g) return
    const seed: StudioSeed = { prompt: g.prompt, negative_prompt: g.negative_prompt, model: g.model, request: g.params?.request, prompt_id: g.prompt_id ?? undefined }
    nav(g.kind === 'image' ? '/image' : '/video', { state: seed })
    onClose()
  }

  function toVideo() {
    if (!g || !g.media[0]) return
    const m = g.media[0]
    if (m.size_bytes > MAX_IMAGE_BYTES) {   // never hand Video Studio an image Crynux would refuse
      setInputProblem(imageTooLargeMessage(m.size_bytes, 'The image of this creation') + ' Upload a smaller image in Video Studio instead.')
      return
    }
    const seed: StudioSeed = {
      prompt: g.prompt,
      image: { kind: 'image', url: m.url, width: m.width, height: m.height, name: 'From creation', ref: { generation_id: g.id, index: m.index } },
    }
    nav('/video', { state: seed })
    onClose()
  }

  const req = g?.params?.request ?? {}
  const fields = Object.entries(req).filter(([k, v]) => !HIDE.has(k) && v !== null && v !== undefined && typeof v !== 'object')

  return (
    <Modal open={!!id} onClose={onClose} size="xl" title={g ? <span className="flex items-center gap-2"><StatusBadge status={g.status} />{g.kind === 'image' ? 'Image' : 'Video'} creation</span> : 'Creation'}>
      {loading && !g ? (
        <div className="flex justify-center p-16"><Spinner /></div>
      ) : !g ? (
        <p className="p-6 text-sm text-mute">This creation could not be loaded.</p>
      ) : (
        <div className="grid gap-6 p-5 lg:grid-cols-[minmax(0,1.3fr)_minmax(0,1fr)]">
          <div className="space-y-4">
            {g.status === 'completed' ? <ResultMedia g={g} /> : g.status === 'failed' ? (
              <ErrorNotice title="This generation failed" error={jobErrorInfo(g)} context={{ job: g.id, 'crynux task': g.crynux_task_id, model: g.model }} />
            ) : (
              <div className="rounded-md border border-line p-6 text-sm text-mute">Still working. This view updates by itself.</div>
            )}
            {g.references && g.references.length > 0 && g.mode !== 'i2v' && (
              <div className="space-y-1.5">
                <span className="studio-label block">Inputs used</span>
                <div className="grid grid-cols-4 gap-2">
                  {g.references.map((r, i) => (
                    <figure key={i} className="space-y-1 text-[11px] text-mute">
                      <div className="aspect-square overflow-hidden rounded border border-line bg-raised">
                        {r.kind === 'image' ? <img src={r.url} alt={r.role} className="h-full w-full object-cover" /> : r.kind === 'video' ? <video src={r.url} muted className="h-full w-full object-cover" /> : <div className="p-2">audio</div>}
                      </div>
                      <figcaption className="truncate">{r.role}</figcaption>
                    </figure>
                  ))}
                </div>
              </div>
            )}
            <div className="flex flex-wrap gap-2">
              {g.media.map((m) => (
                <DownloadButton key={m.index} url={m.download_url} filename={`crynux-${g.id.slice(0, 8)}-${m.index + 1}`} label={`Download${g.media.length > 1 ? ` ${m.index + 1}` : ''}`} />
              ))}
              <Button size="sm" loading={busy} onClick={async () => {
                const n = await run(() => api.post<Generation>(`/api/generations/${g.id}/regenerate`, { same_seed: false, client_request_id: uuid() }), 'Regeneration started')
                if (n) { onChanged?.(); onOpen?.(n.id) }
              }}><RefreshCw className="h-4 w-4" />Regenerate</Button>
              <Button size="sm" onClick={useInStudio}>Edit in studio</Button>
              {g.kind === 'image' && g.status === 'completed' && <Button size="sm" onClick={toVideo}><Clapperboard className="h-4 w-4" />Make video</Button>}
              <CopyButton text={g.prompt} label="Copy prompt" />
              {confirmDelete ? (
                <Button size="sm" variant="danger" loading={busy} onClick={async () => {
                  const ok = await run(() => api.del(`/api/generations/${g.id}`).then(() => true), 'Deleted')
                  if (ok) { onChanged?.(); onClose() }
                }}>Confirm delete</Button>
              ) : (
                <Button size="sm" variant="ghost" onClick={() => setConfirmDelete(true)}><Trash2 className="h-4 w-4" />Delete</Button>
              )}
            </div>
            {inputProblem && <p role="alert" data-testid="make-video-blocked" className="rounded-md border border-bad/40 bg-bad/10 p-2.5 text-xs">{inputProblem}</p>}
          </div>

          <div className="space-y-5">
            <div className="space-y-1.5">
              <div className="flex items-center justify-between"><span className="studio-label">Prompt</span></div>
              <p className="whitespace-pre-wrap rounded-md bg-ink p-3 text-sm leading-relaxed">{g.prompt || '(none)'}</p>
              {g.negative_prompt && <p className="text-xs text-mute">Negative: {g.negative_prompt}</p>}
            </div>
            <dl className="divide-y divide-line">
              <Row k="Model" v={g.model} />
              <Row k="Mode" v={g.mode} />
              <Row k="Created" v={formatDate(g.created_at)} />
              <Row k="Took" v={g.duration_seconds ? formatClock(g.duration_seconds) : '-'} />
              <Row k="Task ID" v={<span className="timecode text-xs">{g.crynux_task_id ?? '-'}</span>} />
              <Row k="Job ID" v={<span className="timecode text-xs">{g.id}</span>} />
              {g.media[0] && <Row k="Output" v={`${g.media[0].width ?? '?'}x${g.media[0].height ?? '?'} · ${formatBytes(g.media[0].size_bytes)}`} />}
              {fields.map(([k, v]) => <Row key={k} k={k.replace(/_/g, ' ')} v={String(v)} />)}
            </dl>
            <details className="text-xs">
              <summary className="cursor-pointer text-mute">Submitted payload (media redacted)</summary>
              <pre className="mt-2 max-h-56 overflow-auto rounded bg-ink p-3 timecode">{JSON.stringify(g.submitted, null, 2)}</pre>
            </details>
            <details className="text-xs">
              <summary className="cursor-pointer text-mute">Last Crynux status response</summary>
              <pre className="mt-2 max-h-56 overflow-auto rounded bg-ink p-3 timecode">{JSON.stringify(g.raw_status, null, 2)}</pre>
            </details>

            <div className="space-y-3 border-t border-line pt-4">
              {!expOpen ? (
                <Button size="sm" onClick={() => setExpOpen(true)}><FlaskConical className="h-4 w-4" />Track as experiment</Button>
              ) : (
                <>
                  <span className="flex items-center gap-2 text-sm font-medium"><FlaskConical className="h-4 w-4 text-info" />Experiment notes</span>
                  <Field label="What are you testing?"><Textarea rows={2} value={exp.hypothesis} onChange={(e) => setExp({ ...exp, hypothesis: e.target.value })} /></Field>
                  <Field label="Observations"><Textarea rows={2} value={exp.observations} onChange={(e) => setExp({ ...exp, observations: e.target.value })} /></Field>
                  <div className="grid gap-3 sm:grid-cols-2">
                    <Field label="What worked"><Textarea rows={2} value={exp.worked} onChange={(e) => setExp({ ...exp, worked: e.target.value })} /></Field>
                    <Field label="What failed"><Textarea rows={2} value={exp.failed} onChange={(e) => setExp({ ...exp, failed: e.target.value })} /></Field>
                  </div>
                  <div className="flex gap-2">
                    <Button size="sm" variant="primary" loading={busy} onClick={async () => { await run(() => api.put(`/api/generations/${g.id}/experiment`, exp), 'Experiment saved'); reload(); onChanged?.() }}>Save notes</Button>
                    {g.experiment && <Button size="sm" variant="ghost" onClick={async () => { await run(() => api.del(`/api/generations/${g.id}/experiment`), 'Removed from experiments'); setExpOpen(false); reload(); onChanged?.() }}>Remove</Button>}
                  </div>
                </>
              )}
            </div>
          </div>
        </div>
      )}
    </Modal>
  )
}
