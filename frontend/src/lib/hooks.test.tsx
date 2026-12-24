import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { act, renderHook } from '@testing-library/react'
import { useFetch } from './hooks'

beforeEach(() => vi.useFakeTimers())
afterEach(() => vi.useRealTimers())

describe('useFetch', () => {
  it('heals itself: retries after a failure until data arrives', async () => {
    let calls = 0
    const fn = vi.fn(async () => { calls++; if (calls < 3) throw new Error('backend down'); return { ok: true } })
    const { result } = renderHook(() => useFetch(fn, []))
    await act(async () => { await vi.advanceTimersByTimeAsync(0) })
    expect(result.current.error?.message).toBe('backend down')
    expect(result.current.data).toBeNull()
    await act(async () => { await vi.advanceTimersByTimeAsync(3100) })
    await act(async () => { await vi.advanceTimersByTimeAsync(3100) })
    expect(result.current.data).toEqual({ ok: true })
    expect(result.current.error).toBeNull()
    expect(calls).toBe(3)
  })
  it('polls while the interval callback asks for it and stops when told to', async () => {
    let n = 0
    const fn = vi.fn(async () => ({ done: ++n >= 3 }))
    renderHook(() => useFetch(fn, [], { interval: (d) => (d?.done ? null : 1000) }))
    await act(async () => { await vi.advanceTimersByTimeAsync(10_000) })
    expect(fn).toHaveBeenCalledTimes(3)
  })
})
