import { describe, expect, it, vi } from 'vitest'
import { fireEvent, render, screen } from '@testing-library/react'
import { CreationCard, MediaThumb, StatusBadge } from './common'
import { gen } from '@/test/helpers'

describe('StatusBadge', () => {
  it.each([['pending', 'Pending'], ['queued', 'Queued'], ['processing', 'Processing'], ['completed', 'Completed'], ['failed', 'Failed']] as const)('%s', (s, label) => {
    render(<StatusBadge status={s} />)
    expect(screen.getByText(label)).toBeInTheDocument()
  })
})

describe('MediaThumb', () => {
  it('shows the image for a completed creation', () => {
    render(<div style={{ height: 100 }}><MediaThumb g={gen()} /></div>)
    expect(screen.getByRole('img')).toHaveAttribute('src', '/api/generations/abc12345def/media/0/file')
  })
  it('replaces a broken image with a "File missing" placeholder', () => {
    render(<MediaThumb g={gen()} />)
    fireEvent.error(screen.getByRole('img'))
    expect(screen.getByText('File missing')).toBeInTheDocument()
    expect(screen.queryByRole('img')).toBeNull()
  })
  it('never shows media for a failed job', () => {
    render(<MediaThumb g={gen({ status: 'failed', media: [], media_count: 0 })} />)
    expect(screen.getByText('No output')).toBeInTheDocument()
  })
  it('labels running jobs', () => {
    render(<MediaThumb g={gen({ status: 'processing', media: [] })} />)
    expect(screen.getByText('Generating')).toBeInTheDocument()
  })
})

describe('CreationCard', () => {
  it('shows prompt, model, status and opens on click', () => {
    const open = vi.fn()
    render(<CreationCard g={gen({ is_experiment: true })} onOpen={open} />)
    expect(screen.getByText('a red cup')).toBeInTheDocument()
    expect(screen.getByText('Qwen-Image-2.1')).toBeInTheDocument()
    expect(screen.getByText('Completed')).toBeInTheDocument()
    expect(screen.getByText('Experiment')).toBeInTheDocument()
    fireEvent.click(screen.getByRole('button'))
    expect(open).toHaveBeenCalledWith('abc12345def')
  })
})
