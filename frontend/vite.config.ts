import path from 'node:path'
import { defineConfig } from 'vite'
import react from '@vitejs/plugin-react'
import tailwindcss from '@tailwindcss/vite'

export default defineConfig({
  plugins: [react(), tailwindcss()],
  resolve: { alias: { '@': path.resolve(__dirname, './src') } },
  server: { port: 5173, proxy: Object.fromEntries(['/api', '/healthz'].map(p => [p, process.env.VITE_PROXY_TARGET || 'http://localhost:8077'])) },
  build: {
    rollupOptions: {
      output: {
        manualChunks(id) {
          if (!id.includes('node_modules')) return
          if (/[\\/](react|react-dom|react-router|react-router-dom|scheduler)[\\/]/.test(id)) return 'react'
          if (/[\\/](radix-ui|@radix-ui|cmdk|sonner|next-themes)[\\/]/.test(id)) return 'ui'
          if (/[\\/](motion|framer-motion|motion-dom|motion-utils)[\\/]/.test(id)) return 'motion'
          if (/[\\/](@tanstack|lucide-react|qrcode\.react)[\\/]/.test(id)) return 'vendor'
        },
      },
    },
  },
})
