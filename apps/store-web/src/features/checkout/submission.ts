import { clearIdempotencyKey } from '@/features/checkout/idempotency'
import { handOffClientSecret, openPaymentOrderId, rememberOpenPayment } from '@/features/checkout/payjp/openPayment'
import { isApiErrorCode } from '@/lib/api'
import { authStore } from '@/lib/authStore'
import { cartStore } from '@/lib/cartStore'
import type { CheckoutRequest, CheckoutResponse } from '@/types/checkout'

/** What the checkout page lends a submission: the calls, the router and its own state. */
export type SubmissionDeps = {
    submit: (request: CheckoutRequest, idempotencyKey: string) => Promise<CheckoutResponse>
    cartQuantity: () => Promise<number>
    navigate: (to: string, options?: { replace?: boolean }) => void
    showError: (key: string) => void
    showPendingConfirmation: (pending: boolean) => void
    payjp: boolean
}

/**
 * Sends a checkout and acts on its answer, success or failure, only for the member
 * and sign-in that sent it (#192). The answer can arrive after a sign-out and another
 * member's sign-in; it then changes nothing: no client secret or open order is kept,
 * no checkout key is cleared (the key belongs to the tab, so it is the next member's
 * by then), the cart badge stays, and the page does not move.
 */
export async function submitCheckout(
    request: CheckoutRequest,
    idempotencyKey: string,
    deps: SubmissionDeps,
): Promise<void> {
    const session = authStore.session()
    if (!session) return
    let result: CheckoutResponse
    try {
        result = await deps.submit(request, idempotencyKey)
    } catch (cause) {
        if (authStore.isCurrent(session)) showFailure(cause, session.userId, deps)
        return
    }
    if (!authStore.isCurrent(session)) return

    if (result.outcome === 'AWAITING_PAYMENT' || (deps.payjp && result.outcome !== 'PAID')) {
        // PAY.JP: the order is reserved and paid in the browser, on the next
        // page. The key is kept until the server settles the payment, and the
        // client secret only passes through memory.
        const orderId = result.order.id
        if (result.payment) handOffClientSecret(orderId, session.userId, result.payment.clientSecret)
        rememberOpenPayment(orderId, session.userId)
        deps.navigate(`/checkout/payment/${orderId}`)
        return
    }
    if (result.outcome === 'PENDING_CONFIRMATION') {
        // Not a success. The order is reserved, the charge is unresolved, and
        // the key is kept so a re-check continues the same attempt.
        deps.showPendingConfirmation(true)
        return
    }
    clearIdempotencyKey()
    // The badge is refreshed from the server rather than forced to zero:
    // cleanup only removes the reserved lines, so anything added during the
    // payment is still in the cart and must stay visible.
    let remaining: number | null = null
    try {
        remaining = await deps.cartQuantity()
    } catch {
        // The order is paid; a stale badge must not block the confirmation.
    }
    if (!authStore.isCurrent(session)) return
    if (remaining !== null) cartStore.setTotalQuantity(remaining)
    deps.navigate(`/orders/${result.order.id}`, { replace: true })
}

function showFailure(cause: unknown, userId: number, deps: SubmissionDeps) {
    // Declined and failed are terminal: the next attempt is a new payment and
    // must not reuse this key.
    if (isApiErrorCode(cause, 'PAYMENT_DECLINED')) {
        clearIdempotencyKey()
        deps.showPendingConfirmation(false)
        deps.showError('store.checkout.declined')
    } else if (isApiErrorCode(cause, 'PAYMENT_FAILED')) {
        clearIdempotencyKey()
        deps.showPendingConfirmation(false)
        deps.showError('store.checkout.failed')
    } else if (isApiErrorCode(cause, 'PAYMENT_IDEMPOTENCY_CONFLICT')) {
        // The key was reused for a different purchase. Minting a new one here
        // would hide that from the customer, so the change is surfaced instead.
        deps.showError('store.checkout.idempotencyConflict')
    } else if (isApiErrorCode(cause, 'PRODUCT_NOT_AVAILABLE')) {
        deps.showError('store.errors.api.productNotAvailable')
    } else if (isApiErrorCode(cause, 'INSUFFICIENT_STOCK')) {
        deps.showError('store.stock.insufficient')
    } else if (isApiErrorCode(cause, 'CART_UNAVAILABLE')) {
        // The cart is read before anything is reserved, so the key stays too.
        deps.showError('store.errors.api.cartUnavailable')
    } else if (isApiErrorCode(cause, 'NEW_PAYMENTS_SUSPENDED')) {
        // Nothing was reserved. The key stays: a later retry of this purchase
        // is the same checkout.
        deps.showError('store.checkout.paymentsSuspended')
    } else if (isApiErrorCode(cause, 'PAYMENT_ATTEMPT_IN_PROGRESS')) {
        // Another payment of this customer is still open: it is continued,
        // not replaced. Without a record of it here, the orders list has it.
        const open = deps.payjp ? openPaymentOrderId(userId) : null
        if (open) {
            deps.navigate(`/checkout/payment/${open}`)
        } else {
            deps.showError('store.checkout.attemptInProgress')
        }
    } else {
        // Network failures and unknown errors leave the key in place: the
        // charge may have reached the server, so a retry must be the same
        // attempt rather than a second payment.
        deps.showError('store.checkout.submitFailed')
    }
}
