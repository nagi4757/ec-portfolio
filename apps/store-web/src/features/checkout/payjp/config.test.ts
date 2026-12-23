import { describe, expect, it } from 'vitest'
import { payjpConfig } from '@/features/checkout/payjp/config'
import { publicEnvironmentProblems } from '@/features/checkout/payjp/publicEnvironment'

// Shaped like keys, valid for nothing. Split so no scanner takes them for leaks.
const TEST_PUBLIC_KEY = 'pk_' + 'test_storewebdummy'
const LIVE_PUBLIC_KEY = 'pk_' + 'live_storewebdummy'
const TEST_SECRET_KEY = 'sk_' + 'test_storewebdummy'
const LIVE_SECRET_KEY = 'sk_' + 'live_storewebdummy'

describe('PAY.JP in the store', () => {
    it('is off unless the build is given the switch and a test public key', () => {
        expect(payjpConfig({})).toBeNull()
        expect(payjpConfig({ VITE_PAYJP_PUBLIC_KEY: TEST_PUBLIC_KEY })).toBeNull()
        expect(payjpConfig({ VITE_PAYJP_LOCAL_TEST_ENABLED: 'true' })).toBeNull()
        expect(payjpConfig({ VITE_PAYJP_LOCAL_TEST_ENABLED: '1', VITE_PAYJP_PUBLIC_KEY: TEST_PUBLIC_KEY })).toBeNull()
        expect(payjpConfig({ VITE_PAYJP_LOCAL_TEST_ENABLED: 'true', VITE_PAYJP_PUBLIC_KEY: TEST_PUBLIC_KEY }))
            .toEqual({ publicKey: TEST_PUBLIC_KEY })
    })

    it('is on in the Demo build with the demo switch and a test public key', () => {
        expect(payjpConfig({ VITE_PAYJP_DEMO_TEST_ENABLED: 'true', VITE_PAYJP_PUBLIC_KEY: TEST_PUBLIC_KEY }))
            .toEqual({ publicKey: TEST_PUBLIC_KEY })
        // Empty values, or a switch other than 'true', keep the mock payment.
        expect(payjpConfig({ VITE_PAYJP_DEMO_TEST_ENABLED: '', VITE_PAYJP_PUBLIC_KEY: '' })).toBeNull()
        expect(payjpConfig({ VITE_PAYJP_DEMO_TEST_ENABLED: 'true', VITE_PAYJP_PUBLIC_KEY: '' })).toBeNull()
        expect(payjpConfig({ VITE_PAYJP_DEMO_TEST_ENABLED: 'TRUE', VITE_PAYJP_PUBLIC_KEY: TEST_PUBLIC_KEY })).toBeNull()
        expect(payjpConfig({ VITE_PAYJP_DEMO_TEST_ENABLED: 'false', VITE_PAYJP_PUBLIC_KEY: TEST_PUBLIC_KEY })).toBeNull()
    })

    it('never runs with a live key or a secret key', () => {
        for (const key of [LIVE_PUBLIC_KEY, TEST_SECRET_KEY, LIVE_SECRET_KEY, 'pk_test_', 'pk_test_x y']) {
            expect(payjpConfig({ VITE_PAYJP_LOCAL_TEST_ENABLED: 'true', VITE_PAYJP_PUBLIC_KEY: key })).toBeNull()
            expect(payjpConfig({ VITE_PAYJP_DEMO_TEST_ENABLED: 'true', VITE_PAYJP_PUBLIC_KEY: key })).toBeNull()
        }
    })
})

describe('the public build environment', () => {
    it('accepts a test public key', () => {
        expect(publicEnvironmentProblems({
            VITE_PAYJP_LOCAL_TEST_ENABLED: 'true',
            VITE_PAYJP_PUBLIC_KEY: TEST_PUBLIC_KEY,
            VITE_API_BASE_URL: '',
        })).toEqual([])
    })

    it('refuses a secret key or a live public key in any public variable, naming only the variable', () => {
        const problems = publicEnvironmentProblems({
            VITE_PAYJP_PUBLIC_KEY: TEST_SECRET_KEY,
            VITE_SOMETHING: `prefix ${LIVE_SECRET_KEY}`,
            VITE_OTHER: LIVE_PUBLIC_KEY,
        })

        expect(problems).toHaveLength(3)
        expect(problems.join(' ')).toContain('VITE_PAYJP_PUBLIC_KEY')
        for (const value of [TEST_SECRET_KEY, LIVE_SECRET_KEY, LIVE_PUBLIC_KEY]) {
            expect(problems.join(' ')).not.toContain(value)
        }
    })

    it('ignores variables that never reach the bundle', () => {
        expect(publicEnvironmentProblems({ PAYJP_TEST_SECRET_KEY: TEST_SECRET_KEY })).toEqual([])
    })
})
