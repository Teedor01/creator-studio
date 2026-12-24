import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { MemoryRouter } from 'react-router-dom'
import { AuthProvider } from './auth'
import { api, setCsrfToken } from './api'
import AuthGate from '@/components/AuthGate'
import { ToastProvider } from '@/components/ui/toast'
import { mockApi } from '@/test/helpers'

const connected = { status: 'connected', connected: true, base_url_host: 'api.crynux-as.xyz', connected_at: null, validated_at: null }
const notConnected = { status: 'not_connected', connected: false, base_url_host: null, connected_at: null, validated_at: null }
const session = (credential = connected) => ({ user: { id: 'u1', display_name: 'Ada', provider: 'telegram', telegram_username: 'ada' }, csrf_token: 'csrf-123', credential })
const json = (body: unknown, status = 200) => new Response(JSON.stringify(body), { status, headers: { 'Content-Type': 'application/json' } })
const notAuth = () => json({ error: { code: 'not_authenticated', message: 'Sign in to continue.' } }, 401)

function mount(mode: 'web' | 'miniapp') {
  return render(<MemoryRouter><ToastProvider><AuthProvider mode={mode}><AuthGate><p>THE STUDIO</p></AuthGate></AuthProvider></ToastProvider></MemoryRouter>)
}
const withTelegram = (initData: string) => { window.Telegram = { WebApp: { initData, version: '8', platform: 'x', colorScheme: 'dark', themeParams: {}, viewportHeight: 1, viewportStableHeight: 1, ready() {}, expand() {}, close: vi.fn(), onEvent() {}, offEvent() {} } } }

beforeEach(() => { localStorage.clear(); sessionStorage.clear() })
afterEach(() => { delete window.Telegram; setCsrfToken(null); vi.unstubAllGlobals() })

describe('web mode', () => {
  it('reuses an existing session and shows the studio when a key is connected', async () => {
    mockApi({ '/api/auth/session': session() })
    mount('web')
    expect(await screen.findByText('THE STUDIO')).toBeInTheDocument()
  })

  it('uses development sign-in only if the server offers it', async () => {
    const m = mockApi({ '/api/auth/session': notAuth, '/api/auth/config': { telegram: false, dev: true, production: false, bot_username: null }, '/api/auth/dev': session() })
    mount('web')
    expect(await screen.findByText('THE STUDIO')).toBeInTheDocument()
    expect(m.calls.map((c) => c.url)).toContain('/api/auth/dev')
  })

  it('asks the person to open it from Telegram when no sign-in is offered', async () => {
    const m = mockApi({ '/api/auth/session': notAuth, '/api/auth/config': { telegram: true, dev: false, production: true, bot_username: 'bot' } })
    mount('web')
    expect(await screen.findByText(/Sign in required/)).toBeInTheDocument()
    expect(screen.queryByText('THE STUDIO')).not.toBeInTheDocument()
    expect(m.calls.map((c) => c.url)).not.toContain('/api/auth/dev')
  })
})

