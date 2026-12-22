import { readFileSync } from 'node:fs'
import { join } from 'node:path'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { PaymentAdminApi } from '@/features/payment/api'
import { checkOfError, checkOfResponse, closeOfResponse, PAYMENT_CHECK_MESSAGE_KEY } from '@/features/payment/recheck'
import { ApiError } from '@/lib/api'
import { ORDER_STATUS_TRANSITIONS } from '@/types/order'
import type { Order } from '@/types/order'

const SOURCE_ROOT = join(process.cwd(), 'src')
const readSource = (relativePath: string) => readFileSync(join(SOURCE_ROOT, relativePath), 'utf8')

const order = (status: Order['status']): Order =>
    ({ id: 41, status, items: [], totalAmount: 1000, shippingAddress: null, createdAt: null }) as Order

function respond(status: number, body: unknown): Response {
    return {
        ok: status >= 200 && status < 300,
        status,
        headers: { get: (name: string) => (name.toLowerCase() === 'content-type' ? 'application/json' : null) },
        json: async () => body,
    } as unknown as Response
}

beforeEach(() => {
    // The API client reads the admin token from storage; none is stored here.
    const storage = { getItem: () => null, setItem: () => undefined, removeItem: () => undefined }
    vi.stubGlobal('localStorage', storage)
    vi.stubGlobal('sessionStorage', storage)
})

afterEach(() => {
    vi.unstubAllGlobals()
})

describe('admin payment check', () => {
    it('posts to the order payment reconcile with no body and no key', async () => {
        const calls: { url: string; init: RequestInit }[] = []
        vi.stubGlobal('fetch', (url: string, init: RequestInit) => {
            calls.push({ url, init })
            return Promise.resolve(respond(202, { outcome: 'PENDING_CONFIRMATION', order: order('PAYMENT_PENDING') }))
        })

        const result = await PaymentAdminApi.reconcile(41)

        expect(calls).toHaveLength(1)
        expect(calls[0].url).toMatch(/\/api\/admin\/orders\/41\/payment\/reconcile$/)
        expect(calls[0].init.method).toBe('POST')
        expect(calls[0].init.body).toBeUndefined()
        expect(JSON.stringify(calls[0].init.headers ?? {})).not.toMatch(/Idempotency-Key/i)
        expect(result.outcome).toBe('PENDING_CONFIRMATION')
    })

    it('shows what the provider decided, and an open payment as still open', () => {
        expect(checkOfResponse({ outcome: 'PAID', order: order('PENDING') })).toEqual({ kind: 'paid', order: order('PENDING') })
        expect(checkOfResponse({ outcome: 'AWAITING_PAYMENT', order: order('PAYMENT_PENDING') }).kind).toBe('open')
        expect(checkOfResponse({ outcome: 'PENDING_CONFIRMATION', order: order('PAYMENT_PENDING') }).kind).toBe('open')
        expect(checkOfResponse({ outcome: 'CANCELLED', order: order('CANCELLED') }).kind).toBe('error')
    })

    it('maps a failed payment, no payment, the limit and a lost answer', () => {
        expect(checkOfError(new ApiError(402, 'PAYMENT_FAILED', 'x'))).toEqual({ kind: 'failed' })
        expect(checkOfError(new ApiError(404, 'ORDER_NOT_FOUND', 'x'))).toEqual({ kind: 'notFound' })
        // With the mock provider the path has no handler at all.
        expect(checkOfError(new ApiError(404, null, 'x'))).toEqual({ kind: 'notFound' })
        expect(checkOfError(new ApiError(429, 'TOO_MANY_REQUESTS', 'x'))).toEqual({ kind: 'limited' })
        expect(checkOfError(new TypeError('network'))).toEqual({ kind: 'error' })
        expect(checkOfError(new ApiError(500, 'INTERNAL_SERVER_ERROR', 'x'))).toEqual({ kind: 'error' })
    })

    it('has a message for every result', () => {
        expect(Object.keys(PAYMENT_CHECK_MESSAGE_KEY).sort()).toEqual(['closed', 'error', 'failed', 'limited', 'notFound', 'open', 'paid'])
    })

    it('offers the check only for an unconfirmed payment, guarded against a second click', () => {
        const page = readSource('features/orders/pages/AdminOrderDetailPage.tsx')

        expect(page).toContain('PaymentAdminApi.reconcile')
        expect(page).toContain("order.status === 'PAYMENT_PENDING' && (")
        expect(page).toContain('checkingPaymentRef.current')
        expect(page).toMatch(/disabled=\{checkingPayment \|\| updating\}/)
    })

    it('closes an open payment with a post to the order payment cancel, with no body and no key (#193)', async () => {
        const calls: { url: string; init: RequestInit }[] = []
        vi.stubGlobal('fetch', (url: string, init: RequestInit) => {
            calls.push({ url, init })
            return Promise.resolve(respond(200, { outcome: 'CANCELLED', order: order('CANCELLED') }))
        })

        const result = await PaymentAdminApi.close(41)

        expect(calls).toHaveLength(1)
        expect(calls[0].url).toMatch(/\/api\/admin\/orders\/41\/payment\/cancel$/)
        expect(calls[0].init.method).toBe('POST')
        expect(calls[0].init.body).toBeUndefined()
        expect(JSON.stringify(calls[0].init.headers ?? {})).not.toMatch(/Idempotency-Key/i)
        expect(result.outcome).toBe('CANCELLED')
    })

    it('shows a close as closed, a payment completed first as paid, and an undecided one as still open (#193)', () => {
        expect(closeOfResponse({ outcome: 'CANCELLED', order: order('CANCELLED') })).toEqual({ kind: 'closed', order: order('CANCELLED') })
        expect(closeOfResponse({ outcome: 'PAID', order: order('PENDING') })).toEqual({ kind: 'paid', order: order('PENDING') })
        expect(closeOfResponse({ outcome: 'PENDING_CONFIRMATION', order: order('PAYMENT_PENDING') }).kind).toBe('open')
        // A check still never reads CANCELLED as an answer.
        expect(checkOfResponse({ outcome: 'CANCELLED', order: order('CANCELLED') }).kind).toBe('error')
    })

    it('offers the close only for an unconfirmed payment, after a confirmation, behind the same guard (#193)', () => {
        const page = readSource('features/orders/pages/AdminOrderDetailPage.tsx')
        const close = page.slice(page.indexOf('async function closePayment'), page.indexOf('async function askPayment'))

        expect(close).toContain("if (!confirm(t('admin.order.paymentCheck.closeConfirm'))) return")
        expect(close.indexOf('confirm(')).toBeLessThan(close.indexOf('PaymentAdminApi.close'))
        const section = page.slice(page.indexOf("order.status === 'PAYMENT_PENDING' && ("))
        expect(section.slice(0, section.indexOf('isRefundable(order.status)'))).toContain('onClick={closePayment}')
        expect(page.match(/disabled=\{checkingPayment \|\| updating\}/g)).toHaveLength(2)
    })

    it('gives the operator no way to settle a payment by hand', () => {
        // Only the provider's answer settles a payment: no transition out of
        // PAYMENT_PENDING, and the page sends no status update for it.
        expect(ORDER_STATUS_TRANSITIONS.PAYMENT_PENDING).toEqual([])
        const page = readSource('features/orders/pages/AdminOrderDetailPage.tsx')
        expect(page).not.toMatch(/updateStatus\([^)]*'(PENDING|CANCELLED)'/)
    })
})
