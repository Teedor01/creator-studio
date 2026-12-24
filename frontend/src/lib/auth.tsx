import { createContext, useCallback, useContext, useEffect, useMemo, useRef, useState } from 'react'
import type { ReactNode } from 'react'
import { ApiError, api, errorMessage, setCsrfToken, setReauthHandler } from '@/lib/api'
import { getWebApp } from '@/lib/telegram'
import type { AuthUser, CredentialStatus, SessionInfo } from '@/lib/types'

export type AuthPhase = 'loading' | 'ready' | 'signed_out' | 'error'
export type AuthMode = 'web' | 'miniapp'

interface AuthContextValue {
  phase: AuthPhase
  mode: AuthMode
  user: AuthUser | null
  credential: CredentialStatus | null
  message: string | null
  retry: () => void
  /** Re-read the signed-in user's connection status (after connecting, replacing or removing a key). */
  refresh: () => Promise<void>
  logout: () => Promise<void>
}

const AuthContext = createContext<AuthContextValue | null>(null)

export function useAuth(): AuthContextValue {
  const ctx = useContext(AuthContext)
  if (!ctx) throw new Error('useAuth must be used inside <AuthProvider>')
  return ctx
}

interface AuthConfig { telegram: boolean; dev: boolean; production: boolean; bot_username: string | null }

/**
 * Establish a session.
 *  - Mini App: always sign in with the signed launch data Telegram provides, even if a cookie exists (a shared browser
 *    could hold another person's session). The backend validates the signature; the browser never states who it is.
 *  - Web: reuse an existing session; otherwise use development sign-in if (and only if) the server offers it.
 */
async function establish(mode: AuthMode): Promise<SessionInfo | null> {
  if (mode === 'miniapp') {
    const wa = getWebApp()
    if (!wa) throw new ApiError('Open the studio from the Telegram bot to sign in.', 'not_in_telegram', 0)
    return api.post<SessionInfo>('/api/auth/telegram', { init_data: wa.initData })
  }
  try {
    return await api.get<SessionInfo>('/api/auth/session')
  } catch (e) {
    if (!(e instanceof ApiError && e.status === 401)) throw e
  }
  const cfg = await api.get<AuthConfig>('/api/auth/config')
  return cfg.dev ? api.post<SessionInfo>('/api/auth/dev', {}) : null
}

export function AuthProvider({ mode = 'web', children }: { mode?: AuthMode; children: ReactNode }) {
  const [phase, setPhase] = useState<AuthPhase>('loading')
  const [session, setSession] = useState<SessionInfo | null>(null)
  const [message, setMessage] = useState<string | null>(null)
  const alive = useRef(true)

  const apply = useCallback((s: SessionInfo | null) => {
    setSession(s)
    setCsrfToken(s?.csrf_token ?? null)
    setPhase(s ? 'ready' : 'signed_out')
    setMessage(s ? null : mode === 'miniapp' ? 'Open the studio from the Telegram bot to sign in.' : 'Sign in is required. Open the studio from the Telegram bot.')
  }, [mode])

  const signIn = useCallback(async () => {
    setPhase('loading')
    try {
      const s = await establish(mode)
      if (alive.current) apply(s)
    } catch (e) {
      if (!alive.current) return
      setSession(null)
      setCsrfToken(null)
      setMessage(errorMessage(e))
      setPhase(e instanceof ApiError && (e.status === 401 || e.code === 'not_in_telegram') ? 'signed_out' : 'error')
    }
  }, [mode, apply])

  useEffect(() => {
    alive.current = true
    void signIn()
    return () => { alive.current = false }
  }, [signIn])

  // If the session expires while the app is open, sign in again once (Telegram provides fresh launch data to validate).
  useEffect(() => {
    setReauthHandler(async () => {
      try { apply(await establish(mode)); return true } catch { return false }
    })
    return () => setReauthHandler(null)
  }, [mode, apply])

  const refresh = useCallback(async () => {
    const s = await api.get<SessionInfo>('/api/auth/session')
    apply(s)
  }, [apply])

  const logout = useCallback(async () => {
    try { await api.post('/api/auth/logout') } catch { /* the cookie is cleared server side even if this fails */ }
    setCsrfToken(null)
    setSession(null)
    setPhase('signed_out')
    setMessage('You have been signed out.')
  }, [])

  const value = useMemo<AuthContextValue>(() => ({
    phase, mode, user: session?.user ?? null, credential: session?.credential ?? null, message, retry: () => void signIn(), refresh, logout,
  }), [phase, mode, session, message, signIn, refresh, logout])

  return <AuthContext.Provider value={value}>{children}</AuthContext.Provider>
}
