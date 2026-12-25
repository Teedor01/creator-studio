import { useEffect, useRef, useState } from 'react'
import { useLocation } from 'react-router-dom'
import { Sparkles, X } from 'lucide-react'
import { Badge, Button, EmptyState, Field, Input, Select, Textarea } from '@/components/ui'
import { useToast } from '@/components/ui/toast'
import { AssetList, AssetPreview, Dropzone, InvalidNote, invalidAssets } from '@/components/Dropzone'
import { isUsable, modelBlockReason } from '@/lib/availability'
import { ErrorNotice } from '@/components/ErrorNotice'
import { JobPanel } from '@/components/JobPanel'
import { CreationDialog } from '@/components/CreationDialog'
import { ModelPicker, PromptEditor, SeedField, SizePicker } from '@/components/pickers'
import { NumField, Section } from '@/components/common'
import { ApiError, api, toErrorInfo } from '@/lib/api'
import { maxImageBytesText } from '@/lib/limits'
import { useJobParam, useModels } from '@/lib/hooks'
import { CAMERA_CHIPS, VIDEO_MODES, VIDEO_PRESETS, type VideoMode } from '@/lib/presets'
import { cn, framesFor, sizeProblem, snap, uuid } from '@/lib/utils'
import type { Asset, ErrorInfo, Generation, StudioSeed } from '@/lib/types'

interface KeyframeRow { asset: Asset; frame: number; strength: number | null }

