import { afterEach, describe, expect, it, vi } from 'vitest'
import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import { MemoryRouter } from 'react-router-dom'
import ImageStudio from './ImageStudio'
import VideoStudio from './VideoStudio'
import { ToastProvider } from '@/components/ui/toast'
import { ALL_CAPS, catalog, gen, mockApi } from '@/test/helpers'

afterEach(() => vi.unstubAllGlobals())
const json = (body: unknown, status: number) => new Response(JSON.stringify(body), { status, headers: { 'Content-Type': 'application/json' } })
const models = { image: catalog('image', [{ id: 'Qwen/Qwen-Image-2.1', capabilities: ['t2i'] }]), video: catalog('video', [{ id: 'Wan/All', capabilities: ALL_CAPS }]), settings: { image_model: null, video_model: null, queue_timeout: 3600, experimental_modes: false } }
const render2 = (S: typeof ImageStudio) => render(<MemoryRouter><ToastProvider><S /></ToastProvider></MemoryRouter>)
const generate = (re: RegExp) => screen.getByRole('button', { name: re })
const typePrompt = () => fireEvent.change(screen.getAllByRole('textbox')[0], { target: { value: 'a cup' } })

describe('Image Studio submission errors', () => {
  it('shows the backend error text, status and hint, and keeps them on screen with a retry', async () => {
    const api = mockApi({ '/api/models': models, '/api/generations/images': () => json({ error: { code: 'not_configured', category: 'configuration_error', message: 'Crynux is not configured. Set CRYNUX_API_KEY and CRYNUX_BASE_URL in .env and restart the backend.', hint: 'Set CRYNUX_API_KEY and CRYNUX_BASE_URL in .env and restart the backend.' } }, 503) })
    render2(ImageStudio)
    await waitFor(() => expect(generate(/^Generate/)).toBeEnabled())
    typePrompt()
    fireEvent.click(generate(/^Generate/))
    expect(await screen.findByTestId('error-message')).toHaveTextContent('Crynux is not configured. Set CRYNUX_API_KEY and CRYNUX_BASE_URL in .env and restart the backend.')
    expect(screen.getByText('Image generation could not be submitted')).toBeInTheDocument()
    expect(screen.getByText(/Configuration error · HTTP 503/)).toBeInTheDocument()
    fireEvent.click(screen.getByRole('button', { name: /Try again/ }))                         // Retry sends the request again
    await waitFor(() => expect(api.calls.filter((c) => c.url === '/api/generations/images')).toHaveLength(2))
  })

  it('reports an unreachable backend instead of failing silently', async () => {
    mockApi({ '/api/models': models })
    render2(ImageStudio)
    await waitFor(() => expect(generate(/^Generate/)).toBeEnabled())
    vi.stubGlobal('fetch', vi.fn(async () => { throw new TypeError('Failed to fetch') }))
    typePrompt()
    fireEvent.click(generate(/^Generate/))
    expect(await screen.findByTestId('error-message')).toHaveTextContent('Cannot reach the studio backend. Make sure it is running on port 8000.')
    expect(screen.getByText(/Network error/)).toBeInTheDocument()
  })

  it('a size outside the range is explained with the number the user typed, and nothing is sent', async () => {
    const api = mockApi({ '/api/models': models })
    render2(ImageStudio)
    await waitFor(() => expect(generate(/^Generate/)).toBeEnabled())
    typePrompt()
    fireEvent.change(screen.getByLabelText('Width'), { target: { value: '5000' } })
    fireEvent.click(generate(/^Generate/))
    expect(await screen.findByTestId('error-message')).toHaveTextContent('Width 5,000 is outside the allowed range of 64 to 3,840 pixels for images.')
    expect(api.calls.filter((c) => c.url.startsWith('/api/generations'))).toHaveLength(0)
  })

  it('explains why the model list could not be loaded', async () => {
    mockApi({ '/api/models': () => json({ error: { code: 'internal_error', category: 'internal_error', message: 'Internal error in the studio (RuntimeError: catalog exploded). Error id ab12cd34; the backend log has the full details.' } }, 500) })
    render2(ImageStudio)
    expect(await screen.findByText('Could not load the model list')).toBeInTheDocument()
    expect(screen.getByTestId('error-message')).toHaveTextContent('RuntimeError: catalog exploded')
    expect(screen.getByText(/Internal error · HTTP 500/)).toBeInTheDocument()
    expect(generate(/^Generate/)).toBeDisabled()
  })
})

describe('Video Studio submission errors', () => {
  it('shows the validation message from the studio', async () => {
    mockApi({ '/api/models': models, '/api/generations/videos': () => json({ error: { code: 'image_too_large', category: 'validation_error', field: 'source image', message: 'The source image \'a.png\' is 2 KB (2,000 bytes). Crynux allows a maximum of 1,000 bytes. Please choose a smaller image before continuing.', hint: 'Choose a smaller image.' } }, 422) })
    render2(VideoStudio)
    await waitFor(() => expect(generate(/Generate video/)).toBeEnabled())
    typePrompt()
    fireEvent.click(generate(/Generate video/))
    expect(await screen.findByTestId('error-message')).toHaveTextContent("The source image 'a.png' is 2 KB (2,000 bytes). Crynux allows a maximum of 1,000 bytes.")
    expect(screen.getByText('Video generation could not be submitted')).toBeInTheDocument()
  })

  it('validates the size range locally with the user\'s own number', async () => {
    const api = mockApi({ '/api/models': models })
    render2(VideoStudio)
    await waitFor(() => expect(generate(/Generate video/)).toBeEnabled())
    typePrompt()
    fireEvent.change(screen.getByLabelText('Height'), { target: { value: '9000' } })
    fireEvent.click(generate(/Generate video/))
    expect(await screen.findByTestId('error-message')).toHaveTextContent('Height 9,000 is outside the allowed range of 64 to 4,096 pixels for video.')
    expect(api.calls.filter((c) => c.url.startsWith('/api/generations'))).toHaveLength(0)
  })
})
