import { Component, type ErrorInfo, type ReactNode } from 'react'
import { AlertTriangle } from 'lucide-react'
import { Button } from '@/components/ui'

interface Props { children: ReactNode }
interface State { error: Error | null }

/** Keeps one broken screen from blanking the whole studio. */
export class ErrorBoundary extends Component<Props, State> {
  state: State = { error: null }

  static getDerivedStateFromError(error: Error): State {
    return { error }
  }

  componentDidCatch(error: Error, info: ErrorInfo) {
    console.error('UI error caught by boundary:', error, info.componentStack)
  }

  render() {
    if (!this.state.error) return this.props.children
    return (
      <div role="alert" className="mx-auto max-w-xl space-y-3 rounded-lg border border-bad/40 bg-bad/10 p-6">
        <div className="flex items-center gap-2 font-medium"><AlertTriangle className="h-5 w-5 text-bad" />This screen hit a problem</div>
        <p className="text-sm text-bone/85">Something unexpected happened while showing this page. Your creations and settings are safe. Try again, or go back to the home screen.</p>
        <p className="timecode break-words text-xs text-mute">{this.state.error.message}</p>
        <div className="flex gap-2">
          <Button variant="primary" onClick={() => this.setState({ error: null })}>Try again</Button>
          <a href="/"><Button>Go home</Button></a>
        </div>
      </div>
    )
  }
}
