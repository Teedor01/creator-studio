import { useRef, useState } from 'react'
import { ImageOff, Images, Upload, X } from 'lucide-react'
import { Button, EmptyState, Modal, Spinner } from '@/components/ui'
import { useToast } from '@/components/ui/toast'
import { api, errorMessage } from '@/lib/api'
import { useFetch } from '@/lib/hooks'
import { MAX_IMAGE_BYTES, describeBytes, imageTooLargeMessage, maxImageBytesText } from '@/lib/limits'
import { readHead, sniffKind } from '@/lib/sniff'
import { cn } from '@/lib/utils'
import type { Asset, ListResponse, UploadInfo } from '@/lib/types'

type Accept = 'image' | 'video' | 'audio' | 'any'
const ACCEPT_ATTR: Record<Accept, string> = {
  image: 'image/png,image/jpeg,image/webp',
  video: 'video/mp4,video/webm,video/quicktime',
  audio: 'audio/wav,audio/mpeg,audio/ogg,audio/flac,audio/mp4',
  any: 'image/png,image/jpeg,image/webp,video/mp4,video/webm,audio/wav,audio/mpeg,audio/ogg,audio/flac',
}
const NEEDS: Record<'image' | 'video' | 'audio', string> = { image: 'an image', video: 'a video', audio: 'an audio file' }

/** A preview URL for a file that stays in the browser. If one cannot be made, the file is simply shown without a preview. */
function previewUrl(file: Blob): string {
  try {
    return URL.createObjectURL(file)
  } catch {
    return ''
  }
}

export function toAsset(u: UploadInfo): Asset {
  return { kind: u.kind, url: u.url, name: u.filename, width: u.width, height: u.height, size: u.size_bytes, ref: { upload_id: u.id } }
}

/** Assets that were rejected. A studio must not allow Generate while any relevant one is attached. */
export const invalidAssets = (assets: (Asset | null | undefined)[]): Asset[] => assets.filter((a): a is Asset => !!a?.invalid)

export function AssetPreview({ asset, className }: { asset: Asset; className?: string }) {
  const [broken, setBroken] = useState(false)
  if (asset.kind === 'image') {
    if (broken || !asset.url) return <div className={cn('flex h-full w-full flex-col items-center justify-center gap-1 bg-raised p-2 text-center text-[11px] text-mute', className)}><ImageOff className="h-4 w-4" />No preview</div>
    return <img src={asset.url} alt={asset.name ?? 'Reference'} onError={() => setBroken(true)} className={cn('h-full w-full object-cover', className)} />
  }
  if (asset.kind === 'video') return <video src={asset.url} muted playsInline controls className={cn('h-full w-full object-cover', className)} />
  return <audio src={asset.url} controls className="w-full" />
}

/** The reason a file was rejected, shown right beside it, with a one-click way to remove it. */
export function InvalidNote({ asset, onRemove }: { asset: Asset; onRemove: () => void }) {
  return (
    <div role="alert" data-testid="upload-error" className="space-y-2 rounded-md border border-bad/40 bg-bad/10 p-2.5 text-xs">
      <p className="whitespace-pre-wrap break-words">{asset.name && <strong>{asset.name}: </strong>}{asset.invalid}</p>
      <Button size="sm" variant="secondary" onClick={onRemove}><X className="h-3.5 w-3.5" />Remove and choose another</Button>
    </div>
  )
}

