import { readFileSync, readdirSync } from 'node:fs'
import { join, relative } from 'node:path'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { CheckoutAPI } from '@/features/checkout/api'

const SOURCE_ROOT = join(process.cwd(), 'src')
const REPOSITORY_ROOT = join(process.cwd(), '..', '..')

function sources(dir: string = SOURCE_ROOT): string[] {
    return readdirSync(dir, { withFileTypes: true }).flatMap((entry) => {
        const path = join(dir, entry.name)
        if (entry.isDirectory()) return sources(path)
        return /\.tsx?$/.test(entry.name) && !/\.test\.tsx?$/.test(entry.name) ? [path] : []
    })
}

function read(path: string): string {
    return readFileSync(join(SOURCE_ROOT, path), 'utf8')
}

describe('the client secret and the card stay out of reach', () => {
    it('no source that handles the client secret stores or logs anything', () => {
        const handling = sources().filter((path) => /clientSecret/.test(readFileSync(path, 'utf8')))
        expect(handling.length).toBeGreaterThan(0)
        for (const path of handling) {
            const code = readFileSync(path, 'utf8')
            const name = relative(SOURCE_ROOT, path)
            expect(code, name).not.toMatch(/localStorage|console\./)
            // Only the order id is kept in session storage, by openPayment.ts.
            if (!name.endsWith(join('payjp', 'openPayment.ts'))) {
                expect(code, name).not.toMatch(/sessionStorage/)
            }
        }
    })

    it('no source has a card number or CVC field of its own', () => {
        for (const path of sources()) {
            expect(readFileSync(path, 'utf8'), relative(SOURCE_ROOT, path)).not.toMatch(/cc-number|cc-csc|cardNumber|\bcvc\b/i)
        }
    })

    it('the return page drops PAY.JP query and sends no referrer', () => {
        const page = read('features/checkout/pages/PayjpPaymentPage.tsx')
        expect(page).toContain('replaceState')
        expect(page).toContain("'no-referrer'")
    })

    it('the payment page polls only through the bounded checks', () => {
        const page = read('features/checkout/pages/PayjpPaymentPage.tsx')
        expect(page).not.toMatch(/setInterval|setTimeout\s*\(/)
        expect(page).toContain('pollWhileProcessing(checkStatus, STATUS_CHECKS)')
    })
})

describe('the demo build', () => {
    // payjp_demo_stage=on comes first; the two repository variables then switch the
    // store on (infra/terraform/demo/README.md). Unset, both are empty: the mock payment.
    const STORE_BUILD_SETTINGS = [
        'VITE_PAYJP_DEMO_TEST_ENABLED: ${{ vars.PAYJP_DEMO_TEST_ENABLED }}',
        'VITE_PAYJP_PUBLIC_KEY: ${{ vars.PAYJP_PUBLIC_KEY }}',
    ]

    it('switches PAY.JP on only from the two repository variables, never from a literal or a secret', () => {
        const workflows = join(REPOSITORY_ROOT, '.github', 'workflows')
        const lines = readdirSync(workflows).flatMap((name) =>
            readFileSync(join(workflows, name), 'utf8').split('\n')
                .filter((line) => line.includes('PAYJP'))
                .map((line) => `${name}: ${line.trim()}`))
        expect(lines).toEqual(STORE_BUILD_SETTINGS.map((setting) => `ci.yml: ${setting}`))
    })

    it('gives them to the Store build step alone', () => {
        const workflow = readFileSync(join(REPOSITORY_ROOT, '.github', 'workflows', 'ci.yml'), 'utf8')
        const steps = workflow.split(/\n(?=\s+- name: )/)
        const withPayjp = steps.filter((step) => step.includes('PAYJP'))
        expect(withPayjp).toHaveLength(1)
        expect(withPayjp[0].trim().split('\n')[0]).toBe('- name: Build Store for production')
        expect(withPayjp[0]).toContain('run: npm run build --workspace=store-web')
    })
})

describe('the PAY.JP calls', () => {
    afterEach(() => vi.unstubAllGlobals())

    it('post to the order and carry no body', async () => {
        const calls: Array<{ url: string; init: RequestInit }> = []
        vi.stubGlobal('localStorage', { getItem: () => null, setItem: () => {}, removeItem: () => {} })
        vi.stubGlobal('fetch', (url: string, init: RequestInit) => {
            calls.push({ url, init })
            return Promise.resolve({
                ok: true,
                status: 200,
                headers: { get: (name: string) => (name.toLowerCase() === 'content-type' ? 'application/json' : null) },
                json: async () => ({ outcome: 'PAID', order: { id: 42 } }),
            } as unknown as Response)
        })

        await CheckoutAPI.resume(42)
        await CheckoutAPI.paymentStatus(42)
        await CheckoutAPI.cancel(42)

        expect(calls.map((call) => call.url)).toEqual([
            '/api/user/checkout/42/resume',
            '/api/user/checkout/42/payment-status',
            '/api/user/checkout/42/cancel',
        ])
        for (const call of calls) {
            expect(call.init.method).toBe('POST')
            expect(call.init.body).toBeUndefined()
        }
    })
})

describe('a signed-out return from 3-D Secure (#169)', () => {
    const page = () => read('features/checkout/pages/PayjpPaymentPage.tsx')

    it('offers a Cognito sign-in that comes back to this payment, only for a checked order id', () => {
        const gate = page().slice(page().indexOf('if (!authStore.isLoggedIn()) {'), page().indexOf('if (!config || !validOrder) {'))
        expect(gate).toContain('const resumable = cognitoSession !== null && validOrder')
        expect(gate).toContain("navigate(resumable ? signInPath(orderId, returned) : '/login')")
    })

    it('never sends the customer to sign in by itself', () => {
        // Only a click leaves for the sign-in, so a failed sign-in cannot loop.
        const effects = page().split('useEffect(').slice(1).map((effect) => effect.slice(0, effect.indexOf('}, [')))
        for (const effect of effects) {
            expect(effect).not.toMatch(/signInPath|navigate\(['`]\/login/)
        }
    })

    it('asks the server before anything else once signed in, and never checks out again', () => {
        expect(page()).toContain('returned ? CheckoutAPI.paymentStatus(orderId) : CheckoutAPI.resume(orderId)')
        expect(page()).not.toContain('CheckoutAPI.submit')
    })
})
