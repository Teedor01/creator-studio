import { describe, expect, it } from 'vitest'
import { fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { MemoryRouter } from 'react-router-dom'
import userEvent from '@testing-library/user-event'
import VideoStudio from './VideoStudio'
import { ToastProvider } from '@/components/ui/toast'
import { catalog, gen, mockApi } from '@/test/helpers'

const MODELS = [
  { id: 'Wan-AI/Wan2.2-TI2V-5B-Diffusers', capabilities: ['t2v', 'i2v'] },
  { id: 'Lightricks/LTX-Video-0.9.8', capabilities: ['t2v', 'i2v', 'keyframes'] },
]

function setup(experimental = false) {
  const api = mockApi({
    '/api/models': { image: catalog('image', []), video: catalog('video', MODELS), settings: { image_model: null, video_model: null, queue_timeout: 3600, experimental_modes: experimental } },
    '/api/generations/': gen({ id: 'g1', kind: 'video', status: 'queued', phase: 'queued', media: [], media_count: 0 }),
  })
  render(<MemoryRouter><ToastProvider><VideoStudio /></ToastProvider></MemoryRouter>)
  return api
}

describe('VideoStudio', () => {
  it('lists all eight modes and starts on text to video', async () => {
    setup()
    expect(await screen.findAllByRole('tab')).toHaveLength(8)
    expect(screen.getByRole('tab', { name: /Text to video/ })).toHaveAttribute('aria-selected', 'true')
  })

  it('dims modes the selected model does not list and says why', async () => {
    setup()
    const kf = await screen.findByRole('tab', { name: /Keyframes/ })
    await waitFor(() => expect(kf).toHaveAttribute('title', expect.stringMatching(/does not list this mode/)))
    expect(screen.getByRole('tab', { name: /Image to video/ })).not.toHaveAttribute('title')
  })

  it('switches to a capable model when a mode needs one', async () => {
    setup()
    await screen.findByRole('tab', { name: /Keyframes/ })
    await userEvent.click(screen.getByRole('tab', { name: /Keyframes/ }))
    await waitFor(() => expect(screen.getAllByRole('combobox')[0]).toHaveValue('Lightricks/LTX-Video-0.9.8'))
    expect(await screen.findByText(/Switched to Lightricks\/LTX-Video-0.9.8/)).toBeInTheDocument()
  })

  it('warns when a model without the mode is chosen manually', async () => {
    setup()
    await screen.findByRole('tab', { name: /Keyframes/ })
    await userEvent.click(screen.getByRole('tab', { name: /Keyframes/ }))
    await waitFor(() => expect(screen.getAllByRole('combobox')[0]).toHaveValue('Lightricks/LTX-Video-0.9.8'))
    await userEvent.selectOptions(screen.getAllByRole('combobox')[0], 'Wan-AI/Wan2.2-TI2V-5B-Diffusers')
    expect(await screen.findByText(/does not list the "Keyframes" mode/)).toBeInTheDocument()
  })

  it('experimental mode removes the dimming (the request may still be rejected by Crynux)', async () => {
    setup(true)
    const kf = await screen.findByRole('tab', { name: /Keyframes/ })
    await waitFor(() => expect(screen.getAllByRole('combobox')[0]).toHaveValue('Wan-AI/Wan2.2-TI2V-5B-Diffusers'))
    expect(kf).not.toHaveAttribute('title')
  })

  it('validates required inputs before sending anything', async () => {
    const { calls } = setup()
    await waitFor(() => expect(screen.getByRole('button', { name: /Generate video/ })).toBeEnabled())
    await userEvent.click(screen.getByRole('button', { name: /Generate video/ }))
    expect(await screen.findByText('Write a prompt or add a reference file.')).toBeInTheDocument()
    await userEvent.type(screen.getAllByRole('textbox')[0], 'a fox')
    await userEvent.click(screen.getByRole('tab', { name: /Image to video/ }))
    await userEvent.click(screen.getByRole('button', { name: /Generate video/ }))
    expect(await screen.findByText('Add a source image.')).toBeInTheDocument()
    expect(calls.filter((c) => c.url === '/api/generations/videos')).toHaveLength(0)
  })

  it('rejects malformed advanced JSON locally', async () => {
    setup()
    await waitFor(() => expect(screen.getByRole('button', { name: /Generate video/ })).toBeEnabled())
    await userEvent.type(screen.getAllByRole('textbox')[0], 'a fox')
    fireEvent.click(screen.getByText('Advanced settings'))
    fireEvent.change(screen.getByLabelText(/Pipeline arguments/), { target: { value: '{nope' } })
    await userEvent.click(screen.getByRole('button', { name: /Generate video/ }))
    expect(await screen.findByText('Pipeline arguments is not valid JSON.')).toBeInTheDocument()
  })

  it('sends a text-to-video request with the form values', async () => {
    const { calls } = setup()
    await waitFor(() => expect(screen.getByRole('button', { name: /Generate video/ })).toBeEnabled())
    await userEvent.type(screen.getAllByRole('textbox')[0], 'a fox in snow')
    fireEvent.change(screen.getByLabelText('Duration (seconds)'), { target: { value: '2' } })
    fireEvent.change(screen.getByLabelText('Frames per second'), { target: { value: '24' } })
    await userEvent.click(screen.getByRole('button', { name: /Generate video/ }))
    await waitFor(() => expect(calls.some((c) => c.url === '/api/generations/videos')).toBe(true))
    const body = JSON.parse(String(calls.find((c) => c.url === '/api/generations/videos')!.init!.body))
    expect(body).toMatchObject({ prompt: 'a fox in snow', model: 'Wan-AI/Wan2.2-TI2V-5B-Diffusers', width: 832, height: 480, duration_seconds: 2, fps: 24 })
    expect(body.client_request_id).toBeTruthy()
    expect(body.image).toBeUndefined()
  })
})
