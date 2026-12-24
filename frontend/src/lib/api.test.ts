import { afterEach, describe, expect, it, vi } from 'vitest'
import { ApiError, api, downloadFile, errorMessage, toErrorInfo } from './api'

afterEach(() => vi.unstubAllGlobals())
const json = (body: unknown, status = 200) => new Response(JSON.stringify(body), { status, headers: { 'Content-Type': 'application/json' } })

describe('api client', () => {
  it('returns parsed JSON', async () => {
    vi.stubGlobal('fetch', vi.fn(async () => json({ ok: 1 })))
    expect(await api.get('/api/x')).toEqual({ ok: 1 })
  })
  it('turns backend errors into readable ApiErrors', async () => {
    vi.stubGlobal('fetch', vi.fn(async () => json({ error: { code: 'credits', message: 'Not enough credits.' } }, 402)))
    const e: any = await api.post('/api/x', {}).catch((x) => x)
    expect(e).toBeInstanceOf(ApiError)
    expect(e).toMatchObject({ message: 'Not enough credits.', code: 'credits', status: 402 })
  })
  it('explains an unreachable backend', async () => {
    vi.stubGlobal('fetch', vi.fn(async () => { throw new TypeError('Failed to fetch') }))
    const e: any = await api.get('/api/x').catch((x) => x)
    expect(e.code).toBe('network')
    expect(errorMessage(e)).toMatch(/Cannot reach the studio backend/)
  })
  it('survives a non-JSON error body', async () => {
    vi.stubGlobal('fetch', vi.fn(async () => new Response('<html>oops</html>', { status: 502 })))
    const e: any = await api.get('/api/x').catch((x) => x)
    expect(e.message).toMatch(/HTTP 502/)
  })
  it('handles 204 and sends JSON bodies', async () => {
    const f = vi.fn(async () => new Response(null, { status: 204 }))
    vi.stubGlobal('fetch', f)
    await api.put('/api/x', { a: 1 })
    expect((f.mock.calls[0] as unknown as [string, RequestInit])[1].body).toBe('{"a":1}')
    expect(await api.del('/api/x')).toBeUndefined()
  })
  it('uploads files as multipart form data', async () => {
    const f = vi.fn(async () => json({ id: 'u1' }, 201))
    vi.stubGlobal('fetch', f)
    await api.upload(new File(['x'], 'a.png', { type: 'image/png' }))
    const init = (f.mock.calls[0] as unknown as [string, RequestInit])[1]
    expect(init.body).toBeInstanceOf(FormData)
    expect((init.headers as unknown)).toBeUndefined()                // the browser sets the multipart boundary itself
  })
})

describe('structured errors', () => {
  it('keeps every field of the backend error envelope', async () => {
    vi.stubGlobal('fetch', vi.fn(async () => json({ error: { code: 'invalid_request', category: 'validation_error', message: 'Invalid request: width: Input should be less than or equal to 3840 (got 5000)', field: 'width', hint: 'Correct the value.', details: [{ field: 'width' }], upstream_status: 400, upstream_message: 'x' } }, 422)))
    const e: any = await api.post('/api/generations/images', {}).catch((x) => x)
    expect(e.message).toBe('Invalid request: width: Input should be less than or equal to 3840 (got 5000)')
    expect(e.info).toMatchObject({ category: 'validation_error', field: 'width', hint: 'Correct the value.', upstream_status: 400, status: 422, code: 'invalid_request' })
    expect(toErrorInfo(e)).toBe(e.info)
  })
  it('a server error without an envelope still reports the status', async () => {
    vi.stubGlobal('fetch', vi.fn(async () => new Response('Internal Server Error', { status: 500, statusText: 'Internal Server Error' })))
    const e: any = await api.get('/api/x').catch((x) => x)
    expect(e.message).toMatch(/HTTP 500 Internal Server Error/)
    expect(e.info.category).toBe('internal_error')
  })
  it('plain Errors are normalised too', () => {
    expect(toErrorInfo(new Error('boom'))).toMatchObject({ message: 'boom', category: 'internal_error' })
  })
})

describe('downloadFile', () => {
  it('reports the backend reason when the file cannot be downloaded', async () => {
    vi.stubGlobal('fetch', vi.fn(async () => json({ error: { code: 'not_found', message: 'The file is missing from disk.' } }, 404)))
    const e: any = await downloadFile('/api/x/file', 'a.png').catch((x) => x)
    expect(e.message).toBe('Download failed: The file is missing from disk.')
    expect(e.status).toBe(404)
  })
  it('reports a backend that cannot be reached', async () => {
    vi.stubGlobal('fetch', vi.fn(async () => { throw new TypeError('Failed to fetch') }))
    const e: any = await downloadFile('/api/x/file', 'a.png').catch((x) => x)
    expect(e.message).toMatch(/^Download failed: Cannot reach the studio backend/)
  })
  it('saves the file under the name the backend gives it', async () => {
    vi.stubGlobal('fetch', vi.fn(async () => new Response(new Blob(['x']), { status: 200, headers: { 'content-disposition': 'attachment; filename="crynux-abc-1.png"' } })))
    const clicked: string[] = []
    const orig = document.createElement.bind(document)
    vi.spyOn(document, 'createElement').mockImplementation((tag: string) => {
      const el = orig(tag)
      if (tag === 'a') el.click = () => { clicked.push((el as HTMLAnchorElement).download) }
      return el
    })
    await downloadFile('/api/x/file', 'fallback.png')
    expect(clicked).toEqual(['crynux-abc-1.png'])
    vi.restoreAllMocks()
  })
})
