import { useEffect, useState } from 'react'
import { isUsable } from '@/lib/availability'
import { CheckCircle2, KeyRound, LogOut, RefreshCw, ShieldCheck, Trash2, XCircle } from 'lucide-react'
import { Badge, Button, Card, Field, Input, Select, Spinner, Switch } from '@/components/ui'
import { useToast } from '@/components/ui/toast'
import { Section } from '@/components/common'
import { ConnectKeyForm } from '@/components/ConnectKeyForm'
import { useAuth } from '@/lib/auth'
import { closeMiniApp, isMiniApp } from '@/lib/telegram'
import { ErrorNotice } from '@/components/ErrorNotice'
import { api, toErrorInfo } from '@/lib/api'
import { maxImageBytesText } from '@/lib/limits'
import { useConfigStatus, useFetch } from '@/lib/hooks'
import type { AppSettings, Catalog, ErrorInfo, ModelsResponse } from '@/lib/types'

interface TestResult { ok: boolean; configured: boolean; message: string; error?: ErrorInfo | null; checks: { name: string; ok: boolean; detail: string; error?: ErrorInfo }[] }
interface Credits { available: boolean; message: string; local_usage: Record<string, number | string> }

function CatalogList({ title, catalog }: { title: string; catalog: Catalog }) {
  return (
    <div className="space-y-2">
      <div className="flex items-center gap-2">
        <h3 className="text-sm font-medium">{title}</h3>
        <Badge tone={catalog.source === 'live' ? 'ok' : 'accent'}>{catalog.source === 'live' ? 'Live from Crynux' : 'Documented fallback'}</Badge>
      </div>
      {catalog.error && <ErrorNotice tone="warning" title="The live catalog could not be used" error={catalog.error} />}
      <ul className="divide-y divide-line rounded-md border border-line">
        {catalog.models.map((m) => (
          <li key={m.id} className="flex flex-wrap items-center gap-2 px-3 py-2 text-sm">
            <span className="timecode min-w-0 flex-1 break-all text-xs">{m.id}</span>
            {m.variants.map((v) => v.min_vram).filter(Boolean).length > 0 && <span className="text-xs text-mute">{m.variants.map((v) => v.min_vram).filter(Boolean).join(' / ')} GB</span>}
            {m.capabilities.map((c) => <Badge key={c}>{c}</Badge>)}
            {m.capabilities_source === 'inferred' && <span className="text-[11px] text-mute">inferred</span>}
          </li>
        ))}
      </ul>
    </div>
  )
}

