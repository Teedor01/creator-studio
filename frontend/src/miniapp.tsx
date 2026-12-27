import React from 'react'
import ReactDOM from 'react-dom/client'
import { MemoryRouter } from 'react-router-dom'
import App from './App'
import AuthGate from '@/components/AuthGate'
import { AuthProvider } from '@/lib/auth'
import { ToastProvider } from '@/components/ui/toast'
import { startTelegram } from '@/lib/telegram'
import './index.css'

// Telegram Mini App entry point. Same pages and components as the web app; this file only adds the Telegram layer.
// A MemoryRouter is used because Telegram carries its launch parameters in the URL hash and every launch starts at Home.
startTelegram()

ReactDOM.createRoot(document.getElementById('root')!).render(
  <React.StrictMode>
    <MemoryRouter>
      <ToastProvider>
        <AuthProvider mode="miniapp">
          <AuthGate><App /></AuthGate>
        </AuthProvider>
      </ToastProvider>
    </MemoryRouter>
  </React.StrictMode>,
)
