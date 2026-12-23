import type { ReactNode } from 'react'
import { LogIn } from 'lucide-react'
import { Button, Spinner } from '@/components/ui'
import { useAuth } from '@/lib/auth'
import { closeMiniApp } from '@/lib/telegram'
import ConnectPage from '@/pages/ConnectPage'

function Centered({ children }: { children: ReactNode }) {
  return <div className="mx-auto flex min-h-[var(--app-height,100vh)] max-w-md flex-col items-center justify-center gap-4 px-6 text-center">{children}</div>
}

/** Shows the studio only to a signed-in person who has connected a working Crynux key. */
export default function AuthGate({ children }: { children: ReactNode }) {
  const { phase, mode, message, credential, retry } = useAuth()
  if (phase === 'loading') return <Centered><Spinner /><p className="text-sm text-mute">Signing you in...</p></Centered>
  if (phase === 'signed_out' || phase === 'error') {
    return (
      <Centered>
        <LogIn className="h-8 w-8 text-mute" />
        <h1 className="text-lg font-semibold">{phase === 'error' ? 'Could not sign you in' : 'Sign in required'}</h1>
        <p role="alert" className="text-sm text-bone/80">{message}</p>
        <div className="flex gap-2">
          <Button variant="primary" onClick={retry}>Try again</Button>
          {mode === 'miniapp' && <Button variant="ghost" onClick={closeMiniApp}>Close</Button>}
        </div>
      </Centered>
    )
  }
  if (!credential?.connected) return <ConnectPage />
  return <>{children}</>
}
