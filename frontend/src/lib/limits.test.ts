import { describe, expect, it } from 'vitest'
import { MAX_IMAGE_BYTES, describeBytes, imageTooLargeMessage, maxImageBytesText } from './limits'

describe('the shared image limit', () => {
  it('is exactly 1000 bytes (not 1000 KB, not 1 MB)', () => {
    expect(MAX_IMAGE_BYTES).toBe(1000)
    expect(maxImageBytesText()).toBe('1,000 bytes')
  })
})

describe('size descriptions (identical to the backend wording)', () => {
  it.each([
    [1, '1 bytes'], [999, '999 bytes'], [1000, '1,000 bytes'], [1001, '1,001 bytes'], [1023, '1,023 bytes'],
    [1024, '1 KB (1,024 bytes)'], [250880, '245 KB (250,880 bytes)'], [2560, '2 KB (2,560 bytes)'], [1536, '2 KB (1,536 bytes)'],
    [1468006, '1.4 MB (1,468,006 bytes)'],
  ])('%i -> %s', (bytes, text) => expect(describeBytes(bytes)).toBe(text))
})

describe('the rejection message', () => {
  it('matches the specified wording exactly', () => {
    expect(imageTooLargeMessage(250880)).toBe('This image is 245 KB (250,880 bytes). Crynux allows a maximum of 1,000 bytes. Please choose a smaller image before continuing.')
    expect(imageTooLargeMessage(1001)).toBe('This image is 1,001 bytes. Crynux allows a maximum of 1,000 bytes. Please choose a smaller image before continuing.')
  })
  it('can name a different subject', () => {
    expect(imageTooLargeMessage(5000, 'This file')).toMatch(/^This file is 5 KB \(5,000 bytes\)\./)
  })
})
