import { defineConfig } from 'vite';
import react from '@vitejs/plugin-react';

// Dev environment — port 5175, proxies to backend dev server on :8001
export default defineConfig({
  plugins: [react()],
  server: {
    port: 5175,
    strictPort: true,
    proxy: {
      '/api': 'http://127.0.0.1:8002',
    },
  },
});
