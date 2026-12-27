import { vi } from 'vitest'
import type { Generation } from '@/lib/types'

export function gen(over: Partial<Generation> = {}): Generation {
  return {
    id: 'abc12345def', kind: 'image', mode: 't2i', prompt: 'a red cup', negative_prompt: null, model: 'Qwen/Qwen-Image-2.1',
    status: 'completed', phase: 'success', crynux_task_id: 'task-1', error_code: null, error_message: null, media_count: 1,
    media: [{ index: 0, mime: 'image/png', size_bytes: 1000, width: 64, height: 64, duration: null, url: '/api/generations/abc12345def/media/0/file', download_url: '/api/generations/abc12345def/media/0/file?download=1' }],
    source_generation_id: null, prompt_id: null, is_experiment: false, created_at: '2026-12-01T10:00:00Z', submitted_at: null,
    completed_at: '2026-12-01T10:00:05Z', duration_seconds: 5, ...over,
  }
}

type Route = unknown | ((url: string, init?: RequestInit) => unknown)

/** Replace fetch with a small router. Unmatched URLs fail the test loudly. */
export function mockApi(routes: Record<string, Route>) {
  const calls: { url: string; init?: RequestInit }[] = []
  const fn = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
    const url = String(input)
    calls.push({ url, init })
    const key = Object.keys(routes).find((k) => url.startsWith(k))
    if (!key) throw new Error(`Unmocked request: ${init?.method ?? 'GET'} ${url}`)
    const r = routes[key]
    const body = typeof r === 'function' ? (r as (u: string, i?: RequestInit) => unknown)(url, init) : r
    if (body instanceof Response) return body
    return new Response(JSON.stringify(body), { status: 200, headers: { 'Content-Type': 'application/json' } })
  })
  vi.stubGlobal('fetch', fn)
  return { fn, calls }
}

export const catalog = (kind: 'image' | 'video', models: { id: string; capabilities: string[]; unsupported_reason?: string | null }[]) => ({
  kind, source: 'live', error: null,
  models: models.map((m) => ({ ...m, kind, source: 'live', variants: [{ min_vram: 24 }], capabilities_source: 'docs', negative_prompt: true, task_defaults: {}, pipeline_args: null })),
})


export const PNG_HEAD = [0x89, 0x50, 0x4e, 0x47, 0x0d, 0x0a, 0x1a, 0x0a]

/** A file of exactly `size` bytes that starts with the given magic bytes (the studio decides by content, not name or type). */
export function fileOf(size: number, head: number[] = PNG_HEAD, name = 'pic.png', type = 'image/png'): File {
  const bytes = new Uint8Array(size)
  bytes.set(head.slice(0, size))
  return new File([bytes], name, { type })
}
export const pngFile = (size: number, name = 'pic.png') => fileOf(size, PNG_HEAD, name, 'image/png')
export const MP4_HEAD = [0, 0, 0, 0x18, 0x66, 0x74, 0x79, 0x70, 0x6d, 0x70, 0x34, 0x32]

export const upload = (over: Record<string, unknown> = {}) => ({
  id: 'up1', kind: 'image', filename: 'pic.png', mime: 'image/png', size_bytes: 1000, width: 8, height: 8, url: '/api/uploads/up1/file', ...over,
})

export const ALL_CAPS = ['t2v', 'i2v', 'flf2v', 'keyframes', 'r2v', 'v2v', 'animate', 'a2v']
