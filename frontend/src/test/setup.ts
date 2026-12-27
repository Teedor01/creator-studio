import '@testing-library/jest-dom/vitest'
import { afterEach } from 'vitest'
import { cleanup } from '@testing-library/react'

afterEach(() => cleanup())

// jsdom has no layout engine
Element.prototype.scrollIntoView = () => {}
window.scrollTo = (() => {}) as typeof window.scrollTo

// jsdom lacks object URLs; browsers have them
URL.createObjectURL = (() => 'blob:mock-preview') as typeof URL.createObjectURL
URL.revokeObjectURL = (() => {}) as typeof URL.revokeObjectURL
