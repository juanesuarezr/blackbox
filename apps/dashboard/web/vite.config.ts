import react from '@vitejs/plugin-react'
import { defineConfig, loadEnv } from 'vite'

export default defineConfig(({ mode }) => ({
  plugins: [react()],
  server: {
    host: '127.0.0.1',
    proxy: {
      '/api': {
        target: loadEnv(mode, '.', 'BLACKBOX_').BLACKBOX_API ?? 'http://127.0.0.1:8080',
        changeOrigin: false, // the API compares Origin with Host
      },
    },
  },
}))
