import { useState } from 'react'
import { Link, useNavigate } from 'react-router-dom'
import { AlertTriangle, ArrowRight, Clapperboard, Image as ImageIcon } from 'lucide-react'
import { Button, Card, EmptyState } from '@/components/ui'
import { CreationCard, StatusBadge } from '@/components/common'
import { CreationDialog } from '@/components/CreationDialog'
import { api } from '@/lib/api'
import { useConfigStatus, useFetch } from '@/lib/hooks'
import { IMAGE_PRESETS, VIDEO_PRESETS } from '@/lib/presets'
import { formatDate } from '@/lib/utils'
import type { ListResponse, PromptItem, StudioSeed } from '@/lib/types'

export default function CreatePage() {
  const nav = useNavigate()
  const { data: cfg } = useConfigStatus()
  const { data: recent, reload } = useFetch(() => api.get<ListResponse>('/api/generations?limit=8'), [], {
    interval: (d) => (d?.items.some((g) => ['pending', 'queued', 'processing'].includes(g.status)) ? 4000 : null),
  })
  const { data: prompts } = useFetch(() => api.get<PromptItem[]>('/api/prompts'), [])
  const [open, setOpen] = useState<string | null>(null)
  const go = (path: string, state: StudioSeed) => nav(path, { state })
  const active = recent?.items.filter((g) => ['pending', 'queued', 'processing'].includes(g.status)) ?? []
  const starters = (prompts ?? []).filter((p) => p.is_example).slice(0, 6)

  return (
    <div className="mx-auto max-w-6xl space-y-10">
      <header className="space-y-2">
        <h1 className="text-3xl font-semibold tracking-tight">What are you making today?</h1>
        <p className="text-mute">Generate images and video on the Crynux network. Everything you make is saved here.</p>
      </header>

      {cfg && !cfg.configured && (
        <div className="flex items-start gap-3 rounded-lg border border-accent/40 bg-accent/5 p-4 text-sm">
          <AlertTriangle className="mt-0.5 h-4 w-4 shrink-0 text-accent" />
          <div>
            <p className="font-medium">Crynux is not connected yet</p>
            <p className="text-mute">{cfg.warnings.join(' ')} Add them to <span className="timecode">.env</span>, restart the backend, then check <Link className="text-accent underline" to="/settings">Settings</Link>.</p>
          </div>
        </div>
      )}

      <div className="grid gap-4 md:grid-cols-2">
        {[
          { to: '/image', title: 'Image', icon: ImageIcon, text: 'Turn a prompt into pictures, or edit images you already have.', presets: IMAGE_PRESETS.slice(0, 4) },
          { to: '/video', title: 'Video', icon: Clapperboard, text: 'Text to video, image to video, keyframes, references and edits.', presets: VIDEO_PRESETS.slice(0, 4) },
        ].map((c) => (
          <Card key={c.to} className="flex flex-col gap-5 p-6">
            <Link to={c.to} className="group flex items-start justify-between gap-4">
              <div className="space-y-2">
                <div className="flex items-center gap-2 text-xl font-semibold"><c.icon className="h-5 w-5 text-accent" />{c.title} generation</div>
                <p className="max-w-sm text-sm text-mute">{c.text}</p>
              </div>
              <ArrowRight className="mt-1 h-5 w-5 text-mute transition-transform group-hover:translate-x-1 group-hover:text-accent" />
            </Link>
            <div className="flex flex-wrap gap-1.5">
              {c.presets.map((p) => (
                <Button key={p.id} size="sm" onClick={() => go(c.to, { preset: p.id })}>{p.label} <span className="timecode text-mute">{p.note}</span></Button>
              ))}
            </div>
          </Card>
        ))}
      </div>

      {active.length > 0 && (
        <section className="space-y-3">
          <h2 className="font-semibold">In progress</h2>
          <div className="divide-y divide-line rounded-lg border border-line bg-panel">
            {active.map((g) => (
              <button key={g.id} onClick={() => setOpen(g.id)} className="flex w-full items-center gap-3 px-4 py-3 text-left hover:bg-raised">
                <StatusBadge status={g.status} />
                <span className="min-w-0 flex-1 truncate text-sm">{g.prompt}</span>
                <span className="text-xs text-mute">{formatDate(g.created_at)}</span>
              </button>
            ))}
          </div>
        </section>
      )}

      <section className="space-y-3">
        <div className="flex items-center justify-between"><h2 className="font-semibold">Recent work</h2><Link to="/creations" className="text-sm text-accent hover:underline">See all</Link></div>
        {recent && recent.items.length === 0 ? (
          <Card><EmptyState title="Nothing here yet">Your first generation will show up here.</EmptyState></Card>
        ) : (
          <div className="grid grid-cols-2 gap-4 md:grid-cols-4">{recent?.items.map((g) => <CreationCard key={g.id} g={g} onOpen={setOpen} />)}</div>
        )}
      </section>

      {starters.length > 0 && (
        <section className="space-y-3">
          <div className="flex items-center justify-between"><h2 className="font-semibold">Start from a prompt</h2><Link to="/prompts" className="text-sm text-accent hover:underline">Open library</Link></div>
          <div className="grid gap-3 md:grid-cols-3">
            {starters.map((p) => (
              <button key={p.id} onClick={() => go(p.kind === 'video' ? '/video' : '/image', { prompt: p.text, negative_prompt: p.negative_text, prompt_id: p.id })} className="rounded-lg border border-line bg-panel p-4 text-left transition-colors hover:border-mute/60">
                <p className="text-sm font-medium">{p.title}</p>
                <p className="mt-1 line-clamp-3 text-xs text-mute">{p.text}</p>
                <p className="mt-2 text-xs text-accent">{p.kind === 'video' ? 'Open in Video Studio' : 'Open in Image Studio'}</p>
              </button>
            ))}
          </div>
        </section>
      )}
      <CreationDialog id={open} onClose={() => setOpen(null)} onChanged={reload} onOpen={setOpen} />
    </div>
  )
}