export default function VideoStudio() {
  const { data: models, error: modelsError, reload: reloadModels } = useModels()
  const catalog = models?.video
  const loc = useLocation()
  const seedState = (loc.state ?? null) as StudioSeed | null
  const toast = useToast()

  const [mode, setMode] = useState<VideoMode>(seedState?.image ? 'i2v' : 't2v')
  const [prompt, setPrompt] = useState('')
  const [negative, setNegative] = useState('')
  const [model, setModel] = useState('')
  const [minVram, setMinVram] = useState<number | null>(null)
  const [width, setWidth] = useState(832)
  const [height, setHeight] = useState(480)
  const [presetId, setPresetId] = useState<string | null>('x-landscape')
  const [duration, setDuration] = useState(3)
  const [fps, setFps] = useState<number | null>(null)
  const [numFrames, setNumFrames] = useState<number | null>(null)
  const [steps, setSteps] = useState<number | null>(null)
  const [guidance, setGuidance] = useState<number | null>(null)
  const [seed, setSeed] = useState<number | null>(null)
  const [strength, setStrength] = useState<number | null>(null)
  const [conditioning, setConditioning] = useState<number | null>(null)
  const [pipelineArgs, setPipelineArgs] = useState('')
  const [lorasText, setLorasText] = useState('')
  const [queueTimeout, setQueueTimeout] = useState<number | null>(null)
  const [promptId, setPromptId] = useState<string | null>(null)

  const [image, setImage] = useState<Asset | null>(seedState?.image ?? null)
  const [lastImage, setLastImage] = useState<Asset | null>(null)
  const [matchAspect, setMatchAspect] = useState(true)
  const [keyframes, setKeyframes] = useState<KeyframeRow[]>([])
  const [refs, setRefs] = useState<Asset[]>([])
  const [video, setVideo] = useState<Asset | null>(null)
  const [maskVideo, setMaskVideo] = useState<Asset | null>(null)
  const [audio, setAudio] = useState<Asset | null>(null)
  const [animMode, setAnimMode] = useState<'animate' | 'replace'>('animate')
  const [pose, setPose] = useState<Asset | null>(null)
  const [face, setFace] = useState<Asset | null>(null)
  const [background, setBackground] = useState<Asset | null>(null)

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
    if (sd.mode && VIDEO_MODES.some((m) => m.id === sd.mode)) setMode(sd.mode as VideoMode)
    if (sd.prompt !== undefined) setPrompt(sd.prompt)
    if (sd.negative_prompt) setNegative(sd.negative_prompt)
    if (sd.prompt_id) setPromptId(sd.prompt_id)
    if (sd.model) setModel(sd.model)
    const r = sd.request
    if (r) {
      if (r.width && r.height) { setWidth(r.width); setHeight(r.height); setPresetId(r.social_preset ?? null) }
      if (r.duration_seconds) setDuration(r.duration_seconds)
      if (r.fps) setFps(r.fps)
      if (r.steps) setSteps(r.steps)
      if (r.guidance_scale != null) setGuidance(r.guidance_scale)
    }
    if (sd.preset) {
      const p = VIDEO_PRESETS.find((x) => x.id === sd.preset)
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


  const experimental = !!models?.settings.experimental_modes
  const entry = catalog?.models.find((m) => m.id === model)
  const unknownModel = !entry
  const blocked = model ? modelBlockReason(entry, model) : null
  const supports = (m: VideoMode, e = entry) => experimental || !e || e.capabilities.includes(m)

  useEffect(() => {
    if (model || !catalog || seedState?.model) return
    const saved = models?.settings.video_model
    const usable = catalog.models.filter(isUsable)           // a model Crynux cannot run is never preselected
    const byMode = usable.find((m) => m.capabilities.includes(mode))
    setModel(usable.find((m) => m.id === saved)?.id ?? byMode?.id ?? usable[0]?.id ?? '')
  }, [catalog, models, model, seedState, mode])

  function chooseMode(m: VideoMode) {
    setMode(m)
    if (!experimental && entry && !entry.capabilities.includes(m)) {
      const better = catalog?.models.find((x) => x.capabilities.includes(m))
      if (better) { setModel(better.id); setMinVram(null); toast(`Switched to ${better.id}, which supports this mode.`) }
    }
  }

  function chooseImage(a: Asset | null) {
    setImage(a)
    if (a && !a.invalid && a.width && a.height && matchAspect) {
      const long = Math.max(width, height)
      const ratio = a.width / a.height
      const w = ratio >= 1 ? long : long * ratio
      const h = ratio >= 1 ? long / ratio : long
      setWidth(snap(w)); setHeight(snap(h)); setPresetId(null)
    }
  }

  const relevant: Record<VideoMode, (Asset | null)[]> = {
    t2v: [], i2v: [image], flf2v: [image, lastImage], keyframes: keyframes.map((k) => k.asset), r2v: refs,
    v2v: [video, maskVideo], animate: [image, pose, face, ...(animMode === 'replace' ? [background, maskVideo] : [])], a2v: [image, audio],
  }
  const invalid = invalidAssets(relevant[mode])

  const defaultFps = entry?.task_defaults?.fps ?? 16
  const effFps = fps ?? defaultFps
  const frames = numFrames ?? framesFor(duration, effFps)
  const actualSeconds = frames / effFps
  const modeInfo = VIDEO_MODES.find((m) => m.id === mode)!

  function parseJson<T>(text: string, label: string): T | null | undefined {
    if (!text.trim()) return null
    try { return JSON.parse(text) as T } catch { toast(`${label} is not valid JSON.`, 'error'); return undefined }
  }

  async function generate() {
    if (invalid.length) return toast('Remove the rejected file before generating.', 'error')
    const need = (ok: unknown, msg: string) => { if (!ok) { toast(msg, 'error'); return false } return true }
    if (!need(model.trim(), 'Choose a model first.')) return
    if (!need(!blocked, `${model.trim()} cannot be used on Crynux. Choose another model.`)) return
    const hasMedia = image || video || keyframes.length || refs.length || pose || face
    if (!need(prompt.trim() || hasMedia, 'Write a prompt or add a reference file.')) return
    if (mode === 'i2v' && !need(image, 'Add a source image.')) return
    if (mode === 'flf2v' && !need(image && lastImage, 'Add both the first and last frame.')) return
    if (mode === 'keyframes' && !need(keyframes.length, 'Add at least one keyframe.')) return
    if (mode === 'r2v' && !need(refs.some((r) => r.kind !== 'audio'), 'Add at least one image or video reference.')) return
    if (mode === 'v2v' && !need(video, 'Add the video to edit.')) return
    if (mode === 'a2v' && !need(image && audio, 'Add an image and an audio file.')) return
    if (mode === 'animate') {
      if (animMode === 'animate' && !need(image || pose || face, 'Add a character image or a pose or face video.')) return
      if (animMode === 'replace' && !need(background && maskVideo, 'Replacement needs a background video and a mask video.')) return
    }
    const pa = parseJson<Record<string, unknown>>(pipelineArgs, 'Pipeline arguments')
    const loras = parseJson<unknown[]>(lorasText, 'LoRAs')
    if (pa === undefined || loras === undefined) return

    const body: Record<string, unknown> = {
      client_request_id: (pending.current ??= uuid()),
      prompt: prompt.trim(), negative_prompt: negative.trim() || null,
      model: model.trim(), min_vram: minVram, width: snap(width), height: snap(height),
      duration_seconds: numFrames ? null : duration, num_frames: numFrames, fps, steps, seed, guidance_scale: guidance,
      pipeline_args: pa, loras, queue_timeout: queueTimeout, prompt_id: promptId, social_preset: presetId,
    }
    if (['i2v', 'flf2v', 'a2v'].includes(mode) || (mode === 'animate' && image)) body.image = image!.ref
    if (mode === 'flf2v') body.last_image = lastImage!.ref
    if (mode === 'keyframes') body.keyframes = keyframes.map((k) => ({ image: k.asset.ref, frame_index: k.frame, strength: k.strength }))
    if (mode === 'r2v') body.references = refs.map((a) => ({ type: a.kind, media: a.ref }))
    if (mode === 'v2v') { body.video = video!.ref; if (maskVideo) body.mask_video = maskVideo.ref; body.strength = strength; body.conditioning_scale = conditioning }
    if (mode === 'a2v') body.audio = audio!.ref
    if (mode === 'animate') {
      body.animate = { mode: animMode, pose_video: pose?.ref ?? null, face_video: face?.ref ?? null, background_video: animMode === 'replace' ? background?.ref ?? null : null }
      if (animMode === 'replace' && maskVideo) body.mask_video = maskVideo.ref
    }

    const bad = sizeProblem('Width', width, 64, 4096, 'video') ?? sizeProblem('Height', height, 64, 4096, 'video')
    if (bad) {
      setSubmitError({ message: bad, category: 'validation_error', code: 'invalid_size', hint: 'Enter a size within the allowed range, then press Try again.' })
      return
    }
    setSubmitError(null)
    setSubmitting(true)
    try {
      const g = await api.post<Generation>('/api/generations/videos', body)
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
      <h1 className="mb-4 text-2xl font-semibold">Video Studio</h1>
      <div role="tablist" aria-label="Video mode" className="mb-6 flex gap-1.5 overflow-x-auto pb-1">
        {VIDEO_MODES.map(({ id, label, icon: Icon }) => {
          const ok = supports(id)
          return (
            <button
              key={id} role="tab" aria-selected={mode === id} onClick={() => chooseMode(id)}
              title={ok ? undefined : 'The selected model does not list this mode. Pick another model or enable experimental modes in Settings.'}
              className={cn('flex shrink-0 items-center gap-2 rounded-md border px-3 py-2 text-sm transition-colors', mode === id ? 'border-accent bg-accent/10 text-bone' : 'border-line text-mute hover:text-bone', !ok && mode !== id && 'opacity-45')}
            >
              <Icon className="h-4 w-4" />{label}
            </button>
          )
        })}
      </div>

      <div className="grid gap-6 lg:grid-cols-[minmax(340px,440px)_minmax(0,1fr)]">
        <div className="space-y-4">
          <p className="text-sm text-mute">{modeInfo.hint}</p>
          {!supports(mode) && !unknownModel && (
            <p className="rounded-md border border-accent/30 bg-accent/5 p-3 text-xs">{model} does not list the "{modeInfo.label}" mode. It may fail on Crynux. Choose a model that supports it.</p>
          )}

          <Section title="Inputs" hint={mode === 't2v' ? 'No files needed for text to video.' : `Images must be ${maxImageBytesText()} or smaller. Larger images are rejected, never resized.`}>
            {mode === 'i2v' && (
              <>
                <Dropzone accept="image" value={image} onChange={chooseImage} label="Source image" hint="Drop an image to animate" fromCreations />
                <label className="flex items-center gap-2 text-xs text-mute"><input type="checkbox" checked={matchAspect} onChange={(e) => setMatchAspect(e.target.checked)} />Match the video shape to the image</label>
              </>
            )}
            {mode === 'flf2v' && (
              <div className="grid grid-cols-2 gap-3">
                <Dropzone compact accept="image" value={image} onChange={chooseImage} label="First frame" fromCreations />
                <Dropzone compact accept="image" value={lastImage} onChange={setLastImage} label="Last frame" fromCreations />
              </div>
            )}
            {mode === 'keyframes' && (
              <div className="space-y-3">
                {keyframes.map((k, i) => (
                  <div key={i} className="space-y-2">
                  <div className={`flex items-center gap-3 rounded-md border p-2 ${k.asset.invalid ? 'border-bad' : 'border-line'}`}>
                    <div className="h-16 w-16 shrink-0 overflow-hidden rounded bg-raised"><AssetPreview asset={k.asset} /></div>
                    <div className="grid flex-1 grid-cols-2 gap-2">
                      <NumField label="Frame (-1 = last)" value={k.frame} min={-1} onChange={(v) => setKeyframes(keyframes.map((x, j) => (j === i ? { ...x, frame: v ?? 0 } : x)))} />
                      <NumField label="Strength 0-1" value={k.strength} min={0} max={1} step={0.1} placeholder="Default" onChange={(v) => setKeyframes(keyframes.map((x, j) => (j === i ? { ...x, strength: v } : x)))} />
                    </div>
                    <Button size="icon" variant="ghost" aria-label="Remove keyframe" onClick={() => setKeyframes(keyframes.filter((_, j) => j !== i))}><X className="h-4 w-4" /></Button>
                  </div>
                  {k.asset.invalid && <InvalidNote asset={k.asset} onRemove={() => setKeyframes(keyframes.filter((_, j) => j !== i))} />}
                  </div>
                ))}
                <Dropzone adder compact accept="image" value={null} label="Add keyframe image" fromCreations onChange={(a) => a && setKeyframes([...keyframes, { asset: a, frame: keyframes.length === 0 ? 0 : -1, strength: null }])} />
              </div>
            )}
            {mode === 'r2v' && <AssetList items={refs} onChange={setRefs} accept="any" max={8} label="Add a reference" hint="Image, video or audio" fromCreations />}
            {mode === 'v2v' && (
              <>
                <Dropzone accept="video" value={video} onChange={setVideo} label="Video to edit" hint="Drop an MP4 or WebM" />
                <Dropzone compact accept="video" value={maskVideo} onChange={setMaskVideo} label="Mask video (optional)" hint="Marks the region to change" />
                <div className="grid grid-cols-2 gap-3">
                  <NumField label="Strength (0-1)" value={strength} onChange={setStrength} min={0} max={1} step={0.05} placeholder="Model default" />
                  <NumField label="Conditioning scale" value={conditioning} onChange={setConditioning} min={0} max={2} step={0.1} placeholder="Model default" />
                </div>
              </>
            )}
            {mode === 'animate' && (
              <>
                <Field label="Animation type">
                  <Select value={animMode} onChange={(e) => setAnimMode(e.target.value as 'animate' | 'replace')}>
                    <option value="animate">Animate a character</option>
                    <option value="replace">Replace a character in a scene</option>
                  </Select>
                </Field>
                <Dropzone compact accept="image" value={image} onChange={chooseImage} label="Character image" fromCreations />
                {animMode === 'animate' ? (
                  <div className="grid grid-cols-2 gap-3">
                    <Dropzone compact accept="video" value={pose} onChange={setPose} label="Pose video" />
                    <Dropzone compact accept="video" value={face} onChange={setFace} label="Face video" />
                  </div>
                ) : (
                  <div className="grid grid-cols-2 gap-3">
                    <Dropzone compact accept="video" value={background} onChange={setBackground} label="Background video" />
                    <Dropzone compact accept="video" value={maskVideo} onChange={setMaskVideo} label="Mask video" />
                  </div>
                )}
              </>
            )}
            {mode === 'a2v' && (
              <>
                <Dropzone accept="image" value={image} onChange={chooseImage} label="Image" fromCreations />
                <Dropzone compact accept="audio" value={audio} onChange={setAudio} label="Audio track" hint="WAV, MP3, OGG or FLAC" />
              </>
            )}
            {mode === 't2v' && <p className="text-xs text-mute">Describe the scene below. To animate an existing image, use Image to video.</p>}
          </Section>

          <Section title="Prompt">
            <PromptEditor kind="video" prompt={prompt} onPrompt={setPrompt} negative={negative} onNegative={setNegative} showNegative onPromptId={setPromptId} placeholder="Describe the scene, the action and how the camera moves." />
            <div className="space-y-1.5">
              <span className="studio-label block">Camera and motion (adds text to your prompt)</span>
              <div className="flex flex-wrap gap-1.5">
                {CAMERA_CHIPS.map((c) => (
                  <button key={c} onClick={() => setPrompt((p) => (p.trim() ? `${p.trim().replace(/[,.]$/, '')}, ${c}` : c))} className="rounded-full border border-line px-2.5 py-1 text-xs text-mute hover:border-accent hover:text-bone">{c}</button>
                ))}
              </div>
              <p className="text-xs text-mute/80">Crynux has no separate camera controls. Motion is steered through the prompt.</p>
            </div>
          </Section>

          <Section title="Model">
            {modelsError && !models && <ErrorNotice error={modelsError} title="Could not load the model list" onRetry={reloadModels} />}
            <ModelPicker kind="video" catalog={catalog} model={model} onModel={setModel} minVram={minVram} onMinVram={setMinVram} />
          </Section>

          <Section title="Format and length">
            <SizePicker presets={VIDEO_PRESETS} width={width} height={height} presetId={presetId} onChange={(w, h, p) => { setWidth(w); setHeight(h); setPresetId(p) }} />
            <div className="grid grid-cols-2 gap-3">
              <NumField label="Duration (seconds)" value={duration} onChange={(v) => setDuration(v ?? 3)} min={1} max={30} step={0.5} />
              <NumField label="Frames per second" value={fps} onChange={setFps} min={8} max={60} placeholder={`Model default (${defaultFps})`} />
            </div>
            <p className="timecode text-xs text-mute">{frames} frames at {effFps} fps, about {actualSeconds.toFixed(1)} s. Longer and larger clips take longer to queue and cost more.</p>
          </Section>

          <details className="rounded-lg border border-line bg-panel p-4">
            <summary className="cursor-pointer text-sm font-semibold">Advanced settings</summary>
            <div className="mt-4 space-y-4">
              <SeedField seed={seed} onChange={setSeed} />
              <div className="grid grid-cols-2 gap-3">
                <NumField label="Steps" value={steps} onChange={setSteps} min={1} max={100} placeholder={`Default (${entry?.task_defaults?.steps ?? 30})`} />
                <NumField label="Guidance scale" value={guidance} onChange={setGuidance} min={0} step={0.5} placeholder={entry?.task_defaults?.guidance_scale != null ? `Default (${entry.task_defaults.guidance_scale})` : 'Model default'} />
                <NumField label="Exact frame count" value={numFrames} onChange={setNumFrames} min={1} max={1025} placeholder="From duration" hint="Overrides duration." />
                <NumField label="Queue timeout (s)" value={queueTimeout} onChange={setQueueTimeout} min={60} placeholder="From Settings" />
              </div>
              <Field label="Pipeline arguments (JSON)" hint="Extra model options. Reserved keys such as width or fps are rejected.">
                <Textarea rows={2} className="timecode text-xs" value={pipelineArgs} onChange={(e) => setPipelineArgs(e.target.value)} placeholder={entry?.pipeline_args ? JSON.stringify(entry.pipeline_args) : '{"guidance_scale_2": 3.0}'} />
              </Field>
              <Field label="LoRAs (JSON list)" hint='Example: [{"model":"org/lora-repo","weight_name":"file.safetensors","scale":0.8}]'>
                <Textarea rows={2} className="timecode text-xs" value={lorasText} onChange={(e) => setLorasText(e.target.value)} />
              </Field>
            </div>
          </details>

          <Button variant="primary" size="lg" className="w-full" loading={submitting} disabled={!models || invalid.length > 0 || !!blocked} onClick={generate}><Sparkles className="h-5 w-5" />Generate video</Button>
          {invalid.length > 0 && <p role="status" data-testid="generate-blocked" className="text-xs text-bad">Generate is disabled because an input was rejected. Remove it (or choose a smaller image) to continue.</p>}
          {submitError && <ErrorNotice error={submitError} title="Video generation could not be submitted" onRetry={generate} />}
          <Badge className="w-full justify-center py-1.5 text-center">Videos usually take minutes, not seconds. You can leave this page; jobs keep running.</Badge>
        </div>

        <div ref={resultRef} className="min-w-0 scroll-mt-4 lg:sticky lg:top-6 lg:self-start">
          <div className="min-h-[75vh] rounded-lg border border-line bg-panel p-4 sm:p-5 lg:min-h-0">
            {genId ? (
              <JobPanel id={genId} onRegenerated={setGenId} onDetails={setDetailId} />
            ) : (
              <EmptyState title="Your video appears here">Choose a mode, add what it needs and press Generate. Finished clips are saved to My Creations.</EmptyState>
            )}
          </div>
        </div>
      </div>
      <CreationDialog id={detailId} onClose={() => setDetailId(null)} onOpen={(id) => { setDetailId(null); setGenId(id) }} />
    </div>
  )
}
