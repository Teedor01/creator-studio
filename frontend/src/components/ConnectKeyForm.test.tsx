import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { ConnectKeyForm } from './ConnectKeyForm'
import { ToastProvider } from '@/components/ui/toast'
import { mockApi } from '@/test/helpers'

const SECRET = 'sk-crynux-super-secret-key-123456'
const URL_ = 'https://api.crynux-as.xyz/api/tok123456/v1'
const status = { status: 'connected', connected: true, base_url_host: 'api.crynux-as.xyz', connected_at: null, validated_at: null }

function setup(onConnected = vi.fn()) {
  render(<ToastProvider><ConnectKeyForm onConnected={onConnected} /></ToastProvider>)
  return { onConnected, key: screen.getByLabelText(/Crynux API key/i) as HTMLInputElement, url: screen.getByLabelText(/Base URL/i) as HTMLInputElement }
}

beforeEach(() => { localStorage.clear(); sessionStorage.clear() })
afterEach(() => vi.unstubAllGlobals())

describe('ConnectKeyForm', () => {
  it('uses a password-style input with autofill and spellcheck turned off', () => {
    const { key } = setup()
    expect(key.type).toBe('password')
    expect(key.getAttribute('autocomplete')).toBe('off')
    expect(key.getAttribute('spellcheck')).toBe('false')
  })

  it('cannot be submitted until both fields are filled', async () => {
    setup()
    const btn = screen.getByRole('button', { name: /connect/i })
    expect(btn).toBeDisabled()
    await userEvent.type(screen.getByLabelText(/Crynux API key/i), SECRET)
    expect(btn).toBeDisabled()
    await userEvent.type(screen.getByLabelText(/Base URL/i), URL_)
    expect(btn).toBeEnabled()
  })

  it('empties the key field the moment it is submitted, before the server answers', async () => {
    let release!: () => void
    const gate = new Promise<void>((r) => { release = r })
    const fetchStub = vi.fn(async () => { await gate; return new Response(JSON.stringify(status), { status: 200, headers: { 'Content-Type': 'application/json' } }) })
    vi.stubGlobal('fetch', fetchStub)
    const { key, url, onConnected } = setup()
    await userEvent.type(key, SECRET)
    await userEvent.type(url, URL_)
    await userEvent.click(screen.getByRole('button', { name: /connect/i }))
    await waitFor(() => expect(fetchStub).toHaveBeenCalledTimes(1))
    expect(key.value).toBe('')                                 // request still in flight, key already gone from the page
    expect(document.body.innerHTML).not.toContain(SECRET)
    release()
    await waitFor(() => expect(onConnected).toHaveBeenCalledWith(status))
    expect(url.value).toBe('')
  })

  it('sends the key once, in the body of a PUT, and nowhere else', async () => {
    const api = mockApi({ '/api/credentials': status })
    const { key, url } = setup()
    await userEvent.type(key, SECRET)
    await userEvent.type(url, URL_)
    await userEvent.click(screen.getByRole('button', { name: /connect/i }))
    await waitFor(() => expect(api.calls.length).toBe(1))
    const [call] = api.calls
    expect(call.url).toBe('/api/credentials')
    expect(call.init?.method).toBe('PUT')
    expect(JSON.parse(String(call.init?.body))).toEqual({ api_key: SECRET, base_url: URL_ })
    expect(call.url).not.toContain(SECRET)
  })

  it('never writes the key to browser storage', async () => {
    const setItem = vi.spyOn(Storage.prototype, 'setItem')
    mockApi({ '/api/credentials': status })
    const { key, url, onConnected } = setup()
    await userEvent.type(key, SECRET)
    await userEvent.type(url, URL_)
    await userEvent.click(screen.getByRole('button', { name: /connect/i }))
    await waitFor(() => expect(onConnected).toHaveBeenCalled())
    expect(setItem).not.toHaveBeenCalled()
    expect(JSON.stringify({ ...localStorage })).not.toContain(SECRET)
    expect(JSON.stringify({ ...sessionStorage })).not.toContain(SECRET)
    setItem.mockRestore()
  })

  it('shows Crynux\'s precise rejection, keeps the key cleared, and does not report success', async () => {
    mockApi({ '/api/credentials': () => new Response(JSON.stringify({ error: { code: 'invalid_crynux_key', category: 'validation_error', message: 'Crynux rejected this API key. Check that you copied the full key and the matching Base URL.', hint: 'Copy the API key and Base URL again from your Crynux AS dashboard.' } }), { status: 422, headers: { 'Content-Type': 'application/json' } }) })
    const { key, url, onConnected } = setup()
    await userEvent.type(key, SECRET)
    await userEvent.type(url, URL_)
    await userEvent.click(screen.getByRole('button', { name: /connect/i }))
    expect(await screen.findByText(/Crynux rejected this API key/)).toBeInTheDocument()
    expect(screen.getByText(/Copy the API key and Base URL again/)).toBeInTheDocument()
    expect(onConnected).not.toHaveBeenCalled()
    expect(key.value).toBe('')
    expect(url.value).toBe(URL_)                               // the URL is kept so only the key must be pasted again
    expect(document.body.innerHTML).not.toContain(SECRET)
    expect(screen.getByText(/key field was cleared/i)).toBeInTheDocument()
  })
})
