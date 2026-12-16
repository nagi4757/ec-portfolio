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
}
