import { afterEach, describe, expect, it, vi } from 'vitest'
import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import { MemoryRouter } from 'react-router-dom'
import ImageStudio from './ImageStudio'
import VideoStudio from './VideoStudio'
import { ToastProvider } from '@/components/ui/toast'
import { ALL_CAPS, catalog, gen, mockApi, pngFile, upload } from '@/test/helpers'

afterEach(() => vi.unstubAllGlobals())

const MSG = (n: string, bytes: string) => `${n}: This image is ${bytes}. Crynux allows a maximum of 1,000 bytes. Please choose a smaller image before continuing.`

function setup(Studio: typeof ImageStudio | typeof VideoStudio) {
  const api = mockApi({
    '/api/models': { image: catalog('image', [{ id: 'Qwen/Qwen-Image-2.1', capabilities: ['t2i', 'edit'] }]), video: catalog('video', [{ id: 'Wan/All', capabilities: ALL_CAPS }]), settings: { image_model: null, video_model: null, queue_timeout: 3600, experimental_modes: false } },
    '/api/uploads': upload(),
    '/api/generations/images': gen({ id: 'g1', status: 'queued', media: [] }),
    '/api/generations/videos': gen({ id: 'g1', kind: 'video', status: 'queued', media: [] }),
    '/api/generations/': gen({ id: 'g1', status: 'queued', media: [] }),
  })
  render(<MemoryRouter><ToastProvider><Studio /></ToastProvider></MemoryRouter>)
  return api
}

const slotInput = (label: string) => screen.getByText(label, { selector: 'span.studio-label' }).parentElement!.querySelector('input[type=file]') as HTMLInputElement
const pick = (label: string, f: File) => fireEvent.change(slotInput(label), { target: { files: [f] } })
const generateButton = (name: RegExp) => screen.getByRole('button', { name })
const posts = (calls: { url: string; init?: RequestInit }[]) => calls.filter((c) => /\/api\/(uploads|generations\/(images|videos))$/.test(c.url))

describe('Image Studio reference images', () => {
  it('blocks Generate while an oversized reference is attached and sends nothing', async () => {
    const { calls } = setup(ImageStudio)
    await waitFor(() => expect(generateButton(/^Generate/)).toBeEnabled())
    pick('Add a reference image', pngFile(250880, 'photo.png'))
    expect(await screen.findByTestId('upload-error')).toHaveTextContent(MSG('photo.png', '245 KB (250,880 bytes)'))
    expect(generateButton(/^Generate/)).toBeDisabled()
    expect(screen.getByTestId('generate-blocked')).toBeInTheDocument()
    fireEvent.click(generateButton(/^Generate/))
    expect(posts(calls)).toHaveLength(0)                             // no upload, no generation request
  })

  it('becomes available again once the invalid image is removed', async () => {
    setup(ImageStudio)
    await waitFor(() => expect(generateButton(/^Generate/)).toBeEnabled())
    pick('Add a reference image', pngFile(1001))
    await screen.findByTestId('upload-error')
    expect(generateButton(/^Generate/)).toBeDisabled()
    fireEvent.click(screen.getByRole('button', { name: /Remove and choose another/ }))
    expect(generateButton(/^Generate/)).toBeEnabled()
    expect(screen.queryByTestId('generate-blocked')).toBeNull()
  })

  it('accepts an image of exactly 1000 bytes and sends its upload id', async () => {
    const { calls } = setup(ImageStudio)
    await waitFor(() => expect(generateButton(/^Generate/)).toBeEnabled())
    pick('Add a reference image', pngFile(1000))
    await waitFor(() => expect(posts(calls).filter((c) => c.url === '/api/uploads')).toHaveLength(1))
    await waitFor(() => expect(screen.getAllByRole('img').length).toBeGreaterThan(0))
    expect(screen.queryByTestId('upload-error')).toBeNull()
    fireEvent.change(screen.getAllByRole('textbox')[0], { target: { value: 'a cup' } })
    await waitFor(() => expect(generateButton(/^Generate/)).toBeEnabled())
    fireEvent.click(generateButton(/^Generate/))
    await waitFor(() => expect(calls.some((c) => c.url === '/api/generations/images')).toBe(true))
    const body = JSON.parse(String(calls.find((c) => c.url === '/api/generations/images')!.init!.body))
    expect(body.references).toEqual([{ upload_id: 'up1' }])
  })

  it('states the limit next to the reference section', async () => {
    setup(ImageStudio)
    expect(await screen.findByText(/must be 1,000 bytes or smaller\. Larger images are rejected, never resized/)).toBeInTheDocument()
  })
})

