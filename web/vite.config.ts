import { defineConfig } from 'vite';
import react from '@vitejs/plugin-react';

// Dev: the Python server runs on :8000; the page proxies /ws and /healthz to it.
export default defineConfig({
  plugins: [react()],
  build: { outDir: 'dist' },
  server: {
    proxy: {
      '/ws': { target: 'ws://localhost:8000', ws: true },
      '/healthz': 'http://localhost:8000',
    },
  },
});