export default function SettingsPage() {
  const toast = useToast()
  const auth = useAuth()
  const [replacing, setReplacing] = useState(false)
  const [confirmRemove, setConfirmRemove] = useState(false)
  const { data: cfg, reload: reloadCfg } = useConfigStatus()
  const { data: models, loading: loadingModels, reload: reloadModels } = useFetch(() => api.get<ModelsResponse>('/api/models'), [])
  const { data: credits } = useFetch(() => api.get<Credits>('/api/credits'), [])
  const [testing, setTesting] = useState(false)
  const [result, setResult] = useState<TestResult | null>(null)
  const [settings, setSettings] = useState<AppSettings | null>(null)
  const [saving, setSaving] = useState(false)
  const [actionError, setActionError] = useState<ErrorInfo | null>(null)

  useEffect(() => { if (models) setSettings(models.settings) }, [models])

  async function test() {
    setTesting(true)
    setActionError(null)
    try { setResult(await api.post<TestResult>('/api/config/test')) } catch (e) { setResult(null); setActionError(toErrorInfo(e)) } finally { setTesting(false) }
  }
  async function removeKey() {
    setActionError(null)
    try {
      await api.del('/api/credentials')
      toast('Crynux key removed')
      await auth.refresh()                    // the gate then asks for a new key
    } catch (e) { setActionError(toErrorInfo(e)); setConfirmRemove(false) }
  }
  async function refreshModels() {
    setActionError(null)
    try { await api.get('/api/models?refresh=true'); reloadModels(); toast('Model catalog refreshed') } catch (e) { setActionError(toErrorInfo(e)) }
  }
  async function save() {
    if (!settings) return
    setSaving(true)
    setActionError(null)
    try { await api.put('/api/settings', settings); toast('Settings saved'); reloadModels() } catch (e) { setActionError(toErrorInfo(e)) } finally { setSaving(false) }
  }

  return (
    <div className="mx-auto max-w-4xl space-y-6">
      <h1 className="text-2xl font-semibold">Settings</h1>
      {actionError && <ErrorNotice error={actionError} title="That action failed" />}

      <Section title="Crynux connection" hint="Every generation runs on your own Crynux account. Your key is stored encrypted and is never shown again.">
        <div className="space-y-2 text-sm">
          <div className="flex items-center gap-2">
            {cfg?.configured ? <CheckCircle2 className="h-4 w-4 text-ok" /> : <XCircle className="h-4 w-4 text-bad" />}
            <KeyRound className="h-4 w-4 text-mute" />
            {cfg?.credential?.status === 'invalid' ? 'API key was rejected by Crynux' : cfg?.configured ? 'API key connected' : 'API key not connected'}
          </div>
          {cfg?.base_url && <div className="flex items-center gap-2 text-mute">Project host: <span className="timecode text-xs text-bone">{cfg.base_url}</span></div>}
          <div className="flex items-center gap-2 text-mute">Image input limit: <span className="timecode text-bone">{cfg ? `${cfg.max_image_bytes.toLocaleString('en-US')} bytes` : maxImageBytesText()}</span> per image (shared/limits.json)</div>
          {cfg?.warnings.map((w) => <p key={w} className="text-xs text-accent">{w}</p>)}
        </div>
        <div className="flex flex-wrap gap-2">
          <Button variant="primary" loading={testing} onClick={test}><ShieldCheck className="h-4 w-4" />Test connection</Button>
          <Button variant="ghost" onClick={() => { setReplacing((v) => !v); setConfirmRemove(false) }}><KeyRound className="h-4 w-4" />{replacing ? 'Cancel' : 'Replace key'}</Button>
          {!confirmRemove
            ? <Button variant="ghost" onClick={() => { setConfirmRemove(true); setReplacing(false) }}><Trash2 className="h-4 w-4" />Remove key</Button>
            : (
              <span className="flex items-center gap-2 text-sm">
                Remove your key? Running jobs stop being tracked.
                <Button variant="danger" onClick={removeKey}>Yes, remove</Button>
                <Button variant="ghost" onClick={() => setConfirmRemove(false)}>Keep</Button>
              </span>
            )}
        </div>
        {replacing && (
          <div className="rounded-md border border-line p-4">
            <ConnectKeyForm submitLabel="Replace key" onConnected={() => { setReplacing(false); toast('Crynux key replaced'); void auth.refresh(); reloadCfg() }} />
          </div>
        )}
        {result && (result.ok ? (
          <div className="rounded-md border border-ok/40 bg-ok/10 p-3 text-sm">
            <p className="font-medium">Connected</p>
            <p className="mt-0.5 text-bone/90">{result.message}</p>
            <ul className="mt-2 space-y-1 text-xs text-mute">{result.checks.map((c) => <li key={c.name}>OK: {c.name} ({c.detail})</li>)}</ul>
          </div>
        ) : (
          <div className="space-y-2">
            <ErrorNotice title="Connection problem" error={result.error ?? { message: result.message }} />
            {result.checks.length > 0 && <ul className="space-y-1 text-xs text-mute">{result.checks.map((c) => <li key={c.name}>{c.ok ? 'OK' : 'Failed'}: {c.name} ({c.detail})</li>)}</ul>}
          </div>
        ))}
      </Section>

      <Section title="Account" hint={auth.user?.display_name ? `Signed in as ${auth.user.display_name}.` : 'You are signed in.'}>
        <div className="flex flex-wrap gap-2">
          {isMiniApp() ? <Button variant="ghost" onClick={closeMiniApp}>Close Mini App</Button> : <Button variant="ghost" onClick={() => void auth.logout()}><LogOut className="h-4 w-4" />Sign out</Button>}
        </div>
      </Section>

      <Section title="Defaults" hint="Used when a studio opens and for new jobs.">
        {settings ? (
          <div className="space-y-4">
            <div className="grid gap-4 sm:grid-cols-2">
              <Field label="Default image model">
                <Select value={settings.image_model ?? ''} onChange={(e) => setSettings({ ...settings, image_model: e.target.value || null })}>
                  <option value="">First available</option>{models?.image.models.map((m) => <option key={m.id} value={m.id} disabled={!isUsable(m)}>{m.id}{isUsable(m) ? '' : ' (not available on Crynux)'}</option>)}
                </Select>
              </Field>
              <Field label="Default video model">
                <Select value={settings.video_model ?? ''} onChange={(e) => setSettings({ ...settings, video_model: e.target.value || null })}>
                  <option value="">First available</option>{models?.video.models.map((m) => <option key={m.id} value={m.id} disabled={!isUsable(m)}>{m.id}{isUsable(m) ? '' : ' (not available on Crynux)'}</option>)}
                </Select>
              </Field>
            </div>
            <Field label="Queue timeout (seconds)" hint="How long a task may wait for a free node before Crynux gives up.">
              <Input type="number" min={60} value={settings.queue_timeout} onChange={(e) => setSettings({ ...settings, queue_timeout: Number(e.target.value) || 3600 })} />
            </Field>
            <div className="flex items-start justify-between gap-4 rounded-md border border-line p-3">
              <div className="text-sm"><p className="font-medium">Experimental modes</p><p className="text-xs text-mute">Unlock every video mode and image reference input even when the model does not list it. Crynux may reject the request.</p></div>
              <Switch label="Experimental modes" checked={settings.experimental_modes} onChange={(v) => setSettings({ ...settings, experimental_modes: v })} />
            </div>
            <Button variant="primary" loading={saving} onClick={save}>Save settings</Button>
          </div>
        ) : <Spinner />}
      </Section>

      <Section title="Models" hint="Read from the Crynux catalog endpoints. Which modes a model supports is inferred from its name." action={<Button size="sm" onClick={refreshModels}><RefreshCw className="h-4 w-4" />Refresh</Button>}>
        {loadingModels && !models ? <Spinner /> : models && (
          <div className="space-y-5"><CatalogList title="Image models" catalog={models.image} /><CatalogList title="Video models" catalog={models.video} /></div>
        )}
      </Section>

      <Section title="Credits and usage">
        <p className="text-sm text-mute">{credits?.message ?? 'Loading...'}</p>
        {credits && (
          <dl className="grid grid-cols-2 gap-x-6 gap-y-1 text-sm sm:grid-cols-3">
            {Object.entries(credits.local_usage).filter(([k]) => !k.endsWith('_note')).map(([k, v]) => (
              <div key={k} className="flex justify-between gap-2 border-b border-line py-1"><dt className="text-mute">{k.replace(/_/g, ' ')}</dt><dd className="timecode">{String(v)}</dd></div>
            ))}
          </dl>
        )}
        {credits && <p className="text-xs text-mute">{String(credits.local_usage.video_fee_units_note)}</p>}
      </Section>
      <Card className="p-4 text-xs text-mute">Crynux Creator Studio runs locally. Your creations are stored in the backend data folder and survive restarts.</Card>
    </div>
  )
}
