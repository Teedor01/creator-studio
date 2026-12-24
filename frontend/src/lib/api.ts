import type { ErrorInfo } from './types'

export class ApiError extends Error {
  code: string
  status: number
  info: ErrorInfo
  constructor(message: string, code = 'error', status = 0, info?: Partial<ErrorInfo>) {
    super(message)
    this.code = code
    this.status = status
    this.info = { ...info, message, code, status: status || undefined }
  }
}

const BASE = (import.meta.env.VITE_API_BASE as string | undefined) ?? ''

const NETWORK_MESSAGE = 'Cannot reach the studio backend. Make sure it is running on port 8000.'

function errorFrom(res: Response, data: any): ApiError {
  const e = data?.error
  if (e && typeof e.message === 'string') {
    return new ApiError(e.message, e.code ?? 'error', res.status, { ...e, status: res.status })
  }
  const detail = typeof data?.detail === 'string' ? ` ${data.detail}` : ''
  return new ApiError(`The studio backend answered with an error (HTTP ${res.status} ${res.statusText || ''}).${detail}`.replace(/\s+\./, '.'), 'http_error', res.status, {
    category: res.status >= 500 ? 'internal_error' : 'api_error',
  })
}

// The CSRF token lives in memory only (never in localStorage or sessionStorage). It is issued with the session and is
// sent as a header on every state-changing request; the session itself is an HttpOnly cookie the page cannot read.
let csrfToken: string | null = null
let reauth: (() => Promise<boolean>) | null = null
export const setCsrfToken = (token: string | null) => { csrfToken = token }
export const setReauthHandler = (fn: (() => Promise<boolean>) | null) => { reauth = fn }

const CREDENTIALS: RequestCredentials = BASE ? 'include' : 'same-origin'

async function request<T>(method: string, path: string, body?: unknown, form?: FormData, retried = false): Promise<T> {
  let res: Response
  const headers: Record<string, string> = {}
  if (body !== undefined) headers['Content-Type'] = 'application/json'
  if (method !== 'GET' && csrfToken) headers['X-CSRF-Token'] = csrfToken
  try {
    res = await fetch(BASE + path, {
      method,
      headers: Object.keys(headers).length ? headers : undefined,
      credentials: CREDENTIALS,
      body: form ?? (body !== undefined ? JSON.stringify(body) : undefined),
    })
  } catch {
    throw new ApiError(NETWORK_MESSAGE, 'network', 0, { category: 'network_error' })
  }
  if (res.status === 204) return undefined as T
  let data: any = null
  try {
    data = await res.json()
  } catch {
    /* non-JSON response */
  }
  if (res.status === 401 && !retried && reauth && !path.startsWith('/api/auth/') && data?.error?.code === 'not_authenticated') {
    if (await reauth()) return request<T>(method, path, body, form, true)      // the session expired: sign in again once, then retry
  }
  if (!res.ok) throw errorFrom(res, data)
  return data as T
}

export const api = {
  get: <T,>(path: string) => request<T>('GET', path),
  post: <T,>(path: string, body?: unknown) => request<T>('POST', path, body ?? {}),
  put: <T,>(path: string, body: unknown) => request<T>('PUT', path, body),
  del: (path: string) => request<void>('DELETE', path),
  upload: <T,>(file: File) => {
    const form = new FormData()
    form.append('file', file)
    return request<T>('POST', '/api/uploads', undefined, form)
  },
}

export const errorMessage = (e: unknown) => (e instanceof Error ? e.message : String(e))

/** Normalise anything thrown into structured error info for display. */
export function toErrorInfo(e: unknown): ErrorInfo {
  if (e instanceof ApiError) return e.info
  return { message: errorMessage(e), category: 'internal_error' }
}

/** Download a media file. Errors (for example a missing file) are reported with the backend's actual message. */
export async function downloadFile(url: string, fallbackName: string): Promise<void> {
  let res: Response
  try {
    res = await fetch(BASE + url, { credentials: CREDENTIALS })
  } catch {
    throw new ApiError(`Download failed: ${NETWORK_MESSAGE}`, 'network', 0, { category: 'network_error' })
  }
  if (!res.ok) {
    let data: any = null
    try {
      data = await res.json()
    } catch {
      /* not JSON */
    }
    const err = errorFrom(res, data)
    throw new ApiError(`Download failed: ${err.message}`, err.code, err.status, err.info)
  }
  const blob = await res.blob()
  const match = /filename="?([^";]+)"?/i.exec(res.headers.get('content-disposition') ?? '')
  const link = document.createElement('a')
  link.href = URL.createObjectURL(blob)
  link.download = match?.[1] ?? fallbackName
  document.body.appendChild(link)
  link.click()
  link.remove()
  window.setTimeout(() => URL.revokeObjectURL(link.href), 5000)
}