export function CreationPicker({ open, onClose, onPick }: { open: boolean; onClose: () => void; onPick: (a: Asset) => void }) {
  const { data, loading } = useFetch(() => (open ? api.get<ListResponse>('/api/generations?kind=image&status=successful&limit=60') : Promise.resolve(null)), [open])
  const tiles = (data?.items ?? []).flatMap((g) => g.media.map((m) => ({ g, m })))
  const usable = tiles.filter(({ m }) => m.size_bytes <= MAX_IMAGE_BYTES).length
  return (
    <Modal open={open} onClose={onClose} title="Pick from your creations" size="xl">
      <div className="space-y-3 p-4">
        <p className="rounded-md border border-line bg-ink p-3 text-xs text-mute" data-testid="picker-limit-note">
          Crynux accepts image inputs of at most {maxImageBytesText()}. Larger images are shown dimmed and cannot be used. The studio never resizes or compresses images for you.
          {tiles.length > 0 && usable === 0 && ' None of your creations is small enough to use as an input.'}
        </p>
        {loading ? (
          <div className="flex justify-center p-12"><Spinner /></div>
        ) : tiles.length === 0 ? (
          <EmptyState title="No finished images yet">Generate an image in Image Studio and it will show up here.</EmptyState>
        ) : (
          <div className="grid grid-cols-2 gap-3 sm:grid-cols-3 lg:grid-cols-5">
            {tiles.map(({ g, m }) => {
              const tooBig = m.size_bytes > MAX_IMAGE_BYTES
              return (
                <button
                  key={`${g.id}-${m.index}`}
                  disabled={tooBig}
                  title={tooBig ? imageTooLargeMessage(m.size_bytes) : undefined}
                  aria-label={tooBig ? `Too large: ${describeBytes(m.size_bytes)}` : 'Use this image'}
                  className={cn('relative aspect-square overflow-hidden rounded-md border border-line', tooBig ? 'cursor-not-allowed opacity-40' : 'hover:border-accent')}
                  onClick={() => {
                    onPick({ kind: 'image', url: m.url, name: g.prompt.slice(0, 40), width: m.width, height: m.height, size: m.size_bytes, ref: { generation_id: g.id, index: m.index } })
                    onClose()
                  }}
                >
                  <img src={m.url} alt={g.prompt.slice(0, 60)} loading="lazy" className="h-full w-full object-cover" />
                  {tooBig && <span className="absolute inset-x-0 bottom-0 bg-ink/90 px-1 py-0.5 text-[10px] text-bad">{describeBytes(m.size_bytes)}</span>}
                </button>
              )
            })}
          </div>
        )}
      </div>
    </Modal>
  )
}

interface DropzoneProps {
  accept: Accept
  value: Asset | null
  onChange: (a: Asset | null) => void
  label: string
  hint?: string
  fromCreations?: boolean
  /** Clear after each selection, for "add another" lists. */
  adder?: boolean
  compact?: boolean
}

