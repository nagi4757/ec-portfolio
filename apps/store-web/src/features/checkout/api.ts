import { api } from '@/lib/api'
import type { CheckoutRequest, CheckoutResponse } from '@/types/checkout'

const BASE = '/api/user/checkout'

export const CheckoutAPI = {
    /**
     * Pays for the current cart and creates the order.
     *
     * The idempotency key is supplied by the caller rather than generated here: it
     * has to survive retries of the same attempt, which only the caller knows about.
     */
    submit: (request: CheckoutRequest, idempotencyKey: string) =>
        api.post<CheckoutResponse>(BASE, request, { 'Idempotency-Key': idempotencyKey }),

    /**
     * PAY.JP only. Hands the order's open payment out again, for a page that lost its
     * client secret: a reload, or the return from 3-D Secure.
     */
    resume: (orderId: number) =>
        api.post<CheckoutResponse>(`${BASE}/${orderId}/resume`, undefined),

    /** PAY.JP only. The server looks the payment up and settles the order; never returns a secret. */
    paymentStatus: (orderId: number) =>
        api.post<CheckoutResponse>(`${BASE}/${orderId}/payment-status`, undefined),

    /** PAY.JP only. Abandons the payment; the provider's final state decides the outcome. */
    cancel: (orderId: number) =>
        api.post<CheckoutResponse>(`${BASE}/${orderId}/cancel`, undefined),
}
