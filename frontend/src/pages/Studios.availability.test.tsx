import { afterEach, describe, expect, it, vi } from 'vitest'
import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import { MemoryRouter } from 'react-router-dom'
import ImageStudio from './ImageStudio'
import VideoStudio from './VideoStudio'
import { ToastProvider } from '@/components/ui/toast'
import { unsupportedReason } from '@/lib/availability'
import { ALL_CAPS, catalog, gen, mockApi } from '@/test/helpers'

afterEach(() => vi.unstubAllGlobals())

const FLARE = 'gpt-image-2.5-flare'
const REASON = "closed OpenAI model. Crynux rejected this id with 'invalid base model: huggingface model not found'."

function setup(Studio: typeof ImageStudio | typeof VideoStudio, opts: { image?: any[]; imageModel?: string | null } = {}) {
  const api = mockApi({
    '/api/models': {
      image: catalog('image', opts.image ?? [{ id: 'Qwen/Qwen-Image-2.1', capabilities: ['t2i', 'edit'] }]),
      video: catalog('video', [{ id: 'Wan/All', capabilities: ALL_CAPS }]),
      settings: { image_model: opts.imageModel ?? null, video_model: null, queue_timeout: 3600, experimental_modes: false },
    },
    '/api/generations/images': gen({ id: 'g1', status: 'queued', media: [] }),
    '/api/generations/videos': gen({ id: 'g1', kind: 'video', status: 'queued', media: [] }),
    '/api/generations/': gen({ id: 'g1', status: 'queued', media: [] }),
  })
  render(<MemoryRouter><ToastProvider><Studio /></ToastProvider></MemoryRouter>)
  return api
}

const generateButton = () => screen.getByRole('button', { name: /^Generate/ })
const modelSelect = () => screen.getByText('Model', { selector: 'span' }).closest('label, div')!.querySelector('select') as HTMLSelectElement
const submits = (calls: { url: string; init?: RequestInit }[]) => calls.filter((c) => /\/api\/generations\/(images|videos)$/.test(c.url))
const typePrompt = (text: string) => fireEvent.change(screen.getAllByRole('textbox')[0], { target: { value: text } })

describe('shared availability rules', () => {
  it('flags Flare ids (any case, optional openai/ prefix) and nothing else', () => {
    for (const id of [FLARE, 'GPT-Image-2.5-Flare', ' openai/gpt-image-2.5-flare', 'gpt-image-2.5-flare-2026-09-08']) expect(unsupportedReason(id)).toContain('huggingface model not found')
    for (const id of ['Qwen/Qwen-Image-2.1', 'Tongyi-MAI/Z-Image-Turbo', 'black-forest-labs/FLUX.2-klein-4B', 'gpt-image-2.5-sunburst', '', null]) expect(unsupportedReason(id)).toBeNull()
  })
})

describe('Image Studio with a model Crynux cannot run', () => {
  it('lists Flare as disabled, never preselects it, and keeps working models usable', async () => {
    setup(ImageStudio, { image: [{ id: FLARE, capabilities: ['t2i'], unsupported_reason: REASON }, { id: 'Qwen/Qwen-Image-2.1', capabilities: ['t2i', 'edit'] }] })
    await waitFor(() => expect(generateButton()).toBeEnabled())
    expect(modelSelect().value).toBe('Qwen/Qwen-Image-2.1')
    const opt = screen.getByRole('option', { name: `${FLARE} (not available on Crynux)` }) as HTMLOptionElement
    expect(opt.disabled).toBe(true)
    expect((screen.getByRole('option', { name: 'Qwen/Qwen-Image-2.1' }) as HTMLOptionElement).disabled).toBe(false)
  })

  it('does not fall back to Flare when it is the saved default model', async () => {
    setup(ImageStudio, { image: [{ id: FLARE, capabilities: ['t2i'], unsupported_reason: REASON }, { id: 'Qwen/Qwen-Image-2.1', capabilities: ['t2i'] }], imageModel: FLARE })
    await waitFor(() => expect(modelSelect().value).toBe('Qwen/Qwen-Image-2.1'))
  })

  it('when Flare is the only listed model, nothing is chosen and nothing can be sent', async () => {
    const { calls } = setup(ImageStudio, { image: [{ id: FLARE, capabilities: ['t2i'], unsupported_reason: REASON }] })
    await waitFor(() => expect(screen.getByRole('option', { name: /not available on Crynux/ })).toBeInTheDocument())
    expect(modelSelect().value).not.toBe(FLARE)
    typePrompt('a red balloon')
    fireEvent.click(generateButton())
    expect(submits(calls)).toHaveLength(0)
  })

  it('blocks a custom Flare id typed by hand, explains why, and sends nothing', async () => {
    const { calls } = setup(ImageStudio)
    await waitFor(() => expect(generateButton()).toBeEnabled())
    fireEvent.change(modelSelect(), { target: { value: '__custom__' } })
    fireEvent.change(screen.getByPlaceholderText('org/model-name'), { target: { value: FLARE } })
    expect(await screen.findByTestId('model-unsupported')).toHaveTextContent('huggingface model not found')
    expect(screen.getByTestId('model-unsupported')).toHaveTextContent('will not switch to one for you')
    expect(generateButton()).toBeDisabled()
    typePrompt('a red balloon')
    fireEvent.click(generateButton())
    expect(submits(calls)).toHaveLength(0)
  })

  it('re-enables Generate when a supported custom id replaces it', async () => {
    const { calls } = setup(ImageStudio)
    await waitFor(() => expect(generateButton()).toBeEnabled())
    fireEvent.change(modelSelect(), { target: { value: '__custom__' } })
    const input = screen.getByPlaceholderText('org/model-name')
    fireEvent.change(input, { target: { value: FLARE } })
    expect(generateButton()).toBeDisabled()
    fireEvent.change(input, { target: { value: 'Tongyi-MAI/Z-Image-Turbo' } })
    expect(screen.queryByTestId('model-unsupported')).toBeNull()
    expect(generateButton()).toBeEnabled()
    typePrompt('a red balloon')
    fireEvent.click(generateButton())
    await waitFor(() => expect(submits(calls)).toHaveLength(1))
    expect(JSON.parse(String(submits(calls)[0].init?.body)).model).toBe('Tongyi-MAI/Z-Image-Turbo')      // exactly what was chosen
  })

  it('submits a normal catalog model unchanged', async () => {
    const { calls } = setup(ImageStudio, { image: [{ id: FLARE, capabilities: ['t2i'], unsupported_reason: REASON }, { id: 'Qwen/Qwen-Image-2.1', capabilities: ['t2i'] }] })
    await waitFor(() => expect(generateButton()).toBeEnabled())
    typePrompt('a red balloon')
    fireEvent.click(generateButton())
    await waitFor(() => expect(submits(calls)).toHaveLength(1))
    expect(JSON.parse(String(submits(calls)[0].init?.body)).model).toBe('Qwen/Qwen-Image-2.1')
  })
})

describe('Video Studio with a model Crynux cannot run', () => {
  it('blocks a custom Flare id too', async () => {
    const { calls } = setup(VideoStudio)
    await waitFor(() => expect(generateButton()).toBeEnabled())
    fireEvent.change(modelSelect(), { target: { value: '__custom__' } })
    fireEvent.change(screen.getByPlaceholderText('org/model-name'), { target: { value: FLARE } })
    expect(await screen.findByTestId('model-unsupported')).toBeInTheDocument()
    expect(generateButton()).toBeDisabled()
    expect(submits(calls)).toHaveLength(0)
  })
})
