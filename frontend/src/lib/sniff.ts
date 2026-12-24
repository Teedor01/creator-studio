export type FileKind = 'image' | 'video' | 'audio'

/** Read the first bytes of a file. Works in browsers and in jsdom. */
export function readHead(file: Blob, length = 16): Promise<Uint8Array> {
  return new Promise((resolve, reject) => {
    const reader = new FileReader()
    reader.onload = () => resolve(new Uint8Array(reader.result as ArrayBuffer))
    reader.onerror = () => reject(reader.error ?? new Error('Could not read the file.'))
    reader.readAsArrayBuffer(file.slice(0, length))
  })
}

const ascii = (b: Uint8Array, from: number, to: number) => String.fromCharCode(...b.slice(from, to))

/** Decide what a file really is from its first bytes. The file name and declared type are ignored. */
export function sniffKind(b: Uint8Array): FileKind | null {
  if (b.length >= 8 && b[0] === 0x89 && ascii(b, 1, 4) === 'PNG') return 'image'
  if (b.length >= 3 && b[0] === 0xff && b[1] === 0xd8 && b[2] === 0xff) return 'image'
  if (b.length >= 12 && ascii(b, 0, 4) === 'RIFF' && ascii(b, 8, 12) === 'WEBP') return 'image'
  if (b.length >= 12 && ascii(b, 4, 8) === 'ftyp') return ['M4A ', 'M4B '].includes(ascii(b, 8, 12)) ? 'audio' : 'video'
  if (b.length >= 4 && b[0] === 0x1a && b[1] === 0x45 && b[2] === 0xdf && b[3] === 0xa3) return 'video'
  if (b.length >= 12 && ascii(b, 0, 4) === 'RIFF' && ascii(b, 8, 12) === 'WAVE') return 'audio'
  if (b.length >= 3 && (ascii(b, 0, 3) === 'ID3' || (b[0] === 0xff && [0xfb, 0xf3, 0xf2].includes(b[1])))) return 'audio'
  if (b.length >= 4 && (ascii(b, 0, 4) === 'OggS' || ascii(b, 0, 4) === 'fLaC')) return 'audio'
  return null
}
