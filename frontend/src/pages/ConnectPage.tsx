import { ShieldCheck } from 'lucide-react'
import { Card } from '@/components/ui'
import { ConnectKeyForm } from '@/components/ConnectKeyForm'
import { useAuth } from '@/lib/auth'

/** First-run onboarding: every person uses their own Crynux account, so a key must be connected before anything else. */
export default function ConnectPage() {
  const { credential, refresh } = useAuth()
  const rejected = credential?.status === 'invalid'
  return (
    <div className="mx-auto flex min-h-[var(--app-height,100vh)] max-w-xl flex-col justify-center gap-6 px-4 py-8">
      <div className="space-y-2">
        <h1 className="text-2xl font-semibold">{rejected ? 'Your Crynux key needs replacing' : 'Connect your Crynux account'}</h1>
        <p className="text-sm text-bone/80">
          {rejected
            ? 'Crynux rejected the key you connected earlier. Enter a new one to keep creating.'
            : 'Crynux Creator Studio runs every image and video on your own Crynux account. You need your own Crynux API key: the studio owner does not pay for anyone else\'s generations.'}
        </p>
      </div>
      <Card className="space-y-4 p-5">
        <ConnectKeyForm onConnected={() => void refresh()} submitLabel="Connect and continue" />
      </Card>
      <p className="flex items-start gap-2 text-xs text-mute">
        <ShieldCheck className="mt-0.5 h-4 w-4 shrink-0" />
        Your key is checked with Crynux, then stored encrypted on the server. It is never shown again, never saved in your browser, and never sent through Telegram chat.
      </p>
    </div>
  )
}
