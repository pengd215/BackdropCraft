import { defineConfig } from 'vite'
import vue from '@vitejs/plugin-vue'

// Production is served by FastAPI at the same origin. No credentialed CORS proxy.
export default defineConfig({
  plugins: [vue()],
  base: '/',
  build: { outDir: 'dist', emptyOutDir: true, target: 'es2022' },
})
