import type { PayjpPaymentsError } from '@payjp/payments-js'
import { clearIdempotencyKey } from '@/features/checkout/idempotency'
import {
    STATUS_CHECKS,
    followUpOf,
    isSettled,
    pollWhileProcessing,
    type PaymentView,
    type PollOptions,
} from '@/features/checkout/payjp/flow'
import {
    forgetClientSecret,
    forgetOpenPayment,
    openPaymentOrderId,
    rememberOpenPayment,
} from '@/features/checkout/payjp/openPayment'
import { authStore, type AuthSession } from '@/lib/authStore'
import { cartStore } from '@/lib/cartStore'

/**
 * Records what the server said about the payment of `orderId`, for the session that
 * asked (#192). Returns false, with nothing recorded, when that session is no longer
 * the current one: an answer that arrives after a sign-out and another sign-in must
 * not keep the order as the next member's open payment, nor clear their checkout key.
 */
export function recordPaymentView(orderId: number, next: PaymentView, session: AuthSession | null): session is AuthSession {
    if (!authStore.isCurrent(session)) return false
    const recorded = openPaymentOrderId(session.userId)
    if (isSettled(next) || next.kind === 'notFound') {
        forgetClientSecret(orderId)
        // Only the payment this tab's checkout opened releases its key: the next
        // checkout is then a new purchase. Any other order leaves the tab as it is.
        if (recorded === orderId) {
            forgetOpenPayment()
            if (isSettled(next)) clearIdempotencyKey()
        }
    } else if (next.kind !== 'unknown' && recorded === null) {
        // The server knows this payment as open: no new checkout until it ends.
        rememberOpenPayment(orderId, session.userId)
    }
    return true
}

/**
 * After a paid answer: the cart badge from the server, then the order page. A session
 * that ended meanwhile gets neither.
 */
export async function finishPaid(
    orderId: number,
    session: AuthSession,
    deps: { cartQuantity: () => Promise<number>; navigate: (to: string, options?: { replace?: boolean }) => void },
): Promise<void> {
    let remaining: number | null = null
    try {
        remaining = await deps.cartQuantity()
    } catch {
        // The order is paid; a stale badge must not block the confirmation.
    }
    if (!authStore.isCurrent(session)) return
    if (remaining !== null) cartStore.setTotalQuantity(remaining)
    deps.navigate(`/orders/${orderId}`, { replace: true })
}

/**
 * The status checks while the payment is processing, for the session that asked: a
 * sign-out, another sign-in or the page going away stops them before the next request.
 */
export function checkWhileProcessing(
    check: () => Promise<PaymentView>,
    session: AuthSession | null,
    active: () => boolean,
    options: PollOptions = STATUS_CHECKS,
): Promise<PaymentView> {
    return pollWhileProcessing(check, { ...options, proceed: () => active() && authStore.isCurrent(session) })
}

export type ConfirmDeps = {
    /** The widget's confirm; on success the browser leaves for 3-D Secure or the return page. */
    confirm: () => Promise<{ error?: Pick<PayjpPaymentsError, 'type'> } | undefined>
    checkStatus: () => Promise<PaymentView>
    show: (view: PaymentView, session: AuthSession | null) => void
    notice: (key: string) => void
}

/**
 * Pays with the widget, then asks the server unless the answer is the card's: a confirm
 * that failed in transit may still have reached PAY.JP. A session that has ended before
 * the click confirms nothing; whatever returns after the session that paid has ended (a
 * sign-out or another sign-in) shows nothing and asks the server nothing.
 */
export async function confirmAndCheck(session: AuthSession | null, deps: ConfirmDeps): Promise<void> {
    // A widget opened for a session that has ended pays nothing for the next one.
    if (!authStore.isCurrent(session)) return
    try {
        const result = await deps.confirm()
        if (!authStore.isCurrent(session)) return
        const followUp = followUpOf(result?.error)
        if (followUp === 'retryCard') {
            deps.notice('store.payjp.cardDeclined')
            return
        }
        if (followUp === 'fixForm') return
    } catch {
        // A confirm that failed in transit may still have reached PAY.JP.
    }
    if (!authStore.isCurrent(session)) return
    deps.show(await deps.checkStatus(), session)
}

/**
 * The first look of the payment page or a click on it, for the session the payment is
 * opened for (#192): while it is still the current one, `act` runs for it. After a
 * sign-out or another sign-in, in this tab or another, nothing is sent, not even for the
 * member signed in now. The page is told to end then, and also when that happens while
 * `act` waits: its answer is dropped, and nothing else would tell the customer why.
 */
export async function actFor(
    opened: AuthSession | null,
    act: (session: AuthSession) => Promise<void>,
    ended: () => void,
): Promise<void> {
    if (!authStore.isCurrent(opened)) {
        ended()
        return
    }
    await act(opened)
    if (!authStore.isCurrent(opened)) ended()
}
