// The Crynux image size limit comes from ONE shared file that the backend reads too.
// To change it, edit shared/limits.json, restart the backend and rebuild the frontend.
import limits from '../../../shared/limits.json'

export const MAX_IMAGE_BYTES: number = limits.max_image_bytes

const n = (v: number) => v.toLocaleString('en-US')

// Python rounds halves to even; do the same so the studio and the backend print identical messages.
function roundHalfEven(x: number): number {
  const f = Math.floor(x)
  const diff = x - f
  if (diff !== 0.5) return Math.round(x)
  return f % 2 === 0 ? f : f + 1
}

/** '1,001 bytes', '245 KB (250,880 bytes)', '1.4 MB (1,468,006 bytes)'. */
export function describeBytes(bytes: number): string {
  if (bytes < 1024) return `${n(bytes)} bytes`
  if (bytes < 1024 * 1024) return `${n(roundHalfEven(bytes / 1024))} KB (${n(bytes)} bytes)`
  return `${(bytes / 1024 / 1024).toFixed(1)} MB (${n(bytes)} bytes)`
}

export function imageTooLargeMessage(bytes: number, subject = 'This image'): string {
  return `${subject} is ${describeBytes(bytes)}. Crynux allows a maximum of ${n(MAX_IMAGE_BYTES)} bytes. Please choose a smaller image before continuing.`
}

export const maxImageBytesText = () => `${n(MAX_IMAGE_BYTES)} bytes`
