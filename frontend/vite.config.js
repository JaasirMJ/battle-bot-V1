import { defineConfig } from 'vite'
import react from '@vitejs/plugin-react'

// Dev: the frontend on http://localhost:5173 proxies /api to the FastAPI backend on :8000.
// Hosted: set VITE_API_URL to the backend URL (Vercel / Netlify env var).
export default defineConfig({
  plugins: [react()],
  server: {
    port: 5173,
    proxy: { '/api': 'http://localhost:8000' },
  },
})
