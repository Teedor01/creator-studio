import { describe, expect, it } from 'vitest'
import { readHead, sniffKind } from './sniff'
import { MP4_HEAD, PNG_HEAD, fileOf } from '@/test/helpers'

const b = (...x: number[]) => new Uint8Array(x)
const text = (s: string) => new Uint8Array([...s].map((c) => c.charCodeAt(0)))

describe('sniffKind decides from the bytes, never the name', () => {
  it('images', () => {
    expect(sniffKind(b(...PNG_HEAD))).toBe('image')
    expect(sniffKind(b(0xff, 0xd8, 0xff, 0xe0, 0, 0))).toBe('image')
    expect(sniffKind(text('RIFF....WEBPVP8 '))).toBe('image')
  })
  it('video and audio', () => {
    expect(sniffKind(b(...MP4_HEAD))).toBe('video')
    expect(sniffKind(b(0x1a, 0x45, 0xdf, 0xa3, 0))).toBe('video')
    expect(sniffKind(text('RIFF....WAVEfmt '))).toBe('audio')
    expect(sniffKind(text('ID3\u0004\u0000'))).toBe('audio')
    expect(sniffKind(text('OggS....'))).toBe('audio')
    expect(sniffKind(text('fLaC....'))).toBe('audio')
  })
  it('unknown content is not guessed', () => {
    expect(sniffKind(text('hello world, not media'))).toBeNull()
    expect(sniffKind(new Uint8Array())).toBeNull()
  })
  it('reads the head of a real File regardless of its name or declared type', async () => {
    const f = fileOf(2000, PNG_HEAD, 'notes.txt', 'text/plain')
    expect(sniffKind(await readHead(f))).toBe('image')
  })
})
