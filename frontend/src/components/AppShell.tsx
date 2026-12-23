import { useState } from 'react'
import { NavLink, Outlet, useLocation } from 'react-router-dom'
import { AlertTriangle, BookMarked, Clapperboard, History, Images, Menu, Settings, Sparkles, Image as ImageIcon } from 'lucide-react'
import { Button } from '@/components/ui'
import { ErrorBoundary } from '@/components/ErrorBoundary'
import { api } from '@/lib/api'
import { useBackendHealth, useConfigStatus, useFetch } from '@/lib/hooks'
import { cn } from '@/lib/utils'
import type { ListResponse } from '@/lib/types'

const NAV = [
  { to: '/', label: 'Create', icon: Sparkles, end: true },
  { to: '/image', label: 'Image Studio', icon: ImageIcon },
  { to: '/video', label: 'Video Studio', icon: Clapperboard },
  { to: '/creations', label: 'My Creations', icon: Images },
  { to: '/history', label: 'Generation History', icon: History },
  { to: '/prompts', label: 'Prompt Library', icon: BookMarked },
  { to: '/settings', label: 'Settings', icon: Settings },
]

function Brand() {
  return (
    <div className="flex items-center gap-2.5 px-2">
      <svg viewBox="0 0 32 32" className="h-7 w-7" aria-hidden><circle cx="16" cy="16" r="9" fill="none" stroke="#e9a93a" strokeWidth="3.5" /><circle cx="16" cy="16" r="3" fill="#e9a93a" /></svg>
      <div className="leading-tight">
        <div className="text-sm font-semibold">Crynux Creator Studio</div>
        <div className="text-[11px] text-mute">Images and video, made on the network</div>
      </div>
    </div>
  )
}

function SideNav({ onNavigate }: { onNavigate?: () => void }) {
  const { data: active } = useFetch(() => api.get<ListResponse>('/api/generations?status=active&limit=1'), [], { interval: () => 5000 })
  const { data: cfg, error: cfgError } = useConfigStatus()
  return (
    <div className="flex h-full flex-col gap-6 py-5">
      <Brand />
      <nav className="flex-1 space-y-0.5 px-3">
        {NAV.map(({ to, label, icon: Icon, end }) => (
          <NavLink
            key={to} to={to} end={end} onClick={onNavigate}
            className={({ isActive }) => cn('flex items-center gap-3 rounded-md px-3 py-2 text-sm transition-colors', isActive ? 'bg-raised text-bone' : 'text-mute hover:bg-raised/60 hover:text-bone')}
          >
            <Icon className="h-4 w-4" />
            <span className="flex-1">{label}</span>
            {to === '/history' && !!active?.total && <span className="timecode rounded bg-accent px-1.5 text-[11px] font-medium text-accent-fg">{active.total}</span>}
          </NavLink>
        ))}
      </nav>
      <div className="px-5 text-xs text-mute">
        <span className={cn('mr-2 inline-block h-2 w-2 rounded-full', cfg?.configured ? 'bg-ok' : 'bg-bad')} />
        {cfg ? (cfg.configured ? 'API key configured' : 'API key missing') : cfgError ? 'Backend offline' : 'Checking...'}
      </div>
    </div>
  )
}

export default function AppShell() {
  const [open, setOpen] = useState(false)
  const loc = useLocation()
  const { down } = useBackendHealth()
  return (
    <div className="min-h-[var(--app-height,100vh)] lg:grid lg:grid-cols-[248px_1fr]">
      <aside className="sticky top-0 hidden h-screen border-r border-line bg-panel lg:block"><SideNav /></aside>
      <header className="sticky top-0 z-30 flex items-center gap-3 border-b border-line bg-panel/95 px-4 py-2.5 backdrop-blur lg:hidden">
        <Button variant="ghost" size="icon" aria-label="Open menu" onClick={() => setOpen(true)}><Menu className="h-5 w-5" /></Button>
        <span className="text-sm font-semibold">Crynux Creator Studio</span>
      </header>
      {open && (
        <div className="fixed inset-0 z-40 lg:hidden" onClick={() => setOpen(false)}>
          <div className="absolute inset-0 bg-black/60" />
          <aside className="absolute inset-y-0 left-0 w-72 border-r border-line bg-panel" onClick={(e) => e.stopPropagation()}><SideNav onNavigate={() => setOpen(false)} /></aside>
        </div>
      )}
      <main key={loc.pathname} className="min-w-0 px-4 py-6 sm:px-8 lg:py-8">
        {down && (
          <div role="alert" className="mx-auto mb-6 flex max-w-[1400px] items-start gap-3 rounded-lg border border-bad/40 bg-bad/10 p-4 text-sm">
            <AlertTriangle className="mt-0.5 h-4 w-4 shrink-0 text-bad" />
            <div>
              <p className="font-medium">Cannot reach the studio backend</p>
              <p className="text-bone/80">Make sure it is running (port 8000 by default). Jobs already sent to Crynux keep running and will show up again once the backend is back. This page retries automatically.</p>
            </div>
          </div>
        )}
        <ErrorBoundary key={loc.pathname}><Outlet /></ErrorBoundary>
      </main>
    </div>
  )
}
