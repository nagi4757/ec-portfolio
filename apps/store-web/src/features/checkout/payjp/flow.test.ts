import { describe, expect, it, vi } from 'vitest'
import { safeReturnTo } from '@ec/auth'
import { ApiError } from '@/lib/api'
import type { CheckoutResponse } from '@/types/checkout'
import type { Order } from '@/types/order'
import {
    STATUS_CHECKS,
    followUpOf,
    isSettled,
    pollWhileProcessing,
    paymentPath,
    returnUrl,
    signInPath,
    viewFrom,
    viewOf,
    viewOfError,
    widgetLocale,
} from '@/features/checkout/payjp/flow'
import type { PaymentView } from '@/features/checkout/payjp/flow'

const order = { id: 42, status: 'PAYMENT_PENDING' } as unknown as Order
const SECRET = 'pfw_test_secret_for_unit_tests'

function response(outcome: CheckoutResponse['outcome'], withSecret = false): CheckoutResponse {
    return {
        outcome,
        order,
        ...(withSecret ? { payment: { provider: 'payjp', paymentFlowId: 'pfw_1', clientSecret: SECRET } } : {}),
    }
}

describe('the payment page decides only from the server', () => {
    it('pays only with a secret the server handed out', () => {
        expect(viewOf(response('AWAITING_PAYMENT', true))).toEqual({ kind: 'pay', clientSecret: SECRET })
        // The status call carries no secret: the flow is payable, the page asks again.
        expect(viewOf(response('AWAITING_PAYMENT'))).toEqual({ kind: 'awaiting' })
    })

    it('never shows an unknown or processing payment as failed', () => {
        expect(viewOf(response('PENDING_CONFIRMATION'))).toEqual({ kind: 'processing' })
        expect(viewOfError(new TypeError('Failed to fetch'))).toEqual({ kind: 'unknown' })
        expect(viewOfError(new ApiError(500, 'INTERNAL_ERROR', 'x'))).toEqual({ kind: 'unknown' })
        expect(viewOfError(new ApiError(503, null, 'x'))).toEqual({ kind: 'unknown' })
        expect(isSettled({ kind: 'processing' })).toBe(false)
        expect(isSettled({ kind: 'unknown' })).toBe(false)
        expect(isSettled({ kind: 'awaiting' })).toBe(false)
    })

    it('settles on paid, a cancel, or the server refusing the payment', () => {
        expect(viewOf(response('PAID'))).toEqual({ kind: 'paid' })
        expect(viewOf(response('CANCELLED'))).toEqual({ kind: 'cancelled' })
        expect(viewOfError(new ApiError(402, 'PAYMENT_FAILED', 'x'))).toEqual({ kind: 'failed' })
        expect(viewOfError(new ApiError(404, 'ORDER_NOT_FOUND', 'x'))).toEqual({ kind: 'notFound' })
        for (const kind of ['paid', 'failed', 'cancelled'] as const) {
            expect(isSettled({ kind })).toBe(true)
        }
    })

    it('turns a failed call into a view rather than an exception', async () => {
        await expect(viewFrom(() => Promise.reject(new TypeError('offline')))).resolves.toEqual({ kind: 'unknown' })
        await expect(viewFrom(() => Promise.resolve(response('PAID')))).resolves.toEqual({ kind: 'paid' })
    })
})

describe('after confirmPayment returns', () => {
    it('lets a refused card try again on the same flow, and leaves the rest to the server', () => {
        expect(followUpOf({ type: 'payment_error' })).toBe('retryCard')
        expect(followUpOf({ type: 'validation_error' })).toBe('fixForm')
        for (const type of ['api_error', 'sdk_error', 'user_error', 'a_type_added_later']) {
            expect(followUpOf({ type }), type).toBe('checkStatus')
        }
        // Returning without an error is not a success either.
        expect(followUpOf(undefined)).toBe('checkStatus')
    })
})

describe('status checks', () => {
    it('stop after a bounded number of checks while the payment is processing', async () => {
        const check = vi.fn(async (): Promise<PaymentView> => ({ kind: 'processing' }))
        const sleep = vi.fn(async () => {})

        const view = await pollWhileProcessing(check, { attempts: 5, intervalMs: 2000, sleep })

        expect(view).toEqual({ kind: 'processing' })
        expect(check).toHaveBeenCalledTimes(5)
        expect(sleep).toHaveBeenCalledTimes(4)
        expect(sleep).toHaveBeenCalledWith(2000)
    })

    it('stop at the first answer that is not processing', async () => {
        const answers: PaymentView[] = [{ kind: 'processing' }, { kind: 'paid' }, { kind: 'processing' }]
        const check = vi.fn(async () => answers.shift() as PaymentView)

        const view = await pollWhileProcessing(check, { attempts: 5, intervalMs: 1, sleep: async () => {} })

        expect(view).toEqual({ kind: 'paid' })
        expect(check).toHaveBeenCalledTimes(2)
    })

    it('stop before any check that proceed refuses, the first one included', async () => {
        const check = vi.fn(async (): Promise<PaymentView> => ({ kind: 'processing' }))
        const answers = [true, true, false]

        const view = await pollWhileProcessing(check, { attempts: 5, intervalMs: 1, sleep: async () => {}, proceed: () => answers.shift() ?? true })
        expect(view).toEqual({ kind: 'processing' })
        expect(check).toHaveBeenCalledTimes(2)

        await expect(pollWhileProcessing(check, { attempts: 5, intervalMs: 1, proceed: () => false })).resolves.toEqual({ kind: 'processing' })
        expect(check).toHaveBeenCalledTimes(2)
    })

    it('are a handful, seconds apart', () => {
        expect(STATUS_CHECKS.attempts).toBeLessThanOrEqual(5)
        expect(STATUS_CHECKS.intervalMs).toBeGreaterThanOrEqual(1000)
    })
})

describe('the return from PAY.JP', () => {
    it('carries only the order id', () => {
        expect(returnUrl('http://127.0.0.1:5174', 42)).toBe('http://127.0.0.1:5174/checkout/payment/42/return')
    })

    it('shows the widget in a language payments.js has', () => {
        expect(widgetLocale('ja')).toBe('ja')
        expect(widgetLocale('ko')).toBe('en')
    })
})

describe('signing in again to the same payment (#169)', () => {
    const returnToOf = (path: string) => new URL(path, 'https://store.example').searchParams.get('returnTo')

    it('comes back to the same order, to the status check after 3-D Secure', () => {
        expect(signInPath(42, true)).toBe('/login?returnTo=%2Fcheckout%2Fpayment%2F42%2Freturn')
        expect(signInPath(42, false)).toBe('/login?returnTo=%2Fcheckout%2Fpayment%2F42')
        expect(returnToOf(signInPath(42, true))).toBe(paymentPath(42, true))
    })

    it('carries a path the sign-in accepts as it is, and nothing else', () => {
        for (const returned of [true, false]) {
            const returnTo = returnToOf(signInPath(7, returned)) ?? ''
            expect(safeReturnTo(returnTo, 'rejected')).toBe(returnTo)
            expect(returnTo).toMatch(/^\/checkout\/payment\/7(\/return)?$/)
            expect(returnTo).not.toMatch(/[?#]|secret|payment_flow|pfw_/)
        }
    })
})
