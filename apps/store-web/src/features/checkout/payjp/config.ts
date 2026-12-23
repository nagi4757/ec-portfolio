/**
 * PAY.JP in the store runs in test mode only (ADR-004): it is on only when the build
 * is given an explicit switch and a PAY.JP test public key. A developer machine sets
 * the local switch; the Demo build sets the demo switch and the key from two reviewed
 * literals in ci.yml, changed once the API has PAY.JP on (payjp_demo_stage=on, #195).
 * Without both, the build keeps the mock payment.
 *
 * Only the public key ever reaches the browser. The secret key stays on the server;
 * vite.config.ts refuses a build whose public environment looks like a secret key.
 */

const TEST_PUBLIC_KEY = /^pk_test_[A-Za-z0-9]+$/

export type PayjpConfig = { publicKey: string }

export type PayjpEnvironment = {
    VITE_PAYJP_LOCAL_TEST_ENABLED?: string
    VITE_PAYJP_DEMO_TEST_ENABLED?: string
    VITE_PAYJP_PUBLIC_KEY?: string
}

/** The PAY.JP settings of this build, or null when PAY.JP is off or not a test key. */
export function payjpConfig(
    // Read field by field, so the build inlines these values and nothing else.
    env: PayjpEnvironment = {
        VITE_PAYJP_LOCAL_TEST_ENABLED: import.meta.env.VITE_PAYJP_LOCAL_TEST_ENABLED,
        VITE_PAYJP_DEMO_TEST_ENABLED: import.meta.env.VITE_PAYJP_DEMO_TEST_ENABLED,
        VITE_PAYJP_PUBLIC_KEY: import.meta.env.VITE_PAYJP_PUBLIC_KEY,
    },
): PayjpConfig | null {
    if (env.VITE_PAYJP_LOCAL_TEST_ENABLED !== 'true' && env.VITE_PAYJP_DEMO_TEST_ENABLED !== 'true') return null
    const publicKey = env.VITE_PAYJP_PUBLIC_KEY?.trim() ?? ''
    // A live key, or anything else, keeps PAY.JP off: no live payment from this build.
    return TEST_PUBLIC_KEY.test(publicKey) ? { publicKey } : null
}
