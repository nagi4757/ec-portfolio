import type { Order, ShippingAddress } from '@/types/order'

/**
 * Demo payment methods.
 *
 * These are the exact identifiers the backend MockPaymentGateway recognises. Any
 * other value is treated as a failure by the gateway, so they are pinned here rather
 * than typed by hand at each call site.
 *
 * There is no real card entry because there is no real provider yet: collecting card
 * details would mean handling data we have no way to protect.
 */
export const DEMO_PAYMENT_METHODS = [
    'mock:success',
    'mock:declined',
    'mock:failed',
    'mock:timeout',
] as const

export type DemoPaymentMethodId = (typeof DEMO_PAYMENT_METHODS)[number]

export const DEMO_PAYMENT_METHOD_TRANSLATION_KEY: Record<DemoPaymentMethodId, string> = {
    'mock:success': 'store.checkout.demoPayment.success',
    'mock:declined': 'store.checkout.demoPayment.declined',
    'mock:failed': 'store.checkout.demoPayment.failed',
    'mock:timeout': 'store.checkout.demoPayment.timeout',
}

/**
 * The checkout request. There is deliberately no amount: the total is computed by
 * the server from the cart and the product snapshot, so the browser cannot decide
 * what it pays.
 */
export type CheckoutRequest = {
    shippingAddress: ShippingAddress
    paymentMethodId: string
}

/**
 * The method sent when the customer pays with PAY.JP in the browser. The server does
 * not charge it: it reserves the order and returns a payment flow to pay.
 */
export const PAYJP_PAYMENT_METHOD_ID = 'payjp'

/**
 * AWAITING_PAYMENT and CANCELLED come only from the PAY.JP checkout: the order is
 * reserved and paid in the browser, or the customer abandoned it.
 */
export type CheckoutOutcome = 'PAID' | 'PENDING_CONFIRMATION' | 'AWAITING_PAYMENT' | 'CANCELLED'

/**
 * What the browser needs to pay a PAY.JP payment flow. The client secret is kept in
 * memory only: never stored, logged, or put in a URL.
 */
export type CheckoutPayment = {
    provider: 'payjp'
    paymentFlowId: string
    clientSecret: string
}

export type CheckoutResponse = {
    outcome: CheckoutOutcome
    order: Order
    /** Present only when the order is paid in the browser and this call may hand it out. */
    payment?: CheckoutPayment
}
