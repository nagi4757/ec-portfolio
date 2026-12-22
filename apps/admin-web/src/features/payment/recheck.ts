import { ApiError } from '@/lib/api'
import type { Order } from '@/types/order'
import type { PaymentCheckResponse } from './api'

/**
 * What a payment check showed, for the order page:
 * - paid / failed: the provider settled it, and the server recorded it;
 * - open: still awaiting payment or unconfirmed; nothing changed;
 * - closed: an operator's close ended it; the order is cancelled and its stock returned;
 * - notFound: the order has no payment the server can look up (or PAY.JP is off);
 * - limited: the per-order limit; try again later;
 * - error: the answer was lost; the payment is as it was.
 */
export type PaymentCheck =
    | { kind: 'paid'; order: Order }
    | { kind: 'open'; order: Order }
    | { kind: 'closed'; order: Order }
    | { kind: 'failed' }
    | { kind: 'notFound' }
    | { kind: 'limited' }
    | { kind: 'error' }

export function checkOfResponse(response: PaymentCheckResponse): PaymentCheck {
    switch (response.outcome) {
        case 'PAID':
            return { kind: 'paid', order: response.order }
        case 'AWAITING_PAYMENT':
        case 'PENDING_CONFIRMATION':
            return { kind: 'open', order: response.order }
        default:
            // CANCELLED is not an answer to a check; anything unexpected says nothing.
            return { kind: 'error' }
    }
}

/** The answer to an operator's close: the same, and CANCELLED is now an answer. */
export function closeOfResponse(response: PaymentCheckResponse): PaymentCheck {
    return response.outcome === 'CANCELLED' ? { kind: 'closed', order: response.order } : checkOfResponse(response)
}

export function checkOfError(error: unknown): PaymentCheck {
    if (error instanceof ApiError) {
        if (error.code === 'PAYMENT_FAILED') return { kind: 'failed' }
        if (error.status === 404) return { kind: 'notFound' }
        if (error.status === 429) return { kind: 'limited' }
    }
    return { kind: 'error' }
}

export const PAYMENT_CHECK_MESSAGE_KEY: Record<PaymentCheck['kind'], string> = {
    paid: 'admin.order.paymentCheck.paid',
    open: 'admin.order.paymentCheck.open',
    closed: 'admin.order.paymentCheck.closed',
    failed: 'admin.order.paymentCheck.failed',
    notFound: 'admin.order.paymentCheck.notFound',
    limited: 'admin.order.paymentCheck.limited',
    error: 'admin.order.paymentCheck.error',
}
