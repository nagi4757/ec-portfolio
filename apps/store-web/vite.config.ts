import { defineConfig, loadEnv } from 'vite'
import react from '@vitejs/plugin-react'
import tsconfigPaths from 'vite-tsconfig-paths'
import { publicEnvironmentProblems } from './src/features/checkout/payjp/publicEnvironment'

// https://vite.dev/config/
export default defineConfig(({ mode }) => {
  // Only VITE_* variables reach the bundle; none of them may be a secret key.
  const problems = publicEnvironmentProblems(loadEnv(mode, process.cwd(), 'VITE_'))
  if (problems.length > 0) {
    throw new Error(`Refusing to build: ${problems.join('; ')}`)
  }

  return {
    plugins: [react(), tsconfigPaths()],
    server: {
      host: '127.0.0.1',
      port: 5174,
      strictPort: true,
      proxy: {
        '/api': {
          target: 'http://127.0.0.1:8081',
          changeOrigin: true,
        },
      },
    },
  }
})
