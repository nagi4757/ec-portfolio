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
    it('never switches PAY.JP on', () => {
        const workflows = join(REPOSITORY_ROOT, '.github', 'workflows')
        for (const name of readdirSync(workflows)) {
            expect(readFileSync(join(workflows, name), 'utf8'), name).not.toContain('VITE_PAYJP')
        }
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
