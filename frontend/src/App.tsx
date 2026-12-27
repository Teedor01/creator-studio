import { Route, Routes } from 'react-router-dom'
import AppShell from '@/components/AppShell'
import CreatePage from '@/pages/CreatePage'
import ImageStudio from '@/pages/ImageStudio'
import VideoStudio from '@/pages/VideoStudio'
import CreationsPage from '@/pages/CreationsPage'
import HistoryPage from '@/pages/HistoryPage'
import PromptsPage from '@/pages/PromptsPage'
import SettingsPage from '@/pages/SettingsPage'

export default function App() {
  return (
    <Routes>
      <Route element={<AppShell />}>
        <Route index element={<CreatePage />} />
        <Route path="image" element={<ImageStudio />} />
        <Route path="video" element={<VideoStudio />} />
        <Route path="creations" element={<CreationsPage />} />
        <Route path="history" element={<HistoryPage />} />
        <Route path="prompts" element={<PromptsPage />} />
        <Route path="settings" element={<SettingsPage />} />
        <Route path="*" element={<p className="text-mute">That page does not exist.</p>} />
      </Route>
    </Routes>
  )
}
