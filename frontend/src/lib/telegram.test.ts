import { afterEach, describe, expect, it, vi } from 'vitest'
import { applyTheme, applyViewport, closeMiniApp, getWebApp, isMiniApp, startTelegram } from './telegram'
import type { TgWebApp } from './telegram'

function fakeWebApp(over: Partial<TgWebApp> = {}): TgWebApp {
  return {
    initData: 'auth_date=1&hash=abc', version: '8.0', platform: 'android', colorScheme: 'dark',
    themeParams: { bg_color: '#112233', button_color: '#e9a93a', evil: 'url(javascript:alert(1))' }, viewportHeight: 700, viewportStableHeight: 640,
    ready: vi.fn(), expand: vi.fn(), close: vi.fn(), disableVerticalSwipes: vi.fn(), setHeaderColor: vi.fn(), setBackgroundColor: vi.fn(),
    onEvent: vi.fn(), offEvent: vi.fn(), ...over,
  }
}

afterEach(() => { delete window.Telegram; document.documentElement.removeAttribute('style'); document.documentElement.removeAttribute('data-tg-scheme') })

describe('Telegram integration layer', () => {
  it('is inactive outside Telegram, so the studio runs as a normal web app', () => {
    expect(getWebApp()).toBeNull()
    expect(isMiniApp()).toBe(false)
    expect(startTelegram()).toBeNull()
    expect(() => closeMiniApp()).not.toThrow()
  })

  it('does not treat the SDK object as a Telegram launch unless it carries signed launch data', () => {
    window.Telegram = { WebApp: fakeWebApp({ initData: '' }) }       // the SDK script loaded in an ordinary browser
    expect(isMiniApp()).toBe(false)
  })

  it('initialises: ready, expand, no vertical swipe-to-close, theme and viewport', () => {
    const wa = fakeWebApp()
    window.Telegram = { WebApp: wa }
    expect(startTelegram()).toBe(wa)
    expect(wa.ready).toHaveBeenCalledOnce()
    expect(wa.expand).toHaveBeenCalledOnce()
    expect(wa.disableVerticalSwipes).toHaveBeenCalledOnce()
    expect(wa.setHeaderColor).toHaveBeenCalledWith('#0e1116')
    expect(document.documentElement.dataset.tgScheme).toBe('dark')
    expect(document.documentElement.style.getPropertyValue('--app-height')).toBe('640px')
    expect(wa.onEvent).toHaveBeenCalledWith('themeChanged', expect.any(Function))
    expect(wa.onEvent).toHaveBeenCalledWith('viewportChanged', expect.any(Function))
  })

  it('applies only well-formed colours from the theme', () => {
    applyTheme(fakeWebApp())
    const style = document.documentElement.style
    expect(style.getPropertyValue('--tg-bg-color')).toBe('#112233')
    expect(style.getPropertyValue('--tg-evil')).toBe('')
  })

  it('survives old clients that lack optional methods', () => {
    const wa = fakeWebApp({ disableVerticalSwipes: undefined, setHeaderColor: undefined, setBackgroundColor: undefined })
    window.Telegram = { WebApp: wa }
    expect(() => startTelegram()).not.toThrow()
    applyViewport(fakeWebApp({ viewportStableHeight: 0, viewportHeight: 0 }))
  })

  it('closes the Mini App', () => {
    const wa = fakeWebApp()
    window.Telegram = { WebApp: wa }
    closeMiniApp()
    expect(wa.close).toHaveBeenCalledOnce()
  })
})