describe('Mini App mode', () => {
  it('signs in with the signed launch data and sends nothing the browser claims about identity', async () => {
    withTelegram('query_id=Q&user=%7B%22id%22%3A5%7D&auth_date=1&hash=abc')
    const m = mockApi({ '/api/auth/telegram': session() })
    mount('miniapp')
    expect(await screen.findByText('THE STUDIO')).toBeInTheDocument()
    expect(m.calls).toHaveLength(1)
    const body = JSON.parse(String(m.calls[0].init?.body))
    expect(Object.keys(body)).toEqual(['init_data'])
    expect(body.init_data).toBe('query_id=Q&user=%7B%22id%22%3A5%7D&auth_date=1&hash=abc')
  })

  it('signs in again with fresh launch data rather than trusting a leftover cookie', async () => {
    withTelegram('auth_date=1&hash=abc')
    const m = mockApi({ '/api/auth/telegram': session(), '/api/auth/session': session() })
    mount('miniapp')
    await screen.findByText('THE STUDIO')
    expect(m.calls.map((c) => c.url)).toEqual(['/api/auth/telegram'])
  })

  it('shows the server\'s precise reason when sign-in is refused, with a way to close', async () => {
    withTelegram('auth_date=1&hash=abc')
    mockApi({ '/api/auth/telegram': () => json({ error: { code: 'expired_init_data', message: 'The Telegram sign-in has expired. Close the Mini App and open it again.' } }, 401) })
    mount('miniapp')
    expect(await screen.findByText(/sign-in has expired/)).toBeInTheDocument()
    await userEvent.click(screen.getByRole('button', { name: 'Close' }))
    expect(window.Telegram!.WebApp!.close).toHaveBeenCalled()
  })

  it('does not pretend to work when opened outside Telegram', async () => {
    mockApi({})
    mount('miniapp')
    expect(await screen.findByText(/Open the studio from the Telegram bot/)).toBeInTheDocument()
  })
})

describe('onboarding gate', () => {
  it('shows the key screen, not the studio, until a key is connected', async () => {
    mockApi({ '/api/auth/session': session(notConnected as any) })
    mount('web')
    expect(await screen.findByText('Connect your Crynux account')).toBeInTheDocument()
    expect(screen.getByText(/your own Crynux API key/i)).toBeInTheDocument()
    expect(screen.queryByText('THE STUDIO')).not.toBeInTheDocument()
  })

  it('asks for a new key when Crynux rejected the stored one', async () => {
    mockApi({ '/api/auth/session': session({ ...notConnected, status: 'invalid' } as any) })
    mount('web')
    expect(await screen.findByText('Your Crynux key needs replacing')).toBeInTheDocument()
  })

  it('moves on to the studio after the key is connected', async () => {
    let connectedNow = false
    mockApi({
      '/api/auth/session': () => json(session(connectedNow ? connected : (notConnected as any))),
      '/api/credentials': () => { connectedNow = true; return connected },
    })
    mount('web')
    await userEvent.type(await screen.findByLabelText(/Crynux API key/i), 'a-valid-looking-key-123')
    await userEvent.type(screen.getByLabelText(/Base URL/i), 'https://api.crynux-as.xyz/api/tok123456/v1')
    await userEvent.click(screen.getByRole('button', { name: /Connect and continue/ }))
    expect(await screen.findByText('THE STUDIO')).toBeInTheDocument()
    expect(localStorage.length + sessionStorage.length).toBe(0)
  })
})

describe('requests', () => {
  it('sends the CSRF token on changes but not on reads, and keeps the cookie in play', async () => {
    withTelegram('auth_date=1&hash=abc')
    const m = mockApi({ '/api/auth/telegram': session(), '/api/settings': {} })
    mount('miniapp')
    await screen.findByText('THE STUDIO')
    await api.get('/api/settings')
    await api.put('/api/settings', { queue_timeout: 5 })
    const [, get, put] = m.calls
    expect((get.init?.headers as any)?.['X-CSRF-Token']).toBeUndefined()
    expect((put.init?.headers as any)['X-CSRF-Token']).toBe('csrf-123')
    expect(put.init?.credentials).toBe('same-origin')
  })

  it('signs in again once and retries when the session has expired', async () => {
    withTelegram('auth_date=1&hash=abc')
    let expired = false
    let settingsCalls = 0
    const m = mockApi({
      '/api/auth/telegram': () => { expired = false; return session() },
      '/api/settings': () => { settingsCalls++; return expired ? notAuth() : json({ ok: true }) },
    })
    mount('miniapp')
    await screen.findByText('THE STUDIO')
    expired = true
    await expect(api.get('/api/settings')).resolves.toEqual({ ok: true })
    expect(m.calls.filter((c) => c.url === '/api/auth/telegram')).toHaveLength(2)
    expect(settingsCalls).toBe(2)
  })
})
