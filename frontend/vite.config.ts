import { defineConfig, type ProxyOptions } from 'vite';
import react from '@vitejs/plugin-react';
import tailwindcss from '@tailwindcss/vite';

const apiTarget = process.env.VITE_API_PROXY_TARGET || 'http://127.0.0.1:8000';

function withBackendUnavailableHandler(proxy: Parameters<NonNullable<ProxyOptions['configure']>>[0]) {
  proxy.on('error', (_err, _req, res) => {
    if ('writeHead' in res && !res.headersSent) {
      res.writeHead(502, { 'Content-Type': 'application/json' });
      res.end(
        JSON.stringify({
          detail:
            `Backend API is unreachable at ${apiTarget}. Start the FastAPI server and try again.`,
        }),
      );
    }
  });
}

export default defineConfig({
  plugins: [react(), tailwindcss()],
  server: {
    port: 5173,
    proxy: {
      '/api': {
        target: apiTarget,
        changeOrigin: true,
        configure: withBackendUnavailableHandler,
      },
      '/health': {
        target: apiTarget,
        changeOrigin: true,
        configure: withBackendUnavailableHandler,
      },
    },
  },
  test: {
    environment: 'jsdom',
    globals: true,
    setupFiles: ['./src/test-setup.ts'],
  },
});
