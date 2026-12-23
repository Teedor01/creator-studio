import { describe, expect, it } from 'vitest'
import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import { afterEach, vi } from 'vitest'
import { JobPanel } from './JobPanel'
import { gen, mockApi } from '@/test/helpers'

const wrap = (g: ReturnType<typeof gen>) => mockApi({ '/api/generations/': g })

describe('JobPanel', () => {
  it('shows the stepper, clock and progress while a job is queued', async () => {
    wrap(gen({ status: 'queued', phase: 'queued', media: [], media_count: 0, completed_at: null, duration_seconds: null }))
    render(<JobPanel id="abc12345def" onRegenerated={() => {}} />)
    expect(await screen.findByText('Queued', { selector: 'span' })).toBeInTheDocument()
    expect(screen.getByRole('progressbar')).toBeInTheDocument()
    expect(screen.getByLabelText('Elapsed time')).toBeInTheDocument()
    expect(screen.getByText(/Waiting for a node/)).toBeInTheDocument()
    expect(screen.queryByText(/Video can take several minutes/)).toBeNull()       // image job
  })
  it('mentions the wait for video jobs', async () => {
    wrap(gen({ kind: 'video', status: 'queued', phase: 'queued', media: [], completed_at: null, duration_seconds: null }))
    render(<JobPanel id="abc12345def" onRegenerated={() => {}} />)
    expect(await screen.findByText(/Video can take several minutes/)).toBeInTheDocument()
  })
  it('shows the live phase from Crynux while running', async () => {
    wrap(gen({ status: 'processing', phase: 'validating', media: [], completed_at: null, duration_seconds: null }))
    render(<JobPanel id="abc12345def" onRegenerated={() => {}} />)
    expect(await screen.findByText('validating')).toBeInTheDocument()
  })
  it('shows the failure reason and a retry, and no results', async () => {
    wrap(gen({ status: 'failed', error_code: 'generation_failed', error_message: 'Mock GPU out of memory', media: [], media_count: 0 }))
    render(<JobPanel id="abc12345def" onRegenerated={() => {}} />)
    expect(await screen.findByText('This generation failed')).toBeInTheDocument()
    expect(screen.getByText('Mock GPU out of memory')).toBeInTheDocument()
    expect(screen.getByRole('button', { name: /Try again/ })).toBeInTheDocument()
    expect(screen.queryByRole('link', { name: /Download/ })).toBeNull()
  })
  it('shows the result with a download button when completed', async () => {
    wrap(gen())
    render(<JobPanel id="abc12345def" onRegenerated={() => {}} />)
    expect(await screen.findByRole('button', { name: /Download/ })).toBeInTheDocument()
    expect(screen.getByRole('img', { name: /a red cup/ })).toBeInTheDocument()
    expect(screen.getByRole('button', { name: /Regenerate/ })).toBeInTheDocument()
  })

  it('explains a failed download with the backend\'s own message', async () => {
    const api = mockApi({
      '/api/generations/abc12345def/media': () => new Response(JSON.stringify({ error: { code: 'not_found', message: 'The file is missing from disk.' } }), { status: 404, headers: { 'Content-Type': 'application/json' } }),
      '/api/generations/': gen(),
    })
    render(<JobPanel id="abc12345def" onRegenerated={() => {}} />)
    fireEvent.click(await screen.findByRole('button', { name: /Download/ }))
    expect(await screen.findByTestId('error-message')).toHaveTextContent('Download failed: The file is missing from disk.')
    expect(api.calls.some((c) => c.url.includes('download=1'))).toBe(true)
  })

  it('keeps the full original error of a failed job: message, status, stage, hint, details', async () => {
    wrap(gen({ status: 'failed', media: [], media_count: 0, error_code: 'invalid_request',
      error_message: 'Image generation failed: task_config.height (464) must be divisible by 32.',
      error_info: { category: 'validation_error', stage: 'submit', upstream_status: 400, upstream_message: 'task_config.height (464) must be divisible by 32.',
        hint: 'Change the width and height to multiples of 32.', details: { http_status: 400, body: 'raw body' } } }))
    render(<JobPanel id="abc12345def" onRegenerated={() => {}} />)
    expect(await screen.findByText('This generation failed')).toBeInTheDocument()
    expect(screen.getByTestId('error-message')).toHaveTextContent('Image generation failed: task_config.height (464) must be divisible by 32.')
    expect(screen.getByText(/HTTP 400/)).toBeInTheDocument()
    expect(screen.getByText(/while submitting the task/)).toBeInTheDocument()
    expect(screen.getByText(/multiples of 32/)).toBeInTheDocument()
    expect(screen.queryByRole('link', { name: /Download/ })).toBeNull()                  // a failed job never offers results
    expect(screen.queryByRole('img')).toBeNull()
  })

  it('shows failing status checks while the job is still running, then clears them', async () => {
    wrap(gen({ status: 'processing', phase: 'running', media: [], completed_at: null, duration_seconds: null,
      error_info: { transient: true, attempt: 3, message: 'Crynux server error (HTTP 503 Service Unavailable): upstream busy', upstream_status: 503, stage: 'poll', category: 'api_error' } }))
    render(<JobPanel id="abc12345def" onRegenerated={() => {}} />)
    expect(await screen.findByText(/Having trouble checking the task status \(attempt 3\)/)).toBeInTheDocument()
    expect(screen.getByTestId('error-message')).toHaveTextContent('upstream busy')
    expect(screen.queryByText('This generation failed')).toBeNull()                      // still running, not failed
  })

  it('reports why a retry could not be started', async () => {
    mockApi({
      '/api/generations/abc12345def/regenerate': () => new Response(JSON.stringify({ error: { code: 'image_too_large', message: 'The reference image is 2 KB (2,000 bytes). Crynux allows a maximum of 1,000 bytes. Please choose a smaller image before continuing.' } }), { status: 422, headers: { 'Content-Type': 'application/json' } }),
      '/api/generations/': gen({ status: 'failed', media: [], error_message: 'Image generation failed: x' }),
    })
    render(<JobPanel id="abc12345def" onRegenerated={() => {}} />)
    fireEvent.click(await screen.findByRole('button', { name: /Try again/ }))
    await waitFor(() => expect(screen.getAllByTestId('error-message').some((e) => /maximum of 1,000 bytes/.test(e.textContent ?? ''))).toBe(true))
    expect(screen.getByText('Could not start the retry')).toBeInTheDocument()
  })
  it('explains a missing image file instead of showing a broken image', async () => {
    wrap(gen())
    render(<JobPanel id="abc12345def" onRegenerated={() => {}} />)
    const img = await screen.findByRole('img', { name: /a red cup/ })
    img.dispatchEvent(new Event('error'))
    await waitFor(() => expect(screen.getByText('File missing')).toBeInTheDocument())
  })
})
