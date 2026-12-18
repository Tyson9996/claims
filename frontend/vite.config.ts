import { defineConfig } from 'vite';
import react from '@vitejs/plugin-react';

// Served by the SynOps Health container under /claims-dtp/ (nginx proxies /claims-dtp/api -> backend /api).
// Local ports can be overridden (e.g. on a shared server) via CA_FRONTEND_PORT / CA_BACKEND_PORT.
declare const process: { env: Record<string, string | undefined> };  // no @types/node installed
const FRONTEND_PORT = Number(process.env.CA_FRONTEND_PORT || 5177);
const BACKEND_PORT = Number(process.env.CA_BACKEND_PORT || 8003);

export default defineConfig({
  base: '/claims-dtp/',
  plugins: [react()],
  server: {
    port: FRONTEND_PORT,
    strictPort: true,
    host: '127.0.0.1',
    proxy: {
      '/claims-dtp/api': { target: `http://127.0.0.1:${BACKEND_PORT}`, rewrite: p => p.replace(/^\/claims-dtp/, '') },
    },
  },
});