export function Dropzone({ accept, value, onChange, label, hint, fromCreations, adder, compact }: DropzoneProps) {
  const inputRef = useRef<HTMLInputElement>(null)
  const [over, setOver] = useState(false)
  const [busy, setBusy] = useState(false)
  const [picker, setPicker] = useState(false)
  const toast = useToast()

  async function handle(file?: File | null) {
    if (!file) return
    setBusy(true)
    try {
      // 1. Look at the real bytes, not the name or the declared type.
      const sniffed = sniffKind(await readHead(file).catch(() => new Uint8Array()))
      const reject = (message: string) =>
        onChange({ kind: sniffed ?? (accept === 'any' ? 'image' : accept), url: previewUrl(file), name: file.name, size: file.size, ref: {}, invalid: message })

      if (accept !== 'any' && sniffed && sniffed !== accept) {
        return reject(`That is ${sniffed === 'image' ? 'an' : 'a'} ${sniffed} file. This slot needs ${NEEDS[accept]}.`)
      }
      // 2. Images over the limit never leave the browser: no upload, no request to Crynux.
      if ((accept === 'image' || sniffed === 'image') && file.size > MAX_IMAGE_BYTES) {
        return reject(sniffed === 'image' ? imageTooLargeMessage(file.size) : `${imageTooLargeMessage(file.size, 'This file')} It also does not look like a PNG, JPEG or WebP image.`)
      }
      // 3. Everything else is stored by the backend, which checks again independently.
      let up: UploadInfo
      try {
        up = await api.upload<UploadInfo>(file)
      } catch (e) {
        return reject(errorMessage(e))
      }
      if (accept !== 'any' && up.kind !== accept) {
        void api.del(`/api/uploads/${up.id}`).catch(() => {})
        return reject(`That is ${up.kind === 'image' ? 'an' : 'a'} ${up.kind} file. This slot needs ${NEEDS[accept]}.`)
      }
      onChange(toAsset(up))
    } catch (e) {
      toast(errorMessage(e), 'error')
    } finally {
      setBusy(false)
      if (inputRef.current) inputRef.current.value = ''
    }
  }

  if (value && !adder) {
    return (
      <div className="space-y-1.5">
        <span className="studio-label block">{label}</span>
        <div className={cn('relative overflow-hidden rounded-md border bg-raised', value.invalid ? 'border-bad' : 'border-line')}>
          <div className={cn(value.kind === 'audio' ? 'p-3' : compact ? 'h-32' : 'h-44', value.invalid && 'opacity-70')}>
            <AssetPreview asset={value} />
          </div>
          <Button size="icon" variant="secondary" className="absolute right-2 top-2 h-7 w-7" onClick={() => onChange(null)} aria-label={`Remove ${label}`}>
            <X className="h-4 w-4" />
          </Button>
        </div>
        {value.invalid && <InvalidNote asset={value} onRemove={() => onChange(null)} />}
      </div>
    )
  }

  const imageSlot = accept === 'image' || accept === 'any'
  return (
    <div className="space-y-1.5">
      <span className="studio-label block">{label}</span>
      <div
        onDragOver={(e) => { e.preventDefault(); setOver(true) }}
        onDragLeave={() => setOver(false)}
        onDrop={(e) => { e.preventDefault(); setOver(false); void handle(e.dataTransfer.files?.[0]) }}
        className={cn('rounded-md border border-dashed border-line px-3 text-center transition-colors', compact ? 'py-3' : 'py-5', over && 'border-accent bg-accent/5')}
      >
        <input ref={inputRef} type="file" accept={ACCEPT_ATTR[accept]} className="hidden" onChange={(e) => void handle(e.target.files?.[0])} />
        {busy ? (
          <div className="flex justify-center py-1"><Spinner /></div>
        ) : (
          <div className="flex flex-col items-center gap-2">
            <p className="text-xs text-mute">{hint ?? 'Drop a file here'}</p>
            <div className="flex flex-wrap justify-center gap-2">
              <Button size="sm" onClick={() => inputRef.current?.click()}><Upload className="h-4 w-4" />Upload</Button>
              {fromCreations && <Button size="sm" onClick={() => setPicker(true)}><Images className="h-4 w-4" />From creations</Button>}
            </div>
            {imageSlot && <p className="text-[11px] text-mute/80">Images: {maxImageBytesText()} at most</p>}
          </div>
        )}
      </div>
      {fromCreations && <CreationPicker open={picker} onClose={() => setPicker(false)} onPick={onChange} />}
    </div>
  )
}

/** A list of assets with an add slot, used for image references and similar multi-file inputs. */
export function AssetList({ items, onChange, accept, max, label, hint, fromCreations }: { items: Asset[]; onChange: (a: Asset[]) => void; accept: Accept; max: number; label: string; hint?: string; fromCreations?: boolean }) {
  const remove = (i: number) => onChange(items.filter((_, j) => j !== i))
  return (
    <div className="space-y-2">
      {items.length > 0 && (
        <div className="grid grid-cols-3 gap-2">
          {items.map((a, i) => (
            <div key={i} className={cn('relative aspect-square overflow-hidden rounded-md border bg-raised', a.invalid ? 'border-bad' : 'border-line')}>
              <div className={cn('h-full w-full', a.invalid && 'opacity-60')}><AssetPreview asset={a} /></div>
              <Button size="icon" variant="secondary" className="absolute right-1 top-1 h-6 w-6" onClick={() => remove(i)} aria-label="Remove">
                <X className="h-3 w-3" />
              </Button>
            </div>
          ))}
        </div>
      )}
      {items.map((a, i) => a.invalid && <InvalidNote key={`n${i}`} asset={a} onRemove={() => remove(i)} />)}
      {items.length < max && (
        <Dropzone adder compact accept={accept} value={null} label={label} hint={hint} fromCreations={fromCreations} onChange={(a) => a && onChange([...items, a])} />
      )}
    </div>
  )
}
