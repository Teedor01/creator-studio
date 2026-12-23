import { useState } from 'react'
import { ArrowLeftRight, BookMarked, Save } from 'lucide-react'
import { Badge, Button, EmptyState, Field, Input, Modal, Select, Spinner, Textarea } from '@/components/ui'
import { useToast } from '@/components/ui/toast'
import { api, errorMessage } from '@/lib/api'
import { useFetch } from '@/lib/hooks'
import { cn } from '@/lib/utils'
import { modelBlockReason } from '@/lib/availability'
import { ErrorNotice } from './ErrorNotice'
import type { Catalog, Kind, PromptItem } from '@/lib/types'
import type { SizePreset } from '@/lib/presets'
import { CopyButton } from './common'

export const CUSTOM = '__custom__'

export function ModelPicker({ kind, catalog, model, onModel, minVram, onMinVram }: { kind: Kind; catalog: Catalog | undefined; model: string; onModel: (m: string) => void; minVram: number | null; onMinVram: (v: number | null) => void }) {
  const models = catalog?.models ?? []
  const entry = models.find((m) => m.id === model)
  const isCustom = !!model && !entry
  const [customMode, setCustomMode] = useState(false)
  const showCustom = customMode || isCustom
  const blocked = model ? modelBlockReason(entry, model) : null
  const tiers = (entry?.variants ?? []).map((v) => v.min_vram).filter((v): v is number => typeof v === 'number')
  return (
    <div className="space-y-3">
      <Field label="Model">
        <Select
          value={showCustom ? CUSTOM : model}
          onChange={(e) => {
            if (e.target.value === CUSTOM) { setCustomMode(true); onModel(''); return }
            setCustomMode(false); onMinVram(null); onModel(e.target.value)
          }}
        >
          {models.length === 0 && !showCustom && <option value="">{catalog ? 'No models available' : 'Loading models...'}</option>}
          {models.map((m) => { const b = modelBlockReason(m, m.id); return <option key={m.id} value={m.id} disabled={!!b} title={b ?? undefined}>{b ? `${m.id} (not available on Crynux)` : m.id}</option> })}
          <option value={CUSTOM}>Other model id...</option>
        </Select>
      </Field>
      {showCustom && (
        <Field label="Custom model id" hint="Use a Hugging Face model id that Crynux has loaded. Capabilities cannot be checked for custom models.">
          <Input value={model} onChange={(e) => onModel(e.target.value)} placeholder="org/model-name" />
        </Field>
      )}
      {blocked && (
        <p role="alert" data-testid="model-unsupported" className="rounded-md border border-bad/40 bg-bad/10 p-2 text-xs text-bad">
          <span className="font-medium">{model} cannot be used.</span> {blocked} Choose another model; the studio will not switch to one for you.
        </p>
      )}
      {catalog && (
        <div className="flex flex-wrap items-center gap-1.5 text-xs">
          <Badge tone={catalog.source === 'live' ? 'ok' : 'accent'} title={catalog.error?.message}>
            {catalog.source === 'live' ? 'Live catalog' : 'Documented list'}
          </Badge>
          {entry?.capabilities.map((c) => <Badge key={c}>{c}</Badge>)}
          {entry && entry.capabilities_source === 'inferred' && <span className="text-mute">modes inferred from model name</span>}
        </div>
      )}
      {catalog?.source === 'documented' && catalog.error && (
        <ErrorNotice tone="warning" title="Could not read the live model catalog. Showing the models named in the Crynux docs instead; they may not be loaded on your project." error={catalog.error} />
      )}
      {tiers.length > 1 && (
        <Field label="GPU tier (minimum VRAM)" hint="Higher tiers can run larger configurations but may queue longer.">
          <Select value={minVram ?? ''} onChange={(e) => onMinVram(e.target.value ? Number(e.target.value) : null)}>
            <option value="">Default ({tiers[0]} GB)</option>
            {tiers.map((t) => <option key={t} value={t}>{t} GB</option>)}
          </Select>
        </Field>
      )}
    </div>
  )
}

export function SizePicker({ presets, width, height, presetId, onChange, step = 16 }: { presets: SizePreset[]; width: number; height: number; presetId: string | null; onChange: (w: number, h: number, preset: string | null) => void; step?: number }) {
  return (
    <div className="space-y-3">
      <div className="flex flex-wrap gap-1.5">
        {presets.map((p) => (
          <button
            key={p.id}
            onClick={() => onChange(p.width, p.height, p.id)}
            className={cn('rounded-md border px-2.5 py-1.5 text-left text-xs transition-colors', presetId === p.id ? 'border-accent bg-accent/10 text-bone' : 'border-line text-mute hover:text-bone')}
          >
            <span className="block font-medium">{p.label}</span>
            <span className="timecode text-[11px] opacity-80">{p.width}x{p.height} · {p.note}</span>
          </button>
        ))}
      </div>
      <div className="flex items-end gap-2">
        <Field label="Width" className="flex-1"><Input type="number" min={64} step={step} value={width} onChange={(e) => onChange(Number(e.target.value) || 0, height, null)} /></Field>
        <Button variant="ghost" size="icon" aria-label="Swap width and height" onClick={() => onChange(height, width, null)}><ArrowLeftRight className="h-4 w-4" /></Button>
        <Field label="Height" className="flex-1"><Input type="number" min={64} step={step} value={height} onChange={(e) => onChange(width, Number(e.target.value) || 0, null)} /></Field>
      </div>
      <p className="text-xs text-mute">Sizes snap to multiples of {step}. Presets pick native sizes; nothing is cropped afterwards.</p>
    </div>
  )
}

