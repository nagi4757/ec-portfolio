import { api } from '@/lib/api'
import type { Order } from '@/types/order'

/** The outcomes a payment check returns in a body. A failed payment is a 402 instead. */
export type PaymentCheckOutcome = 'PAID' | 'CANCELLED' | 'AWAITING_PAYMENT' | 'PENDING_CONFIRMATION'

export type PaymentCheckResponse = {
    outcome: PaymentCheckOutcome
    order: Order
}

export const PaymentAdminApi = {
    /**
     * Asks the server to look the order's PAY.JP payment up now and record what the
     * provider says (ADR-004 B5). It decides nothing itself: no outcome is chosen by
     * the operator, and nothing is created or cancelled. No body and no key.
     */
    reconcile: (orderId: number) =>
        api.post<PaymentCheckResponse>(`/api/admin/orders/${orderId}/payment/reconcile`, undefined),
    /**
     * Closes a PAY.JP payment the customer left open, or one never sent, so that a
     * drain can finish (ADR-004 B1, #193). The server cancels the flow at PAY.JP and
     * records what the flow then says: a payment that completed first stays paid. The
     * operator chooses no outcome. No body and no key.
     */
    close: (orderId: number) =>
        api.post<PaymentCheckResponse>(`/api/admin/orders/${orderId}/payment/cancel`, undefined),
}
