import { useState } from 'react'
import type { FormEvent } from 'react'
import { KeyRound } from 'lucide-react'
import { Button, Field, Input } from '@/components/ui'
import { ErrorNotice } from '@/components/ErrorNotice'
import { api, toErrorInfo } from '@/lib/api'
import { useMainButton } from '@/lib/telegram'
import type { CredentialStatus, ErrorInfo } from '@/lib/types'

interface Props {
  onConnected: (status: CredentialStatus) => void
  submitLabel?: string
}


export function ConnectKeyForm({ onConnected, submitLabel = 'Connect' }: Props) {
  const [apiKey, setApiKey] = useState('')
  const [baseUrl, setBaseUrl] = useState('')
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<ErrorInfo | null>(null)
  const canSubmit = apiKey.trim().length > 0 && baseUrl.trim().length > 0 && !busy

  async function submit(e?: FormEvent) {
    e?.preventDefault()
    if (!canSubmit) return
    const key = apiKey
    const url = baseUrl
    setApiKey('')                 // cleared immediately: the key does not stay in the page while the request is in flight
    setError(null)
    setBusy(true)
    try {
      const status = await api.put<CredentialStatus>('/api/credentials', { api_key: key, base_url: url })
      setBaseUrl('')
      onConnected(status)
    } catch (err) {
      setError(toErrorInfo(err))
    } finally {
      setBusy(false)
    }
  }

  useMainButton({ text: submitLabel, onClick: () => void submit(), enabled: canSubmit, loading: busy })

  return (
    <form onSubmit={submit} className="space-y-4" autoComplete="off">
      {error && <ErrorNotice error={error} title="Could not connect your key" />}
      <Field label="Crynux API key" hint="Paste the key from your Crynux AS dashboard. It is sent over HTTPS and stored encrypted.">
        <Input
          type="password" name="crynux-key" value={apiKey} onChange={(e) => setApiKey(e.target.value)}
          autoComplete="off" autoCorrect="off" autoCapitalize="off" spellCheck={false} placeholder="Paste your API key"
        />
      </Field>
      <Field label="Project Base URL" hint="From the same dashboard page, for example https://api.crynux-as.xyz/api/<endpoint_token>/v1">
        <Input
          type="text" inputMode="url" name="crynux-base" value={baseUrl} onChange={(e) => setBaseUrl(e.target.value)}
          autoComplete="off" autoCorrect="off" autoCapitalize="off" spellCheck={false} placeholder="https://api.crynux-as.xyz/api/.../v1"
        />
      </Field>
      <Button type="submit" variant="primary" loading={busy} disabled={!canSubmit}><KeyRound className="h-4 w-4" />{submitLabel}</Button>
      {error && <p className="text-xs text-mute">For your safety the key field was cleared. Paste it again to retry.</p>}
    </form>
  )
}
