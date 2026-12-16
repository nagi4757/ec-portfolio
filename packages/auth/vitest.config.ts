import { defineConfig } from 'vitest/config'

export default defineConfig({
    test: {
        // The session is driven through injected storage and navigation and a
        // stubbed fetch, so no DOM is needed.
        environment: 'node',
        include: ['src/**/*.test.ts'],
    },
})
