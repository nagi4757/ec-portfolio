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
        const answers = read('features/checkout/payjp/paymentAnswer.ts')
        expect(page).not.toMatch(/setInterval|setTimeout\s*\(/)
        expect(answers).not.toMatch(/setInterval|setTimeout\s*\(/)
        // The checks are STATUS_CHECKS, for the session that asked while the page is shown (#192).
        expect(page).toContain('checkWhileProcessing(checkStatus, session, () => active)')
        expect(page).not.toContain('pollWhileProcessing')
        expect(answers).toContain('options: PollOptions = STATUS_CHECKS')
    })

    it('signing out forgets the checkout before either sign-in ends (#192)', () => {
        const logout = /function handleLogout\(\) \{([\s\S]*?)\n {4}\}/.exec(read('App.tsx'))?.[1] ?? ''
        const forget = logout.indexOf('forgetCheckoutState();')
        expect(forget).toBeGreaterThan(-1)
        // A Cognito sign-out leaves the page: anything after it may never run.
        expect(forget).toBeLessThan(logout.indexOf('authStore.signOut()'))
    })
})

describe('a payment page whose sign-in has ended (#192)', () => {
    const page = () => read('features/checkout/pages/PayjpPaymentPage.tsx')

    it('takes the first look for the session too, and ends unless the page is gone', () => {
        const look = page().slice(page().indexOf('// First look'), page().indexOf('// The PAY.JP widget'))
        expect(look).toContain('actFor(session, async () => {')
        expect(look).toContain('if (active) show(view, session)')
        expect(look).toContain('if (active) end()')
    })

    it('drops the payment and says how to go on, not that the page is loading or unavailable', () => {
        const end = page().slice(page().indexOf('const end = useCallback'), page().indexOf('// PAY.JP returns here'))
        expect(end).toContain('setView(null)')
        expect(end).toContain('setEnded(true)')
        const gate = page().slice(page().indexOf('if (!config || !validOrder || ended) {'), page().indexOf('const settled ='))
        expect(gate).toContain("t(ended ? 'store.payjp.sessionChanged' : 'store.payjp.unavailable')")
        expect(gate).toContain('<Link to="/orders">')
        expect(gate).not.toMatch(/orderId|view\b/)
    })

    it('shows the member signed in now in the header after another tab changed the sign-in', () => {
        const header = read('App.tsx').slice(0, read('App.tsx').indexOf('function CognitoSessionWatcher'))
        expect(header).toContain("window.addEventListener('storage', changed)")
        expect(header).toContain("window.removeEventListener('storage', changed)")
        expect(header).toContain('[location.pathname, user?.id]')
    })
})

describe('the demo build', () => {
    // payjp_demo_stage=on comes first; a reviewed change of the two literals in ci.yml
    // then switches the store on, and that change starts the store release (#195,
    // infra/terraform/demo/README.md). A repository variable or a secret would not.
    const ENABLED = /^ci\.yml: VITE_PAYJP_DEMO_TEST_ENABLED: '(true|false)'$/
    const PUBLIC_KEY = /^ci\.yml: VITE_PAYJP_PUBLIC_KEY: '(pk_test_[A-Za-z0-9]+)?'$/

    function payjpLines(): string[] {
        const workflows = join(REPOSITORY_ROOT, '.github', 'workflows')
        return readdirSync(workflows).flatMap((name) =>
            readFileSync(join(workflows, name), 'utf8').split('\n')
                .filter((line) => line.includes('PAYJP'))
                .map((line) => `${name}: ${line.trim()}`))
    }

    it('switches PAY.JP only through two literals in ci.yml, never a variable or a secret', () => {
        const lines = payjpLines()
        expect(lines).toHaveLength(2)
        expect(lines[0]).toMatch(ENABLED)
        expect(lines[1]).toMatch(PUBLIC_KEY)
    })

    it('names a test public key whenever it is on, and none while it is off', () => {
        const [enabled, publicKey] = payjpLines()
        const on = enabled.match(ENABLED)?.[1] === 'true'
        const key = publicKey.match(PUBLIC_KEY)?.[1] ?? ''
        expect(key !== '').toBe(on)
    })

    it('keeps PAY.JP on in this revision', () => {
        // The change that turns it off edits this expectation with the two literals.
        expect(payjpLines()).toEqual([
            "ci.yml: VITE_PAYJP_DEMO_TEST_ENABLED: 'true'",
            "ci.yml: VITE_PAYJP_PUBLIC_KEY: 'pk_test_487a853d21ed7cfe2cd91746'",
        ])
    })

    it('gives them to the Store build step alone', () => {
        const workflow = readFileSync(join(REPOSITORY_ROOT, '.github', 'workflows', 'ci.yml'), 'utf8')
        const steps = workflow.split(/\n(?=\s+- name: )/)
        const withPayjp = steps.filter((step) => step.includes('PAYJP'))
        expect(withPayjp).toHaveLength(1)
        expect(withPayjp[0].trim().split('\n')[0]).toBe('- name: Build Store for production')
        expect(withPayjp[0]).toMatch(/^\s+(run: )?npm run build --workspace=store-web$/m)
        expect(withPayjp[0]).not.toContain('admin-web')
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
        const gate = page().slice(page().indexOf('if (!authStore.isLoggedIn()) {'), page().indexOf('if (!config || !validOrder || ended) {'))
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

    it('comes back to this payment from either sign-in on the sign-in page', () => {
        // While Cognito is on, members who are not linked yet sign in with the legacy form below it.
        const login = read('features/auth/pages/LoginPage.tsx')
        expect(login).toContain("returnTo={params.get('returnTo') ?? undefined}")
        expect(login).toContain("navigate(safeReturnTo(params.get('returnTo')), { replace: true })")
        expect(login.match(/navigate\(/g)).toHaveLength(1)
    })
})
