import { useCallback, useEffect, useRef, useState } from 'react'
import { useSearchParams } from 'react-router-dom'
import { api } from './api'
import type { ConfigStatus, ModelsResponse } from './types'

interface FetchOptions<T> {
  /** Milliseconds between refreshes, or null to stop. Receives the latest data. */
  interval?: (data: T | null) => number | null
}

export function useFetch<T>(fn: () => Promise<T>, deps: unknown[], opts: FetchOptions<T> = {}) {
  const [data, setData] = useState<T | null>(null)
  const [error, setError] = useState<Error | null>(null)
  const [loading, setLoading] = useState(true)
  const fnRef = useRef(fn)
  fnRef.current = fn
  const intervalRef = useRef(opts.interval)
  intervalRef.current = opts.interval
  const dataRef = useRef<T | null>(null)
  const alive = useRef(true)
  const timer = useRef<number | undefined>(undefined)

  const load = useCallback(async (): Promise<boolean> => {
    try {
      const d = await fnRef.current()
      if (!alive.current) return true
      dataRef.current = d
      setData(d)
      setError(null)
      return true
    } catch (e) {
      if (alive.current) setError(e as Error)
      return false
    } finally {
      if (alive.current) setLoading(false)
    }
  }, [])

  useEffect(() => {
    alive.current = true
    dataRef.current = null
    setLoading(true)
    const tick = async () => {
      const ok = await load()
      if (!alive.current) return
      let ms = intervalRef.current?.(dataRef.current) ?? null
      // Nothing loaded yet and the request failed (backend down?): keep retrying so the page heals itself.
      if (!ok && dataRef.current === null) ms = Math.min(ms ?? 3000, 3000)
      if (ms) timer.current = window.setTimeout(tick, ms)
    }
    tick()
    return () => {
      alive.current = false
      window.clearTimeout(timer.current)
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, deps)

  const reload = useCallback(() => {
    window.clearTimeout(timer.current)
    void (async () => {
      const ok = await load()
      let ms = intervalRef.current?.(dataRef.current) ?? null
      if (!ok && dataRef.current === null) ms = Math.min(ms ?? 3000, 3000)
      if (alive.current && ms) timer.current = window.setTimeout(() => void reload(), ms)
    })()
  }, [load])

  return { data, error, loading, reload }
}

export function useModels() {
  return useFetch<ModelsResponse>(() => api.get('/api/models'), [])
}

export function useConfigStatus() {
  return useFetch<ConfigStatus>(() => api.get('/api/config/status'), [])
}

export function useNow(active: boolean, ms = 1000) {
  const [now, setNow] = useState(() => Date.now())
  useEffect(() => {
    if (!active) return
    const t = window.setInterval(() => setNow(Date.now()), ms)
    return () => window.clearInterval(t)
  }, [active, ms])
  return now
}

/** Keeps a job id in the URL (?job=...) so a browser refresh does not orphan a running generation. */
export function useJobParam(): [string | null, (id: string | null) => void] {
  const [params, setParams] = useSearchParams()
  const id = params.get('job')
  const set = useCallback(
    (next: string | null) =>
      setParams(
        (prev) => {
          const p = new URLSearchParams(prev)
          if (next) p.set('job', next)
          else p.delete('job')
          return p
        },
        { replace: true, state: null },
      ),
    [setParams],
  )
  return [id, set]
}

export function useBackendHealth() {
  const { error } = useFetch(() => api.get<{ status: string }>('/api/health'), [], { interval: (d) => (d ? 4000 : 2000) })
  return { down: !!error }
}
