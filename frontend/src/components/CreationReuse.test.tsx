import { afterEach, describe, expect, it, vi } from 'vitest'
import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import { MemoryRouter, Route, Routes, useLocation } from 'react-router-dom'
import { CreationPicker } from './Dropzone'
import { CreationDialog } from './CreationDialog'
import { ToastProvider } from '@/components/ui/toast'
import { gen, mockApi } from '@/test/helpers'

afterEach(() => vi.unstubAllGlobals())
const media = (size: number, index = 0) => ({ index, mime: 'image/png', size_bytes: size, width: 8, height: 8, duration: null, url: `/m/${size}`, download_url: `/m/${size}?download=1` })

describe('CreationPicker: previously generated images obey the same limit', () => {
  it('dims and disables images over the limit, and explains why', async () => {
    mockApi({ '/api/generations?': { total: 2, items: [gen({ id: 'small', media: [media(800)] }), gen({ id: 'big', media: [media(250880)] })] } })
    const onPick = vi.fn()
    render(<CreationPicker open onClose={() => {}} onPick={onPick} />)
    expect(await screen.findByTestId('picker-limit-note')).toHaveTextContent('at most 1,000 bytes')
    const big = await screen.findByRole('button', { name: /Too large: 245 KB \(250,880 bytes\)/ })
    expect(big).toBeDisabled()
    expect(big).toHaveAttribute('title', expect.stringContaining('maximum of 1,000 bytes'))
    fireEvent.click(big)
    expect(onPick).not.toHaveBeenCalled()
    fireEvent.click(screen.getByRole('button', { name: 'Use this image' }))
    expect(onPick).toHaveBeenCalledWith(expect.objectContaining({ size: 800, ref: { generation_id: 'small', index: 0 } }))
  })

  it('exactly 1000 bytes is usable and 1001 is not', async () => {
    mockApi({ '/api/generations?': { total: 2, items: [gen({ id: 'a', media: [media(1000)] }), gen({ id: 'b', media: [media(1001)] })] } })
    render(<CreationPicker open onClose={() => {}} onPick={() => {}} />)
    await screen.findAllByRole('button', { name: /Use this image|Too large/ })
    expect(screen.getAllByRole('button', { name: 'Use this image' })).toHaveLength(1)
    expect(screen.getAllByRole('button', { name: /Too large/ })).toHaveLength(1)
  })

  it('says so when no creation is small enough', async () => {
    mockApi({ '/api/generations?': { total: 1, items: [gen({ media: [media(40000)] })] } })
    render(<CreationPicker open onClose={() => {}} onPick={() => {}} />)
    expect(await screen.findByText(/None of your creations is small enough to use as an input/)).toBeInTheDocument()
  })
})

function Where() {
  const loc = useLocation()
  return <output data-testid="where">{loc.pathname}</output>
}
function Dialog() {
  return (
    <MemoryRouter initialEntries={['/creations']}>
      <ToastProvider>
        <Routes>
          <Route path="*" element={<><CreationDialog id="abc12345def" onClose={() => {}} /><Where /></>} />
        </Routes>
      </ToastProvider>
    </MemoryRouter>
  )
}

describe('"Make video" from a creation', () => {
  it('refuses an image over the limit and says why, without navigating', async () => {
    mockApi({ '/api/generations/abc12345def': gen({ media: [media(5000)] }) })
    render(<Dialog />)
    fireEvent.click(await screen.findByRole('button', { name: /Make video/ }))
    expect(await screen.findByTestId('make-video-blocked')).toHaveTextContent('The image of this creation is 5 KB (5,000 bytes). Crynux allows a maximum of 1,000 bytes.')
    expect(screen.getByTestId('where')).toHaveTextContent('/creations')
  })

  it('opens Video Studio with the image when it is within the limit', async () => {
    mockApi({ '/api/generations/abc12345def': gen({ media: [media(1000)] }) })
    render(<Dialog />)
    fireEvent.click(await screen.findByRole('button', { name: /Make video/ }))
    await waitFor(() => expect(screen.getByTestId('where')).toHaveTextContent('/video'))
  })
})

describe('failed creations in the detail view', () => {
  it('open with the original error, not a generic message', async () => {
    mockApi({ '/api/generations/abc12345def': gen({ status: 'failed', media: [], media_count: 0, error_code: 'auth',
      error_message: 'Authentication failed: check your Crynux API configuration. Crynux said: invalid api key (HTTP 401).',
      error_info: { category: 'api_error', stage: 'submit', upstream_status: 401, hint: 'Check CRYNUX_API_KEY and CRYNUX_BASE_URL in .env.' } }) })
    render(<Dialog />)
    expect(await screen.findByTestId('error-message')).toHaveTextContent('Authentication failed: check your Crynux API configuration. Crynux said: invalid api key (HTTP 401).')
    expect(screen.getByText(/API error · HTTP 401/)).toBeInTheDocument()
    expect(screen.getByText(/CRYNUX_API_KEY/)).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: /Download/ })).toBeNull()
  })
})
