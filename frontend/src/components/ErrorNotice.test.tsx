import { describe, expect, it, vi } from 'vitest'
import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import { ErrorNotice, errorReport, jobErrorInfo, LoadError } from './ErrorNotice'
import { ApiError } from '@/lib/api'
import { gen } from '@/test/helpers'

describe('ErrorNotice', () => {
  it('shows the actual error text, the status, the category and what to do', () => {
    render(<ErrorNotice title="Image generation could not be submitted" error={{
      message: 'Image generation failed: task_config.height (464) must be divisible by 32.', category: 'validation_error', code: 'invalid_request',
      upstream_status: 400, stage: 'submit', hint: 'Change the width and height to multiples of 32.', details: { http_status: 400, body: '{"error":{}}' },
    }} />)
    expect(screen.getByTestId('error-message')).toHaveTextContent('Image generation failed: task_config.height (464) must be divisible by 32.')
    expect(screen.getByText(/Validation error/)).toBeInTheDocument()
    expect(screen.getByText(/HTTP 400/)).toBeInTheDocument()
    expect(screen.getByText(/while submitting the task/)).toBeInTheDocument()
    expect(screen.getByText(/Change the width and height to multiples of 32/)).toBeInTheDocument()
    expect(screen.getByText('Technical details')).toBeInTheDocument()
  })

  it('never shows only a generic message: a thrown ApiError shows its own text', () => {
    render(<ErrorNotice error={new ApiError('Authentication failed: check your Crynux API configuration. Crynux said: invalid api key (HTTP 401).', 'auth', 502, { upstream_status: 401, category: 'api_error' })} />)
    expect(screen.getByTestId('error-message')).toHaveTextContent(/Authentication failed.*invalid api key/)
    expect(screen.queryByText(/something went wrong/i)).toBeNull()
  })

  it('offers Retry and copies a full report', async () => {
    const retry = vi.fn()
    const write = vi.fn(async () => {})
    Object.assign(navigator, { clipboard: { writeText: write } })
    render(<ErrorNotice error={{ message: 'Request timed out: the generation service did not respond in time.', category: 'timeout', stage: 'submit' }} onRetry={retry} context={{ job: 'abc' }} />)
    fireEvent.click(screen.getByRole('button', { name: /Try again/ }))
    expect(retry).toHaveBeenCalled()
    fireEvent.click(screen.getByRole('button', { name: /Copy error details/ }))
    await waitFor(() => expect(write).toHaveBeenCalled())
    const copied = (write.mock.calls[0] as unknown as string[])[0]
    expect(copied).toContain('Request timed out')
    expect(copied).toContain('category: timeout')
    expect(copied).toContain('job: abc')
  })

  it('tells a Crynux-reported timeout, the studio wait limit and an unanswered request apart', () => {
    const base = { category: 'timeout', message: 'x' }
    const { unmount } = render(<ErrorNotice error={{ ...base, code: 'crynux_timeout', stage: 'generation', source: 'crynux', timeout_kind: 'execution' }} />)
    expect(screen.getByText(/Timeout · reported by Crynux · code: crynux_timeout · while running on Crynux/)).toBeInTheDocument()
    unmount()
    const b = render(<ErrorNotice error={{ ...base, code: 'timeout', stage: 'poll', source: 'studio_polling' }} />)
    expect(screen.getByText(/Timeout · the studio's own wait limit · code: timeout · while checking task status/)).toBeInTheDocument()
    b.unmount()
    render(<ErrorNotice error={{ ...base, code: 'timeout', stage: 'submit', source: 'http_request' }} />)
    expect(screen.getByText(/Timeout · no answer from Crynux · code: timeout · while submitting the task/)).toBeInTheDocument()
  })

  it('a failure with no source keeps its existing label, and the report includes source and kind', () => {
    render(<ErrorNotice error={{ message: 'Image generation failed: CUDA out of memory', category: 'api_error', code: 'generation_failed', stage: 'generation' }} />)
    expect(screen.getByText('API error · code: generation_failed · while running on Crynux')).toBeInTheDocument()
    const r = errorReport({ message: 'm', source: 'crynux', timeout_kind: 'queue' })
    expect(r).toMatch(/source: crynux/); expect(r).toMatch(/timeout kind: queue/)
  })

  it('errorReport lists every known fact', () => {
    const r = errorReport({ message: 'boom', code: 'server', upstream_status: 500, upstream_message: 'db down', details: { a: 1 } })
    expect(r).toMatch(/boom/); expect(r).toMatch(/crynux http status: 500/); expect(r).toMatch(/crynux said: db down/); expect(r).toMatch(/"a": 1/)
  })
})

describe('jobErrorInfo', () => {
  it('keeps the original message and structured details of a failed job', () => {
    const info = jobErrorInfo(gen({ status: 'failed', error_code: 'invalid_request', error_message: 'Video generation failed: width must be even.', error_info: { category: 'validation_error', stage: 'submit', upstream_status: 400 } }))
    expect(info).toMatchObject({ message: 'Video generation failed: width must be even.', code: 'invalid_request', category: 'validation_error', stage: 'submit', upstream_status: 400 })
  })
  it('says so when no message was recorded', () => {
    expect(jobErrorInfo(gen({ status: 'failed', error_message: null })).message).toMatch(/No error message was recorded/)
  })
})

describe('LoadError', () => {
  it('shows a server error with its text', () => {
    render(<LoadError error={new ApiError('Internal error in the studio (RuntimeError: x). Error id ab12cd34.', 'internal_error', 500)} />)
    expect(screen.getByTestId('error-message')).toHaveTextContent('Error id ab12cd34')
  })
  it('leaves a plain network outage to the global banner', () => {
    render(<LoadError error={new ApiError('Cannot reach the studio backend.', 'network')} />)
    expect(screen.queryByRole('alert')).toBeNull()
  })
})
