import type { PayjpPaymentsError } from '@payjp/payments-js'
import { ApiError } from '@/lib/api'
import type { CheckoutResponse } from '@/types/checkout'

/**
 * What the payment page shows, decided only from the server's answers (ADR-004):
 * nothing the browser or payments.js reports settles a payment.
 *
 * - pay:        the flow can be paid and its client secret is in memory
 * - awaiting:   the flow can be paid, but this answer carried no secret
 *               (requires_payment_method after a decline or 3-D Secure failure is here)
 * - processing: the outcome is not known yet; never shown as a failure
 * - paid / failed / cancelled: settled by the server
 * - notFound:   not this customer's PAY.JP order
 * - unknown:    the answer was lost or unexpected; it says nothing about the payment
 */
export type PaymentView =
    | { kind: 'pay'; clientSecret: string }
    | { kind: 'awaiting' }
    | { kind: 'processing' }
    | { kind: 'paid' }
    | { kind: 'failed' }
    | { kind: 'cancelled' }
    | { kind: 'notFound' }
    | { kind: 'unknown' }

export function viewOf(response: CheckoutResponse): PaymentView {
    switch (response.outcome) {
        case 'PAID':
            return { kind: 'paid' }
        case 'CANCELLED':
            return { kind: 'cancelled' }
        case 'AWAITING_PAYMENT':
            return response.payment
                ? { kind: 'pay', clientSecret: response.payment.clientSecret }
                : { kind: 'awaiting' }
        case 'PENDING_CONFIRMATION':
            return { kind: 'processing' }
        default:
            return { kind: 'unknown' }
    }
}

export function viewOfError(error: unknown): PaymentView {
    if (error instanceof ApiError) {
        // The server settled the order as not paid: the flow was cancelled.
        if (error.code === 'PAYMENT_FAILED') return { kind: 'failed' }
        if (error.code === 'ORDER_NOT_FOUND') return { kind: 'notFound' }
    }
    // A network failure or any other error leaves the payment as it was.
    return { kind: 'unknown' }
}

/** The answer of one server call, as a view; errors included. */
export async function viewFrom(call: () => Promise<CheckoutResponse>): Promise<PaymentView> {
    try {
        return viewOf(await call())
    } catch (error) {
        return viewOfError(error)
    }
}

export function isSettled(view: PaymentView): boolean {
    return view.kind === 'paid' || view.kind === 'failed' || view.kind === 'cancelled'
}

/**
 * What to do when confirmPayment returns instead of leaving the page.
 *
 * - retryCard:   the card was refused; the same flow takes another card
 * - fixForm:     payments.js shows the input errors itself
 * - checkStatus: anything else, including types added later; the server decides
 */
export type ConfirmFollowUp = 'retryCard' | 'fixForm' | 'checkStatus'

export function followUpOf(error: Pick<PayjpPaymentsError, 'type'> | undefined): ConfirmFollowUp {
    switch (error?.type) {
        case 'payment_error':
            return 'retryCard'
        case 'validation_error':
            return 'fixForm'
        default:
            return 'checkStatus'
    }
}

/** A bounded number of status checks, a fixed interval apart; then the customer asks. */
export const STATUS_CHECKS = { attempts: 5, intervalMs: 2000 } as const

export type PollOptions = {
    attempts: number
    intervalMs: number
    sleep?: (ms: number) => Promise<void>
    /** Asked before every check; false stops the checks and the last answer is returned. */
    proceed?: () => boolean
}

/**
 * Checks again while the payment is processing, at most `attempts` times in all. It
 * stops at the first other answer, or before a check that `proceed` refuses, and never
 * runs on by itself past the limit: the page then offers an explicit re-check.
 */
export async function pollWhileProcessing(check: () => Promise<PaymentView>, options: PollOptions): Promise<PaymentView> {
    const sleep = options.sleep ?? ((ms: number) => new Promise<void>((resolve) => setTimeout(resolve, ms)))
    const proceed = options.proceed ?? (() => true)
    if (!proceed()) return { kind: 'processing' }
    let view = await check()
    for (let attempt = 1; attempt < options.attempts && view.kind === 'processing'; attempt += 1) {
        await sleep(options.intervalMs)
        if (!proceed()) break
        view = await check()
    }
    return view
}

/** Where PAY.JP sends the browser back to; it carries only the order id. */
export function returnUrl(origin: string, orderId: number): string {
    return `${origin}/checkout/payment/${orderId}/return`
}

/** The payment page of an order: the path only, never a query. */
export function paymentPath(orderId: number, returned: boolean): string {
    return returned ? `/checkout/payment/${orderId}/return` : `/checkout/payment/${orderId}`
}

/**
 * Where a signed-out customer signs in to come back to the same payment (#169).
 * Cognito keeps its tokens in memory only, so the full-page return from 3-D Secure
 * arrives signed out. returnTo carries the order id the caller checked and nothing
 * else: never the PAY.JP query, a client secret or another site. After the sign-in
 * the page asks the server again (status on the return, resume otherwise); it never
 * starts a new checkout.
 */
export function signInPath(orderId: number, returned: boolean): string {
    return `/login?returnTo=${encodeURIComponent(paymentPath(orderId, returned))}`
}

/** payments.js speaks Japanese and English. */
export function widgetLocale(language: string): 'ja' | 'en' {
    return language.startsWith('ja') ? 'ja' : 'en'
}
