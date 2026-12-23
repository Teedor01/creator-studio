import { afterEach, describe, expect, it, vi } from 'vitest'
import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import { useState } from 'react'
import { AssetList, Dropzone } from './Dropzone'
import { ToastProvider } from '@/components/ui/toast'
import { MP4_HEAD, fileOf, mockApi, pngFile, upload } from '@/test/helpers'
import type { Asset } from '@/lib/types'

afterEach(() => vi.unstubAllGlobals())

function Slot({ accept = 'image' as const, onValue }: { accept?: 'image' | 'any' | 'video'; onValue?: (a: Asset | null) => void }) {
  const [v, setV] = useState<Asset | null>(null)
  return <ToastProvider><Dropzone accept={accept} label="Source image" value={v} onChange={(a) => { setV(a); onValue?.(a) }} /><output data-testid="state">{v ? (v.invalid ? 'invalid' : 'valid') : 'empty'}</output></ToastProvider>
}
const input = (c: HTMLElement) => c.querySelector('input[type=file]') as HTMLInputElement
const pick = (c: HTMLElement, f: File) => fireEvent.change(input(c), { target: { files: [f] } })
const uploads = (calls: { url: string }[]) => calls.filter((x) => x.url === '/api/uploads')

describe('image size limit in the upload component', () => {
  it.each([[1000, 'accepted'], [999, 'accepted'], [1, 'accepted']])('a %i byte image is %s and uploaded', async (size) => {
    const { calls } = mockApi({ '/api/uploads': upload({ size_bytes: size }) })
    const { container } = render(<Slot />)
    pick(container, pngFile(size))
    await waitFor(() => expect(screen.getByTestId('state')).toHaveTextContent('valid'))
    expect(uploads(calls)).toHaveLength(1)
    expect(screen.queryByTestId('upload-error')).toBeNull()
  })

  it('rejects a 1001 byte image immediately, with the sizes, and never uploads it', async () => {
    const { calls } = mockApi({ '/api/uploads': upload() })
    const { container } = render(<Slot />)
    pick(container, pngFile(1001, 'edge.png'))
    const note = await screen.findByTestId('upload-error')
    expect(note).toHaveTextContent('edge.png: This image is 1,001 bytes. Crynux allows a maximum of 1,000 bytes. Please choose a smaller image before continuing.')
    expect(screen.getByTestId('state')).toHaveTextContent('invalid')
    expect(calls).toHaveLength(0)                                    // no request of any kind
  })

  it('shows the exact spec message for a 245 KB image', async () => {
    const { calls } = mockApi({ '/api/uploads': upload() })
    const { container } = render(<Slot />)
    pick(container, pngFile(250880, 'photo.png'))
    expect(await screen.findByTestId('upload-error')).toHaveTextContent('This image is 245 KB (250,880 bytes). Crynux allows a maximum of 1,000 bytes. Please choose a smaller image before continuing.')
    expect(calls).toHaveLength(0)
  })

  it('judges the real bytes: a big image named .txt with a text type is still rejected', async () => {
    const { calls } = mockApi({ '/api/uploads': upload() })
    const { container } = render(<Slot />)
    pick(container, fileOf(5000, undefined, 'tiny.txt', 'text/plain'))
    expect(await screen.findByTestId('upload-error')).toHaveTextContent(/This image is 5 KB \(5,000 bytes\)/)
    expect(calls).toHaveLength(0)
  })

  it('a large file that is not even an image is rejected for both reasons', async () => {
    mockApi({ '/api/uploads': upload() })
    const { container } = render(<Slot />)
    pick(container, fileOf(5000, [104, 101, 108, 108, 111], 'big.png', 'image/png'))
    expect(await screen.findByTestId('upload-error')).toHaveTextContent(/This file is 5 KB.*does not look like a PNG, JPEG or WebP/)
  })

  it('keeps the rejected image attached, with a one-click way to remove it and try again', async () => {
    mockApi({ '/api/uploads': upload() })
    const { container } = render(<Slot />)
    pick(container, pngFile(4000))
    await screen.findByTestId('upload-error')
    expect(screen.getByRole('img')).toBeInTheDocument()               // preview stays so you can see what was rejected
    fireEvent.click(screen.getByRole('button', { name: /Remove and choose another/ }))
    expect(screen.getByTestId('state')).toHaveTextContent('empty')
    expect(screen.queryByTestId('upload-error')).toBeNull()
    pick(container, pngFile(1000))                                    // and a valid one now works
    await waitFor(() => expect(screen.getByTestId('state')).toHaveTextContent('valid'))
  })

  it('the backend rejection is shown too, if it ever disagrees with the browser', async () => {
    mockApi({ '/api/uploads': () => new Response(JSON.stringify({ error: { code: 'image_too_large', message: 'This image is 1,000 bytes. Crynux allows a maximum of 500 bytes. Please choose a smaller image before continuing.' } }), { status: 413, headers: { 'Content-Type': 'application/json' } }) })
    const { container } = render(<Slot />)
    pick(container, pngFile(900))
    expect(await screen.findByTestId('upload-error')).toHaveTextContent('maximum of 500 bytes')
    expect(screen.getByTestId('state')).toHaveTextContent('invalid')
  })

  it('a small non-image in an image slot is sent on and the backend explains the problem', async () => {
    mockApi({ '/api/uploads': () => new Response(JSON.stringify({ error: { code: 'unsupported_file', message: "Upload rejected: That file is not a valid image. ('x.png', 28 bytes)" } }), { status: 422, headers: { 'Content-Type': 'application/json' } }) })
    const { container } = render(<Slot />)
    pick(container, fileOf(28, [104, 105], 'x.png', 'image/png'))
    expect(await screen.findByTestId('upload-error')).toHaveTextContent("Upload rejected: That file is not a valid image. ('x.png', 28 bytes)")
  })

  it('the limit applies to images only: a large video goes through', async () => {
    const { calls } = mockApi({ '/api/uploads': upload({ kind: 'video', mime: 'video/mp4', filename: 'clip.mp4', size_bytes: 50000, url: '/api/uploads/up1/file' }) })
    const { container } = render(<Slot accept="video" />)
    pick(container, fileOf(50000, MP4_HEAD, 'clip.mp4', 'video/mp4'))
    await waitFor(() => expect(screen.getByTestId('state')).toHaveTextContent('valid'))
    expect(uploads(calls)).toHaveLength(1)
  })

  it('in a mixed slot, an oversized image is rejected but a large video is not', async () => {
    const { calls } = mockApi({ '/api/uploads': upload({ kind: 'video', mime: 'video/mp4', filename: 'clip.mp4', size_bytes: 9000 }) })
    const { container } = render(<Slot accept="any" />)
    pick(container, pngFile(2000))
    await screen.findByTestId('upload-error')
    expect(calls).toHaveLength(0)
    fireEvent.click(screen.getByRole('button', { name: /Remove and choose another/ }))
    pick(container, fileOf(9000, MP4_HEAD, 'clip.mp4', 'video/mp4'))
    await waitFor(() => expect(screen.getByTestId('state')).toHaveTextContent('valid'))
    expect(uploads(calls)).toHaveLength(1)
  })

  it('a file of the wrong kind is refused locally with the reason', async () => {
    const { calls } = mockApi({ '/api/uploads': upload() })
    const { container } = render(<Slot accept="video" />)
    pick(container, pngFile(500))
    expect(await screen.findByTestId('upload-error')).toHaveTextContent('That is an image file. This slot needs a video.')
    expect(calls).toHaveLength(0)
  })

  it('tells people the limit before they pick anything', () => {
    mockApi({})
    render(<Slot />)
    expect(screen.getByText(/Images: 1,000 bytes at most/)).toBeInTheDocument()
  })
})

describe('AssetList', () => {
  it('lists a rejected image with its message and lets it be removed individually', async () => {
    mockApi({ '/api/uploads': upload() })
    function List() {
      const [items, setItems] = useState<Asset[]>([])
      return <ToastProvider><AssetList items={items} onChange={setItems} accept="image" max={4} label="Add a reference image" /><output data-testid="n">{items.length}</output></ToastProvider>
    }
    const { container } = render(<List />)
    pick(container, pngFile(3000, 'big.png'))
    expect(await screen.findByTestId('upload-error')).toHaveTextContent('big.png: This image is 3 KB (3,000 bytes)')
    expect(screen.getByTestId('n')).toHaveTextContent('1')
    fireEvent.click(screen.getByRole('button', { name: /Remove and choose another/ }))
    expect(screen.getByTestId('n')).toHaveTextContent('0')
  })
})
