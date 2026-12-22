import { readFileSync } from 'node:fs'
import { join } from 'node:path'
import { describe, expect, it } from 'vitest'
import { storeJa } from '@/i18n/locales/ja'
import { storeKo } from '@/i18n/locales/ko'
import { DEMO_PAYMENT_METHOD_TRANSLATION_KEY, DEMO_PAYMENT_METHODS } from '@/types/checkout'
import { ORDER_STATUS_TRANSLATION_KEY, type OrderStatus } from '@/types/order'

const SOURCE_ROOT = join(process.cwd(), 'src')

function readSource(relativePath: string): string {
    return readFileSync(join(SOURCE_ROOT, relativePath), 'utf8')
}

function lookup(bundle: unknown, path: string): unknown {
    return path.split('.').reduce<unknown>(
        (node, segment) =>
            node && typeof node === 'object' ? (node as Record<string, unknown>)[segment] : undefined,
        bundle,
    )
}

describe('checkout is the only order creation path', () => {
    it('no production source calls the removed order creation endpoint', () => {
        const orderApi = readSource('features/orders/api.ts')
        const checkoutPage = readSource('features/orders/pages/CheckoutPage.tsx')

        // POST /api/user/orders no longer exists: an order is created by paying.
        expect(orderApi).not.toContain('place:')
        expect(orderApi).not.toMatch(/api\.post<Order>\(BASE,/)
        expect(checkoutPage).not.toContain('OrderAPI.place')
        expect(checkoutPage).toContain('CheckoutAPI.submit')
    })

    it('the checkout page never sends a client-computed amount', () => {
        const checkoutPage = readSource('features/orders/pages/CheckoutPage.tsx')
        const submitCall = checkoutPage.slice(
            checkoutPage.indexOf('submitForSession('),
            checkoutPage.indexOf('idempotencyKey, {'),
        )

        expect(submitCall).toContain('shippingAddress')
        expect(submitCall).toContain('paymentMethodId')
        expect(submitCall).not.toMatch(/amount|total/i)
    })

    it('does not poll on an unresolved charge', () => {
        const checkoutPage = readSource('features/orders/pages/CheckoutPage.tsx')
        const submission = readSource('features/checkout/submission.ts')

        // An automatic retry loop would hammer the gateway on every timeout. Re-checking
        // is an explicit user action.
        expect(checkoutPage).not.toMatch(/setInterval|setTimeout\s*\(/)
        expect(submission).not.toMatch(/setInterval|setTimeout\s*\(/)
    })

    it('clears the key only on terminal outcomes', () => {
        // The checkout page sends through submission.ts, which acts on the answer (#192).
        const submission = readSource('features/checkout/submission.ts')
        const pendingBranch = submission.slice(
            submission.indexOf("result.outcome === 'PENDING_CONFIRMATION'"),
            submission.indexOf('clearIdempotencyKey()'),
        )

        // The 202 branch must return before any clear happens.
        expect(pendingBranch).toContain('showPendingConfirmation(true)')
        expect(pendingBranch).not.toContain('clearIdempotencyKey')

        // A reused-key conflict must not silently mint a new key either.
        const conflictBranch = submission.slice(
            submission.indexOf("isApiErrorCode(cause, 'PAYMENT_IDEMPOTENCY_CONFLICT')"),
            submission.indexOf("isApiErrorCode(cause, 'PRODUCT_NOT_AVAILABLE')"),
        )
        expect(conflictBranch).toContain('idempotencyConflict')
        expect(conflictBranch).not.toContain('clearIdempotencyKey')
    })

    it('keeps the key when PAY.JP is draining', () => {
        const submission = readSource('features/checkout/submission.ts')
        const drainBranch = submission.slice(
            submission.indexOf("isApiErrorCode(cause, 'NEW_PAYMENTS_SUSPENDED')"),
            submission.indexOf("isApiErrorCode(cause, 'PAYMENT_ATTEMPT_IN_PROGRESS')"),
        )

        // Nothing was reserved; a later retry of the same purchase uses the same key.
        expect(drainBranch).toContain('store.checkout.paymentsSuspended')
        expect(drainBranch).not.toContain('clearIdempotencyKey')
    })
})

describe('order status presentation', () => {
    it('maps every status, including the new reserved state', () => {
        const statuses: OrderStatus[] = [
            'LEGACY_UNPAID', 'PAYMENT_PENDING', 'PENDING',
            'PREPARING', 'SHIPPED', 'DELIVERED', 'CANCELLED',
        ]

        statuses.forEach((status) => {
            expect(ORDER_STATUS_TRANSLATION_KEY[status]).toBeTruthy()
        })
        expect(ORDER_STATUS_TRANSLATION_KEY.PAYMENT_PENDING).toBe('store.order.status.paymentPending')
    })

    it('shows the reserved state in words, not as the enum name', () => {
        const key = ORDER_STATUS_TRANSLATION_KEY.PAYMENT_PENDING

        expect(lookup(storeKo, key)).toBe('결제 확인 중')
        expect(lookup(storeJa, key)).toBe('決済確認中')
    })

    it('shows the legacy unpaid state in words', () => {
        const key = ORDER_STATUS_TRANSLATION_KEY.LEGACY_UNPAID

        expect(lookup(storeKo, key)).toBeTruthy()
        expect(lookup(storeJa, key)).toBeTruthy()
    })

    it('offers direct cancellation only for an unpaid legacy order', () => {
        const detailPage = readSource('features/orders/pages/OrderDetailPage.tsx')

        // PENDING means paid, so it never gets the plain cancel button. The rule now
        // lives in types/refund.ts and the page defers to it.
        expect(detailPage).toContain('isDirectlyCancellable(order.status)')
        expect(detailPage).not.toContain("order.status !== 'PENDING'")
        expect(detailPage).not.toContain("{order.status === 'PENDING' && (")

        const refundTypes = readSource('types/refund.ts')
        expect(refundTypes).toContain("status === 'LEGACY_UNPAID'")
    })

    it('refreshes the cart badge from the server after a successful checkout', () => {
        const checkoutPage = readSource('features/orders/pages/CheckoutPage.tsx')
        const submission = readSource('features/checkout/submission.ts')
        const successBranch = submission.slice(
            submission.indexOf('clearIdempotencyKey()'),
            submission.indexOf('navigate(`/orders/'),
        )

        // Cleanup only removes the reserved lines, so anything added during the
        // payment survives and the badge must reflect that instead of being zeroed.
        expect(successBranch).toContain('deps.cartQuantity()')
        expect(successBranch).not.toContain('setTotalQuantity(0)')
        expect(checkoutPage).toContain('cartQuantity: async () => (await CartAPI.get()).totalQuantity')
    })

    it('acts on every checkout and payment answer only for the session that asked (#192)', () => {
        const checkoutPage = readSource('features/orders/pages/CheckoutPage.tsx')
        const paymentPage = readSource('features/checkout/pages/PayjpPaymentPage.tsx')

        // The checkout page leaves the answer to submission.ts, and its own cart fetch
        // touches the badge only for the session that fetched it.
        expect(checkoutPage).not.toMatch(/CheckoutAPI\.submit\(/)
        expect(checkoutPage).toContain('if (authStore.isCurrent(session)) cartStore.setTotalQuantity(data.totalQuantity)')

        // The first look takes the session before it starts; every click acts for the
        // session the payment on screen was opened for, never for whoever is signed in
        // at the click, and ends the page once it has ended (actFor). Each hands it to
        // show(), which records nothing for another session.
        const shows = paymentPage.match(/show\([^)]*\)[^\n]*/g) ?? []
        expect(shows.length).toBe(4)
        for (const call of shows) expect(call).toMatch(/, session\)$/)
        expect(paymentPage.match(/const session = authStore\.session\(\)/g)?.length).toBe(1)
        expect(paymentPage.match(/authStore\.session\(\)/g)?.length).toBe(1)
        expect(paymentPage.match(/void guarded\(\(\) => actFor\(openedSessionRef\.current, /g)?.length).toBe(4)
        expect(paymentPage.match(/, end\)\)\n/g)?.length).toBe(4)
        expect(paymentPage).toContain('if (!recordPaymentView(orderId, next, session)) return\n        openedSessionRef.current = session\n')
        expect(paymentPage).toContain('if (!config || !validOrder || ended) {')
        // The confirm and what follows it are confirmAndCheck's, for the session the
        // widget was opened for (payjp/sessionChange.test.ts); a cancel that returns for
        // an earlier session shows no notice either.
        expect(paymentPage).toMatch(/actFor\(openedSessionRef\.current, \(session\) => confirmAndCheck\(session, \{\n/)
        expect(paymentPage.match(/widgets\.confirmPayment\(/g)?.length).toBe(1)
        expect(paymentPage.match(/if \(!authStore\.isCurrent\(session\)\) return/g)?.length).toBe(1)
        expect(paymentPage).toMatch(/await viewFrom\(\(\) => CheckoutAPI\.cancel\(orderId\)\)\n\s*if \(!authStore\.isCurrent\(session\)\) return\n/)
        expect(paymentPage).not.toContain('authStore.getUser()')
        expect(paymentPage).not.toContain('cartStore')
    })

    it('translates every demo payment method in both locales', () => {
        DEMO_PAYMENT_METHODS.forEach((method) => {
            const key = DEMO_PAYMENT_METHOD_TRANSLATION_KEY[method]
            expect(lookup(storeKo, key), `ko ${key}`).toBeTruthy()
            expect(lookup(storeJa, key), `ja ${key}`).toBeTruthy()
        })
    })

    it('translates every checkout outcome message in both locales', () => {
        const keys = [
            'store.checkout.declined',
            'store.checkout.failed',
            'store.checkout.idempotencyConflict',
            'store.checkout.pendingConfirmation.title',
            'store.checkout.pendingConfirmation.description',
            'store.checkout.pendingConfirmation.retry',
            'store.checkout.demoPayment.title',
            'store.checkout.demoPayment.notice',
        ]

        keys.forEach((key) => {
            expect(lookup(storeKo, key), `ko ${key}`).toBeTruthy()
            expect(lookup(storeJa, key), `ja ${key}`).toBeTruthy()
        })
    })
})
