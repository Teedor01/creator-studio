import { useEffect, useRef, useState } from 'react'
import { useLocation } from 'react-router-dom'
import { Sparkles } from 'lucide-react'
import { Button, EmptyState, Field } from '@/components/ui'
import { useToast } from '@/components/ui/toast'
import { AssetList, invalidAssets } from '@/components/Dropzone'
import { isUsable, modelBlockReason } from '@/lib/availability'
import { ErrorNotice } from '@/components/ErrorNotice'
import { JobPanel } from '@/components/JobPanel'
import { CreationDialog } from '@/components/CreationDialog'
import { ModelPicker, PromptEditor, SeedField, SizePicker } from '@/components/pickers'
import { NumField, Section } from '@/components/common'
import { ApiError, api, toErrorInfo } from '@/lib/api'
import { maxImageBytesText } from '@/lib/limits'
import { useJobParam, useModels } from '@/lib/hooks'
import { IMAGE_PRESETS } from '@/lib/presets'
import { snap, sizeProblem, uuid } from '@/lib/utils'
import type { Asset, ErrorInfo, Generation, StudioSeed } from '@/lib/types'

export default function ImageStudio() {
  const { data: models, error: modelsError, reload: reloadModels } = useModels()
  const catalog = models?.image
  const loc = useLocation()
  const seedState = (loc.state ?? null) as StudioSeed | null
  const toast = useToast()

  const [prompt, setPrompt] = useState('')
  const [negative, setNegative] = useState('')
  const [model, setModel] = useState('')
  const [minVram, setMinVram] = useState<number | null>(null)
  const [width, setWidth] = useState(1024)
  const [height, setHeight] = useState(1024)
  const [presetId, setPresetId] = useState<string | null>('square')
  const [count, setCount] = useState(1)
  const [seed, setSeed] = useState<number | null>(null)
  const [steps, setSteps] = useState<number | null>(null)
  const [guidance, setGuidance] = useState<number | null>(null)
  const [strength, setStrength] = useState<number | null>(null)
  const [refs, setRefs] = useState<Asset[]>([])
  const [promptId, setPromptId] = useState<string | null>(null)
  const [genId, setGenId] = useJobParam()
  const [detailId, setDetailId] = useState<string | null>(null)
  const [submitting, setSubmitting] = useState(false)
  const [submitError, setSubmitError] = useState<ErrorInfo | null>(null)
  const pending = useRef<string | null>(null)
  const resultRef = useRef<HTMLDivElement>(null)

  const [restored, setRestored] = useState<StudioSeed | null>(null)
  const activeSeed = seedState ?? restored
  useEffect(() => {
    const sd = activeSeed
    if (!sd) return
    if (sd.prompt !== undefined) setPrompt(sd.prompt)
    if (sd.negative_prompt) setNegative(sd.negative_prompt)
    if (sd.prompt_id) setPromptId(sd.prompt_id)
    if (sd.model) setModel(sd.model)
    const r = sd.request
    if (r) {
      if (r.width && r.height) { setWidth(r.width); setHeight(r.height); setPresetId(r.social_preset ?? null) }
      if (r.steps) setSteps(r.steps)
      if (r.guidance_scale != null) setGuidance(r.guidance_scale)
      if (r.num_images) setCount(r.num_images)
    }
    if (sd.preset) {
      const p = IMAGE_PRESETS.find((x) => x.id === sd.preset)
      if (p) { setWidth(p.width); setHeight(p.height); setPresetId(p.id) }
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [activeSeed])

  // After a browser refresh the running job is still in the URL; bring its form settings back too.
  useEffect(() => {
    if (!genId || seedState) return
    api.get<Generation>(`/api/generations/${genId}`)
      .then((g) => setRestored({ prompt: g.prompt, negative_prompt: g.negative_prompt, model: g.model, request: g.params?.request, prompt_id: g.prompt_id ?? undefined, mode: g.mode }))
      .catch(() => {})
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [])


  // Pick a default model once the catalog arrives.
  useEffect(() => {
    if (model || !catalog || seedState?.model) return
    const saved = models?.settings.image_model
    const usable = catalog.models.filter(isUsable)           // a model Crynux cannot run is never preselected
    setModel(usable.find((m) => m.id === saved)?.id ?? usable[0]?.id ?? '')
  }, [catalog, models, model, seedState])

  const entry = catalog?.models.find((m) => m.id === model)
  const experimental = !!models?.settings.experimental_modes
  const unknown = !entry
  const blocked = model ? modelBlockReason(entry, model) : null
  const canRefs = unknown || experimental || !!entry?.capabilities.some((c) => c === 'edit' || c === 'img2img')
  const showStrength = refs.length > 0 && (unknown || experimental || !!entry?.capabilities.includes('img2img'))
  const showNegative = entry ? entry.negative_prompt : true
  const placeholderSteps = entry?.task_defaults?.steps ?? 20

  const invalid = invalidAssets(refs)

  async function generate() {
    if (invalid.length) return toast('Remove the rejected image before generating.', 'error')
    if (!prompt.trim()) return toast('Write a prompt first.', 'error')
    if (!model.trim()) return toast('Choose a model first.', 'error')
    if (blocked) return toast(`${model.trim()} cannot be used on Crynux. Choose another model.`, 'error')
    const bad = sizeProblem('Width', width, 64, 3840, 'images') ?? sizeProblem('Height', height, 64, 3840, 'images')
    if (bad) {
      setSubmitError({ message: bad, category: 'validation_error', code: 'invalid_size', hint: 'Enter a size within the allowed range, then press Try again.' })
      return
    }
    setSubmitError(null)
    setSubmitting(true)
    pending.current ??= uuid()
    try {
      const g = await api.post<Generation>('/api/generations/images', {
        client_request_id: pending.current,
        prompt: prompt.trim(), negative_prompt: showNegative && negative.trim() ? negative.trim() : null,
        model: model.trim(), min_vram: minVram, width: snap(width), height: snap(height), steps, seed,
        num_images: count, guidance_scale: guidance, strength: showStrength ? strength : null,
        references: refs.filter((r) => !r.invalid).map((r) => r.ref), prompt_id: promptId, social_preset: presetId,
      })
      pending.current = null
      setGenId(g.id)
      window.setTimeout(() => resultRef.current?.scrollIntoView({ behavior: 'smooth', block: 'start' }), 50)
    } catch (e) {
      if (e instanceof ApiError && e.status > 0) pending.current = null
      setSubmitError(toErrorInfo(e))
    } finally {
      setSubmitting(false)
    }
  }

  return (
    <div className="mx-auto max-w-[1400px]">
      <h1 className="mb-6 text-2xl font-semibold">Image Studio</h1>
      <div className="grid gap-6 lg:grid-cols-[minmax(340px,440px)_minmax(0,1fr)]">
        <div className="space-y-4">
          <Section title="Prompt">
            <PromptEditor kind="image" prompt={prompt} onPrompt={setPrompt} negative={negative} onNegative={setNegative} showNegative={showNegative} onPromptId={setPromptId} placeholder="Describe the image: subject, setting, lighting, lens, style." />
          </Section>
          <Section title="Model">
            {modelsError && !models && <ErrorNotice error={modelsError} title="Could not load the model list" onRetry={reloadModels} />}
            <ModelPicker kind="image" catalog={catalog} model={model} onModel={setModel} minVram={minVram} onMinVram={setMinVram} />
          </Section>
          <Section title="Size" hint="Pick a social format or set your own.">
            <SizePicker presets={IMAGE_PRESETS} width={width} height={height} presetId={presetId} onChange={(w, h, p) => { setWidth(w); setHeight(h); setPresetId(p) }} />
            <Field label={`Number of images: ${count}`}>
              <input type="range" min={1} max={4} value={count} onChange={(e) => setCount(Number(e.target.value))} className="w-full accent-[#e9a93a]" />
            </Field>
          </Section>
          <Section title="Reference images" hint={canRefs ? `Optional. Used to edit or restyle an image. Each image must be ${maxImageBytesText()} or smaller. Larger images are rejected, never resized.` : 'The selected model does not list image editing. Turn on experimental modes in Settings to try anyway.'}>
            {canRefs ? (
              <AssetList items={refs} onChange={setRefs} accept="image" max={4} label="Add a reference image" hint="Drop an image here" fromCreations />
            ) : (
              <p className="text-xs text-mute">Not available for this model.</p>
            )}
            {showStrength && <NumField label="Strength (0 to 1)" value={strength} onChange={setStrength} min={0} max={1} step={0.05} hint="Only for classic image-to-image models. Leave empty for edit models." />}
          </Section>
          <details className="rounded-lg border border-line bg-panel p-4">
            <summary className="cursor-pointer text-sm font-semibold">Advanced settings</summary>
            <div className="mt-4 space-y-4">
              <SeedField seed={seed} onChange={setSeed} />
              <div className="grid grid-cols-2 gap-3">
                <NumField label="Steps" value={steps} onChange={setSteps} min={1} max={100} placeholder={`Model default (${placeholderSteps})`} />
                <NumField label="Guidance scale" value={guidance} onChange={setGuidance} min={0} step={0.5} placeholder="Model default" />
              </div>
            </div>
          </details>
          <Button variant="primary" size="lg" className="w-full" loading={submitting} disabled={!models || invalid.length > 0 || !!blocked} onClick={generate}><Sparkles className="h-5 w-5" />Generate {count > 1 ? `${count} images` : 'image'}</Button>
          {invalid.length > 0 && <p role="status" data-testid="generate-blocked" className="text-xs text-bad">Generate is disabled because a reference image was rejected. Remove it (or choose a smaller one) to continue.</p>}
          {submitError && <ErrorNotice error={submitError} title="Image generation could not be submitted" onRetry={generate} />}
        </div>

        <div ref={resultRef} className="min-w-0 scroll-mt-4 lg:sticky lg:top-6 lg:self-start">
          <div className="min-h-[75vh] rounded-lg border border-line bg-panel p-4 sm:p-5 lg:min-h-0">
            {genId ? (
              <JobPanel id={genId} onRegenerated={setGenId} onDetails={setDetailId} />
            ) : (
              <EmptyState title="Your images appear here">Write a prompt, choose a size and press Generate. Progress and results show in this panel, and everything is saved to My Creations.</EmptyState>
            )}
          </div>
        </div>
      </div>
      <CreationDialog id={detailId} onClose={() => setDetailId(null)} onOpen={(id) => { setDetailId(null); setGenId(id) }} />
    </div>
  )
}