export function SeedField({ seed, onChange }: { seed: number | null; onChange: (s: number | null) => void }) {
  return (
    <Field label="Seed" hint="Leave on random to get a new result each time. Fixed seeds repeat a result.">
      <div className="flex gap-2">
        <Input type="number" min={0} value={seed ?? ''} placeholder="Random" onChange={(e) => onChange(e.target.value === '' ? null : Math.max(0, Math.floor(Number(e.target.value))))} />
        <Button size="md" onClick={() => onChange(Math.floor(Math.random() * 2147483647))}>Pick</Button>
        {seed !== null && <Button variant="ghost" onClick={() => onChange(null)}>Random</Button>}
      </div>
    </Field>
  )
}

export function PromptPicker({ open, onClose, kind, onPick }: { open: boolean; onClose: () => void; kind: Kind; onPick: (p: PromptItem) => void }) {
  const [q, setQ] = useState('')
  const { data, loading } = useFetch(() => (open ? api.get<PromptItem[]>(`/api/prompts?kind=${kind}&q=${encodeURIComponent(q)}`) : Promise.resolve(null)), [open, kind, q])
  return (
    <Modal open={open} onClose={onClose} title="Prompt library" size="lg">
      <div className="space-y-3 p-4">
        <Input value={q} onChange={(e) => setQ(e.target.value)} placeholder="Search prompts" autoFocus />
        {loading ? <div className="flex justify-center p-8"><Spinner /></div> : !data?.length ? (
          <EmptyState title="No prompts found">Try another search, or save prompts from the studio.</EmptyState>
        ) : (
          <ul className="divide-y divide-line">
            {data.map((p) => (
              <li key={p.id}>
                <button className="w-full space-y-1 px-1 py-3 text-left hover:bg-raised" onClick={() => { onPick(p); onClose() }}>
                  <div className="flex items-center gap-2"><span className="font-medium">{p.title}</span><Badge>{p.category}</Badge></div>
                  <p className="line-clamp-2 text-sm text-mute">{p.text}</p>
                </button>
              </li>
            ))}
          </ul>
        )}
      </div>
    </Modal>
  )
}

export function PromptEditor({ kind, prompt, onPrompt, negative, onNegative, showNegative, onPromptId, placeholder }: { kind: Kind; prompt: string; onPrompt: (p: string) => void; negative: string; onNegative: (p: string) => void; showNegative: boolean; onPromptId: (id: string | null) => void; placeholder?: string }) {
  const [pickerOpen, setPickerOpen] = useState(false)
  const [saveOpen, setSaveOpen] = useState(false)
  return (
    <div className="space-y-3">
      <div className="space-y-1.5">
        <div className="flex items-center justify-between">
          <span className="studio-label">Prompt</span>
          <div className="flex items-center gap-1">
            <Button size="sm" variant="ghost" onClick={() => setPickerOpen(true)}><BookMarked className="h-4 w-4" />Library</Button>
            <Button size="sm" variant="ghost" disabled={!prompt.trim()} onClick={() => setSaveOpen(true)}><Save className="h-4 w-4" />Save</Button>
            <CopyButton text={prompt} />
          </div>
        </div>
        <Textarea rows={6} value={prompt} onChange={(e) => { onPrompt(e.target.value); onPromptId(null) }} placeholder={placeholder} />
        <div className="text-right text-xs text-mute">{prompt.length} characters</div>
      </div>
      {showNegative && (
        <Field label="Negative prompt (optional)" hint="Things to avoid. Some distilled models ignore or reject this.">
          <Textarea rows={2} value={negative} onChange={(e) => onNegative(e.target.value)} />
        </Field>
      )}
      <PromptPicker open={pickerOpen} onClose={() => setPickerOpen(false)} kind={kind} onPick={(p) => { onPrompt(p.text); if (p.negative_text) onNegative(p.negative_text); onPromptId(p.id) }} />
      <SavePromptDialog open={saveOpen} onClose={() => setSaveOpen(false)} kind={kind} text={prompt} negative={negative} onSaved={onPromptId} />
    </div>
  )
}

function SavePromptDialog({ open, onClose, kind, text, negative, onSaved }: { open: boolean; onClose: () => void; kind: Kind; text: string; negative: string; onSaved: (id: string) => void }) {
  const [title, setTitle] = useState('')
  const [category, setCategory] = useState('Social media content')
  const { data: cats } = useFetch(() => api.get<string[]>('/api/prompts/categories'), [])
  const [busy, setBusy] = useState(false)
  const toast = useToast()
  return (
    <Modal open={open} onClose={onClose} title="Save to prompt library" size="md">
      <div className="space-y-3 p-4">
        <Field label="Title"><Input value={title} onChange={(e) => setTitle(e.target.value)} placeholder="Short name for this prompt" autoFocus /></Field>
        <Field label="Category">
          <Select value={category} onChange={(e) => setCategory(e.target.value)}>{(cats ?? [category]).map((c) => <option key={c}>{c}</option>)}</Select>
        </Field>
        <div className="flex justify-end gap-2">
          <Button variant="ghost" onClick={onClose}>Cancel</Button>
          <Button variant="primary" loading={busy} disabled={!title.trim()} onClick={async () => {
            setBusy(true)
            try {
              const p = await api.post<PromptItem>('/api/prompts', { title: title.trim(), category, kind, text, negative_text: negative.trim() || null })
              onSaved(p.id); toast('Prompt saved'); setTitle(''); onClose()
            } catch (e) { toast(errorMessage(e), 'error') } finally { setBusy(false) }
          }}>Save prompt</Button>
        </div>
      </div>
    </Modal>
  )
}
