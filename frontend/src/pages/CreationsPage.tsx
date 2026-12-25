import { useState } from 'react'
import { FlaskConical, Images } from 'lucide-react'
import { EmptyState, Input, Spinner } from '@/components/ui'
import { CreationCard } from '@/components/common'
import { CreationDialog } from '@/components/CreationDialog'
import { LoadError } from '@/components/ErrorNotice'
import { api } from '@/lib/api'
import { useFetch } from '@/lib/hooks'
import { cn } from '@/lib/utils'
import type { ListResponse } from '@/lib/types'

const FILTERS = [
  { id: 'all', label: 'All', q: '' },
  { id: 'images', label: 'Images', q: 'kind=image' },
  { id: 'videos', label: 'Videos', q: 'kind=video' },
  { id: 'ok', label: 'Successful', q: 'status=successful' },
  { id: 'failed', label: 'Failed', q: 'status=failed' },
  { id: 'exp', label: 'Experiments', q: 'experiments=true' },
]

export default function CreationsPage() {
  const [filter, setFilter] = useState('all')
  const [search, setSearch] = useState('')
  const [limit, setLimit] = useState(48)
  const [open, setOpen] = useState<string | null>(null)
  const f = FILTERS.find((x) => x.id === filter)!
  const url = `/api/generations?limit=${limit}${f.q ? '&' + f.q : ''}${search ? '&q=' + encodeURIComponent(search) : ''}`
  const { data, error, reload } = useFetch(() => api.get<ListResponse>(url), [url], {
    interval: (d) => (d?.items.some((g) => ['pending', 'queued', 'processing'].includes(g.status)) ? 3000 : 10000),
  })
  return (
    <div className="mx-auto max-w-[1400px] space-y-6">
      <header className="flex flex-wrap items-end justify-between gap-4">
        <div>
          <h1 className="text-2xl font-semibold">My Creations</h1>
          <p className="text-sm text-mute">{data ? `${data.total} item${data.total === 1 ? '' : 's'}` : ' '}</p>
        </div>
        <Input className="max-w-xs" placeholder="Search prompts and models" value={search} onChange={(e) => setSearch(e.target.value)} aria-label="Search creations" />
      </header>
      <div className="flex flex-wrap gap-1.5" role="tablist">
        {FILTERS.map((x) => (
          <button key={x.id} role="tab" aria-selected={filter === x.id} onClick={() => setFilter(x.id)} className={cn('flex items-center gap-1.5 rounded-md border px-3 py-1.5 text-sm', filter === x.id ? 'border-accent bg-accent/10' : 'border-line text-mute hover:text-bone')}>
            {x.id === 'exp' && <FlaskConical className="h-3.5 w-3.5" />}{x.label}
          </button>
        ))}
      </div>
      {!data ? (error ? <LoadError error={error} onRetry={reload} /> : <div className="flex justify-center py-20"><Spinner /></div>) : !data.items.length ? (
        <EmptyState icon={<Images className="h-8 w-8" />} title="No creations match">Generate something in Image Studio or Video Studio, or change the filter.</EmptyState>
      ) : (
        <>
          <div className="grid grid-cols-2 gap-4 md:grid-cols-3 xl:grid-cols-5">{data.items.map((g) => <CreationCard key={g.id} g={g} onOpen={setOpen} />)}</div>
          {data.total > data.items.length && <div className="text-center"><button className="text-sm text-accent hover:underline" onClick={() => setLimit(limit + 48)}>Show more</button></div>}
        </>
      )}
      <CreationDialog id={open} onClose={() => setOpen(null)} onChanged={reload} onOpen={setOpen} />
    </div>
  )
}
