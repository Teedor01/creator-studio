/**
 * Telegram Mini App integration layer. Everything Telegram-specific lives here, so the generation interface has no
 * dependency on it and the studio still runs as an ordinary web app.
 *
 * Nothing read from Telegram on the client is trusted as identity: `initData` is only forwarded to the backend,
 * which validates its signature. `initDataUnsafe` is never used.
 */
import { useEffect, useRef } from 'react'

export interface TgButton {
  show(): void
  hide(): void
  setText?(text: string): void
  setParams?(p: Record<string, unknown>): void
  enable?(): void
  disable?(): void
  showProgress?(leave?: boolean): void
  hideProgress?(): void
  onClick(cb: () => void): void
  offClick(cb: () => void): void
}

export interface TgWebApp {
  initData: string
  version: string
  platform: string
  colorScheme: 'light' | 'dark'
  themeParams: Record<string, string>
  viewportHeight: number
  viewportStableHeight: number
  ready(): void
  expand(): void
  close(): void
  disableVerticalSwipes?(): void
  setHeaderColor?(color: string): void
  setBackgroundColor?(color: string): void
  onEvent(event: string, cb: () => void): void
  offEvent(event: string, cb: () => void): void
  MainButton?: TgButton
  BackButton?: TgButton
}

declare global {
  interface Window {
    Telegram?: { WebApp?: TgWebApp }
  }
}

export const APP_BG = '#0e1116'

/** The WebApp object, but only when the page really was launched by Telegram (it carries signed launch data). */
export function getWebApp(): TgWebApp | null {
  const wa = typeof window === 'undefined' ? undefined : window.Telegram?.WebApp
  return wa && typeof wa.initData === 'string' && wa.initData.length > 0 ? wa : null
}

export const isMiniApp = () => getWebApp() !== null

export function applyTheme(wa: TgWebApp): void {
  const root = document.documentElement
  root.dataset.tgScheme = wa.colorScheme
  for (const [key, value] of Object.entries(wa.themeParams ?? {})) {
    if (/^[a-z_]+$/.test(key) && /^#[0-9a-fA-F]{3,8}$/.test(value)) root.style.setProperty(`--tg-${key.replace(/_/g, '-')}`, value)
  }
  try { wa.setHeaderColor?.(APP_BG); wa.setBackgroundColor?.(APP_BG) } catch { /* older clients */ }
}

export function applyViewport(wa: TgWebApp): void {
  const h = wa.viewportStableHeight || wa.viewportHeight
  if (h > 0) document.documentElement.style.setProperty('--app-height', `${h}px`)
}

/** Initialise the Mini App: tell Telegram we are ready, take the full height, follow theme and viewport changes. */
export function startTelegram(): TgWebApp | null {
  const wa = getWebApp()
  if (!wa) return null
  wa.ready()
  wa.expand()
  try { wa.disableVerticalSwipes?.() } catch { /* not supported */ }
  applyTheme(wa)
  applyViewport(wa)
  wa.onEvent('themeChanged', () => applyTheme(wa))
  wa.onEvent('viewportChanged', () => applyViewport(wa))
  return wa
}

export function closeMiniApp(): void {
  getWebApp()?.close()
}

interface MainButtonOptions { text: string; onClick: () => void; enabled?: boolean; loading?: boolean; visible?: boolean }

/** Drive Telegram's MainButton from a screen. A no-op outside Telegram, where the screen shows its own button. */
export function useMainButton({ text, onClick, enabled = true, loading = false, visible = true }: MainButtonOptions): void {
  const handler = useRef(onClick)
  handler.current = onClick
  useEffect(() => {
    const btn = getWebApp()?.MainButton
    if (!btn || !visible) return
    const cb = () => handler.current()
    btn.setParams?.({ text, is_active: enabled && !loading, is_visible: true })
    btn.onClick(cb)
    btn.show()
    if (loading) btn.showProgress?.(); else btn.hideProgress?.()
    return () => { btn.offClick(cb); btn.hideProgress?.(); btn.hide() }
  }, [text, enabled, loading, visible])
}

/** Show Telegram's BackButton while `onBack` is set. */
export function useBackButton(onBack: (() => void) | null): void {
  useEffect(() => {
    const btn = getWebApp()?.BackButton
    if (!btn || !onBack) return
    btn.onClick(onBack)
    btn.show()
    return () => { btn.offClick(onBack); btn.hide() }
  }, [onBack])
}
