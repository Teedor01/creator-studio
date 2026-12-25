import { useState } from 'react'
import { History } from 'lucide-react'
import { EmptyState, Select, Spinner } from '@/components/ui'
import { StatusBadge } from '@/components/common'
import { CreationDialog } from '@/components/CreationDialog'
import { LoadError } from '@/components/ErrorNotice'
import { api } from '@/lib/api'
import { useFetch } from '@/lib/hooks'
import { formatClock, formatDate, shortId } from '@/lib/utils'
import type { ListResponse } from '@/lib/types'

export default function HistoryPage() {
  const [status, setStatus] = useState('')
  const [open, setOpen] = useState<string | null>(null)
  const { data, error, reload } = useFetch(() => api.get<ListResponse>(`/api/generations?limit=200${status ? '&status=' + status : ''}`), [status], {
    interval: (d) => (d?.items.some((g) => ['pending', 'queued', 'processing'].includes(g.status)) ? 2500 : 5000),
  })
  return (
    <div className="mx-auto max-w-[1400px] space-y-6">
      <header className="flex flex-wrap items-end justify-between gap-4">
        <div>
          <h1 className="text-2xl font-semibold">Generation History</h1>
          <p className="text-sm text-mute">Every job, with live status. This page refreshes by itself.</p>
        </div>
        <Select className="w-44" value={status} onChange={(e) => setStatus(e.target.value)} aria-label="Filter by status">
          <option value="">All statuses</option>
          <option value="active">In progress</option>
          <option value="completed">Completed</option>
          <option value="failed">Failed</option>
        </Select>
      </header>
      {!data ? (error ? <LoadError error={error} onRetry={reload} /> : <div className="flex justify-center py-20"><Spinner /></div>) : !data.items.length ? (
        <EmptyState icon={<History className="h-8 w-8" />} title="No jobs yet">Jobs appear here the moment you press Generate.</EmptyState>
      ) : (
        <div className="overflow-x-auto rounded-lg border border-line bg-panel">
          <table className="w-full min-w-[900px] text-sm">
            <thead className="border-b border-line text-left text-xs text-mute">
              <tr>{['Job', 'Prompt', 'Type', 'Model', 'Status', 'Created', 'Took', 'Error'].map((h) => <th key={h} className="px-4 py-2.5 font-medium">{h}</th>)}</tr>
            </thead>
            <tbody className="divide-y divide-line">
              {data.items.map((g) => (
                <tr key={g.id} tabIndex={0} onClick={() => setOpen(g.id)} onKeyDown={(e) => e.key === 'Enter' && setOpen(g.id)} className="cursor-pointer hover:bg-raised">
                  <td className="timecode px-4 py-2.5 text-xs">{shortId(g.id)}</td>
                  <td className="max-w-xs truncate px-4 py-2.5">{g.prompt || '(none)'}</td>
                  <td className="px-4 py-2.5 text-mute">{g.kind} · {g.mode}</td>
                  <td className="max-w-[200px] truncate px-4 py-2.5 text-mute">{g.model.split('/').pop()}</td>
                  <td className="px-4 py-2.5"><StatusBadge status={g.status} /></td>
                  <td className="whitespace-nowrap px-4 py-2.5 text-mute">{formatDate(g.created_at)}</td>
                  <td className="timecode px-4 py-2.5 text-mute">{g.duration_seconds ? formatClock(g.duration_seconds) : '-'}</td>
                  <td className="min-w-[240px] max-w-[440px] px-4 py-2.5 text-bad" title={g.error_message ?? ''}><span className="line-clamp-2 whitespace-normal break-words">{g.error_message ?? ''}</span></td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
      <CreationDialog id={open} onClose={() => setOpen(null)} onChanged={reload} onOpen={setOpen} />
    </div>
  )
}
