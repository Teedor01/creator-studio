import { useState } from 'react'
import { useNavigate } from 'react-router-dom'
import { BookMarked, CopyPlus, Pencil, Plus, Trash2 } from 'lucide-react'
import { Badge, Button, EmptyState, Field, Input, Modal, Select, Spinner, Textarea } from '@/components/ui'
import { useToast } from '@/components/ui/toast'
import { CopyButton } from '@/components/common'
import { LoadError } from '@/components/ErrorNotice'
import { api, errorMessage } from '@/lib/api'
import { useFetch } from '@/lib/hooks'
import { cn } from '@/lib/utils'
import type { PromptItem, StudioSeed } from '@/lib/types'

type Draft = { id?: string; title: string; category: string; kind: 'image' | 'video' | 'any'; text: string; negative_text: string; notes: string }
const EMPTY: Draft = { title: '', category: 'Social media content', kind: 'any', text: '', negative_text: '', notes: '' }

export default function PromptsPage() {
  const [category, setCategory] = useState('')
  const [q, setQ] = useState('')
  const [draft, setDraft] = useState<Draft | null>(null)
  const [busy, setBusy] = useState(false)
  const toast = useToast()
  const nav = useNavigate()
  const { data: cats } = useFetch(() => api.get<string[]>('/api/prompts/categories'), [])
  const { data: prompts, error, reload } = useFetch(() => api.get<PromptItem[]>(`/api/prompts?q=${encodeURIComponent(q)}${category ? '&category=' + encodeURIComponent(category) : ''}`), [category, q])

  async function save() {
    if (!draft) return
    setBusy(true)
    try {
      const body = { title: draft.title.trim(), category: draft.category.trim() || 'Social media content', kind: draft.kind, text: draft.text, negative_text: draft.negative_text.trim() || null, notes: draft.notes.trim() || null }
      if (draft.id) await api.put(`/api/prompts/${draft.id}`, body)
      else await api.post('/api/prompts', body)
      toast('Prompt saved'); setDraft(null); reload()
    } catch (e) { toast(errorMessage(e), 'error') } finally { setBusy(false) }
  }

  const use = (p: PromptItem, kind: 'image' | 'video') => {
    const state: StudioSeed = { prompt: p.text, negative_prompt: p.negative_text, prompt_id: p.id }
    nav(kind === 'image' ? '/image' : '/video', { state })
  }

  return (
    <div className="mx-auto max-w-[1400px] space-y-6">
      <header className="flex flex-wrap items-end justify-between gap-4">
        <div><h1 className="text-2xl font-semibold">Prompt Library</h1><p className="text-sm text-mute">Save what works and reuse it in either studio.</p></div>
        <div className="flex gap-2">
          <Input className="w-56" placeholder="Search prompts" value={q} onChange={(e) => setQ(e.target.value)} aria-label="Search prompts" />
          <Button variant="primary" onClick={() => setDraft({ ...EMPTY, category: category || EMPTY.category })}><Plus className="h-4 w-4" />New prompt</Button>
        </div>
      </header>
      <div className="grid gap-6 lg:grid-cols-[220px_1fr]">
        <nav className="flex gap-1.5 overflow-x-auto lg:flex-col" aria-label="Categories">
          {['', ...(cats ?? [])].map((c) => (
            <button key={c || 'all'} onClick={() => setCategory(c)} className={cn('shrink-0 rounded-md px-3 py-2 text-left text-sm', category === c ? 'bg-raised text-bone' : 'text-mute hover:text-bone')}>{c || 'All categories'}</button>
          ))}
        </nav>
        <div>
          {!prompts ? (error ? <LoadError error={error} onRetry={reload} /> : <div className="flex justify-center py-16"><Spinner /></div>) : !prompts.length ? (
            <EmptyState icon={<BookMarked className="h-8 w-8" />} title="No prompts here">Create one, or save a prompt from either studio.</EmptyState>
          ) : (
            <div className="grid gap-4 md:grid-cols-2 xl:grid-cols-3">
              {prompts.map((p) => (
                <article key={p.id} className="flex flex-col gap-3 rounded-lg border border-line bg-panel p-4">
                  <div className="space-y-1.5">
                    <div className="flex flex-wrap items-center gap-1.5"><h3 className="font-medium">{p.title}</h3>{p.is_example && <Badge tone="info">Example</Badge>}</div>
                    <div className="flex gap-1.5"><Badge>{p.category}</Badge><Badge tone="accent">{p.kind === 'any' ? 'Image or video' : p.kind}</Badge></div>
                  </div>
                  <p className="line-clamp-5 flex-1 text-sm text-mute">{p.text}</p>
                  {p.notes && <p className="text-xs text-mute/80">Note: {p.notes}</p>}
                  <div className="flex flex-wrap gap-1.5">
                    {p.kind !== 'video' && <Button size="sm" variant="primary" onClick={() => use(p, 'image')}>Image Studio</Button>}
                    {p.kind !== 'image' && <Button size="sm" variant={p.kind === 'video' ? 'primary' : 'secondary'} onClick={() => use(p, 'video')}>Video Studio</Button>}
                    <CopyButton text={p.text} />
                    <Button size="sm" variant="ghost" aria-label="Edit" onClick={() => setDraft({ id: p.id, title: p.title, category: p.category, kind: p.kind, text: p.text, negative_text: p.negative_text ?? '', notes: p.notes ?? '' })}><Pencil className="h-4 w-4" /></Button>
                    <Button size="sm" variant="ghost" aria-label="Duplicate" onClick={async () => { try { await api.post(`/api/prompts/${p.id}/duplicate`); reload(); toast('Duplicated') } catch (e) { toast(errorMessage(e), 'error') } }}><CopyPlus className="h-4 w-4" /></Button>
                    <Button size="sm" variant="ghost" aria-label="Delete" onClick={async () => { try { await api.del(`/api/prompts/${p.id}`); reload() } catch (e) { toast(errorMessage(e), 'error') } }}><Trash2 className="h-4 w-4" /></Button>
                  </div>
                </article>
              ))}
            </div>
          )}
        </div>
      </div>
      <Modal open={!!draft} onClose={() => setDraft(null)} title={draft?.id ? 'Edit prompt' : 'New prompt'} size="lg">
        {draft && (
          <div className="space-y-4 p-5">
            <Field label="Title"><Input value={draft.title} onChange={(e) => setDraft({ ...draft, title: e.target.value })} autoFocus /></Field>
            <div className="grid gap-4 sm:grid-cols-2">
              <Field label="Category">
                <Input list="prompt-cats" value={draft.category} onChange={(e) => setDraft({ ...draft, category: e.target.value })} />
                <datalist id="prompt-cats">{(cats ?? []).map((c) => <option key={c} value={c} />)}</datalist>
              </Field>
              <Field label="Works for">
                <Select value={draft.kind} onChange={(e) => setDraft({ ...draft, kind: e.target.value as Draft['kind'] })}>
                  <option value="any">Image or video</option><option value="image">Image</option><option value="video">Video</option>
                </Select>
              </Field>
            </div>
            <Field label="Prompt"><Textarea rows={6} value={draft.text} onChange={(e) => setDraft({ ...draft, text: e.target.value })} /></Field>
            <Field label="Negative prompt (optional)"><Textarea rows={2} value={draft.negative_text} onChange={(e) => setDraft({ ...draft, negative_text: e.target.value })} /></Field>
            <Field label="Notes (optional)"><Textarea rows={2} value={draft.notes} onChange={(e) => setDraft({ ...draft, notes: e.target.value })} /></Field>
            <div className="flex justify-end gap-2">
              <Button variant="ghost" onClick={() => setDraft(null)}>Cancel</Button>
              <Button variant="primary" loading={busy} disabled={!draft.title.trim() || !draft.text.trim()} onClick={save}>Save prompt</Button>
            </div>
          </div>
        )}
      </Modal>
    </div>
  )
}
