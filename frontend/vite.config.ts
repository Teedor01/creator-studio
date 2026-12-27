import { defineConfig } from 'vitest/config'
import react from '@vitejs/plugin-react'
import { fileURLToPath, URL } from 'node:url'

// In development the Vite server proxies /api to the FastAPI backend, so the browser only
// ever talks to the studio backend and never to Crynux directly.
export default defineConfig({
  plugins: [react()],
  resolve: { alias: { '@': fileURLToPath(new URL('./src', import.meta.url)) } },
  server: {
    port: 5173,
    fs: { allow: ['..'] },        // shared/limits.json lives one level above the frontend
    proxy: { '/api': { target: process.env.VITE_BACKEND_URL ?? 'http://127.0.0.1:8000', changeOrigin: true } },
  },
  build: { rollupOptions: { input: { main: fileURLToPath(new URL('./index.html', import.meta.url)), miniapp: fileURLToPath(new URL('./miniapp.html', import.meta.url)) } } },
  test: { environment: 'jsdom', setupFiles: ['./src/test/setup.ts'], css: false },
})
