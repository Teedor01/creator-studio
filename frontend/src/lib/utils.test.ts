import { describe, expect, it } from 'vitest'
import { formatBytes, formatClock, framesFor, shortId, snap } from './utils'

describe('framesFor', () => {
  it('matches the backend rule (4k+1 frames)', () => {
    expect(framesFor(2, 24)).toBe(49)
    expect(framesFor(5, 16)).toBe(81)
    expect(framesFor(3, 24)).toBe(73)
  })
  it('never exceeds the documented maximum', () => expect(framesFor(60, 60)).toBe(1025))
  it('always returns at least a few frames', () => expect(framesFor(0.01, 8)).toBeGreaterThanOrEqual(5))
})

describe('snap', () => {
  it('rounds to multiples of 16 and never below one step', () => {
    expect(snap(1010)).toBe(1008)
    expect(snap(832)).toBe(832)
    expect(snap(3)).toBe(16)
  })
})

describe('formatting', () => {
  it('formats a clock', () => {
    expect(formatClock(5)).toBe('00:05')
    expect(formatClock(65)).toBe('01:05')
    expect(formatClock(3725)).toBe('1:02:05')
    expect(formatClock(-4)).toBe('00:00')
  })
  it('formats bytes and ids', () => {
    expect(formatBytes(512)).toBe('512 B')
    expect(formatBytes(2048)).toBe('2 KB')
    expect(formatBytes(5 * 1024 * 1024)).toBe('5.0 MB')
    expect(formatBytes(null)).toBe('-')
    expect(shortId('abcdef123456')).toBe('abcdef12')
  })
})