// Every Video Studio workflow that sends an image to Crynux
const IMAGE_SLOTS: [string, string, string][] = [
  ['Image to video', 'Source image', 'source image'],
  ['First and last frame', 'First frame', 'first frame'],
  ['First and last frame', 'Last frame', 'last frame'],
  ['Keyframes', 'Add keyframe image', 'keyframe'],
  ['References', 'Add a reference', 'reference'],
  ['Character animation', 'Character image', 'character image'],
  ['Audio driven', 'Image', 'image'],
]

describe('Video Studio: every image input enforces the same limit', () => {
  it.each(IMAGE_SLOTS)('%s / %s rejects an oversized image before anything is sent', async (mode, slot) => {
    const { calls } = setup(VideoStudio)
    await waitFor(() => expect(generateButton(/Generate video/)).toBeEnabled())
    fireEvent.click(screen.getByRole('tab', { name: new RegExp(mode) }))
    pick(slot, pngFile(1001, 'edge.png'))
    expect(await screen.findByTestId('upload-error')).toHaveTextContent(MSG('edge.png', '1,001 bytes'))
    expect(generateButton(/Generate video/)).toBeDisabled()
    expect(screen.getByTestId('generate-blocked')).toBeInTheDocument()
    expect(posts(calls)).toHaveLength(0)                             // nothing uploaded, nothing submitted
    fireEvent.click(screen.getByRole('button', { name: /Remove and choose another/ }))
    expect(generateButton(/Generate video/)).toBeEnabled()           // removing it frees the button again
  })

  it.each(IMAGE_SLOTS)('%s / %s accepts an image of exactly 1000 bytes', async (mode, slot) => {
    const { calls } = setup(VideoStudio)
    await waitFor(() => expect(generateButton(/Generate video/)).toBeEnabled())
    fireEvent.click(screen.getByRole('tab', { name: new RegExp(mode) }))
    pick(slot, pngFile(1000))
    await waitFor(() => expect(calls.filter((c) => c.url === '/api/uploads')).toHaveLength(1))
    await waitFor(() => expect(screen.getByRole('button', { name: /Generate video/ })).toBeEnabled())
    expect(screen.queryByTestId('upload-error')).toBeNull()
  })

  it('shows the rejection beside the keyframe it belongs to', async () => {
    setup(VideoStudio)
    await waitFor(() => expect(generateButton(/Generate video/)).toBeEnabled())
    fireEvent.click(screen.getByRole('tab', { name: /Keyframes/ }))
    pick('Add keyframe image', pngFile(5000, 'kf.png'))
    expect(await screen.findByTestId('upload-error')).toHaveTextContent('kf.png: This image is 5 KB (5,000 bytes)')
    expect(screen.getByLabelText('Remove keyframe')).toBeInTheDocument()
  })

  it('a rejected file in a mode you are no longer using does not block other modes', async () => {
    setup(VideoStudio)
    await waitFor(() => expect(generateButton(/Generate video/)).toBeEnabled())
    fireEvent.click(screen.getByRole('tab', { name: /Image to video/ }))
    pick('Source image', pngFile(4000))
    await screen.findByTestId('upload-error')
    expect(generateButton(/Generate video/)).toBeDisabled()
    fireEvent.click(screen.getByRole('tab', { name: /Text to video/ }))
    expect(generateButton(/Generate video/)).toBeEnabled()
  })

  it('does not apply the image limit to video and audio inputs', async () => {
    const { calls } = mockApiForVideo()
    render(<MemoryRouter><ToastProvider><VideoStudio /></ToastProvider></MemoryRouter>)
    await waitFor(() => expect(generateButton(/Generate video/)).toBeEnabled())
    fireEvent.click(screen.getByRole('tab', { name: /Edit video/ }))
    const bytes = new Uint8Array(80000); bytes.set([0, 0, 0, 0x18, 0x66, 0x74, 0x79, 0x70, 0x6d, 0x70, 0x34, 0x32])
    pick('Video to edit', new File([bytes], 'clip.mp4', { type: 'video/mp4' }))
    await waitFor(() => expect(calls.filter((c) => c.url === '/api/uploads')).toHaveLength(1))
    expect(screen.queryByTestId('upload-error')).toBeNull()
  })
})

function mockApiForVideo() {
  return mockApi({
    '/api/models': { image: catalog('image', []), video: catalog('video', [{ id: 'Wan/All', capabilities: ALL_CAPS }]), settings: { image_model: null, video_model: null, queue_timeout: 3600, experimental_modes: false } },
    '/api/uploads': upload({ kind: 'video', mime: 'video/mp4', filename: 'clip.mp4', size_bytes: 80000 }),
    '/api/generations/': gen(),
  })
}
