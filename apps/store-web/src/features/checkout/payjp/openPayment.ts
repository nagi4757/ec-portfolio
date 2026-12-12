import type { AttemptStorage } from '@/features/checkout/idempotency'

/**
 * Which PAY.JP order this tab is paying, so a reload or a later visit to the checkout
 * continues it instead of starting a second payment. Only the order id is stored:
 * never the client secret, the card, or the address.
 */

const STORAGE_KEY = 'checkout.payjp.openOrder.v1'

function defaultStorage(): AttemptStorage | null {
    try {
        return globalThis.sessionStorage ?? null
    } catch {
        return null
    }
}

export function rememberOpenPayment(orderId: number, storage: AttemptStorage | null = defaultStorage()): void {
    storage?.setItem(STORAGE_KEY, String(orderId))
}

export function openPaymentOrderId(storage: AttemptStorage | null = defaultStorage()): number | null {
    const raw = storage?.getItem(STORAGE_KEY)
    if (!raw) return null
    const orderId = Number(raw)
    if (Number.isSafeInteger(orderId) && orderId > 0) return orderId
    storage?.removeItem(STORAGE_KEY)
    return null
}

/** Called once the payment is paid, failed or cancelled. */
export function forgetOpenPayment(storage: AttemptStorage | null = defaultStorage()): void {
    storage?.removeItem(STORAGE_KEY)
}

// The checkout answer carries the client secret; the payment page reads it from here,
// in memory, so the first visit needs no second call. It is read, not taken, because
// React may run the page's effects twice; it goes once the order is settled or
// another order is handed over. A reload finds nothing and asks the server again.
const handedOff = new Map<number, string>()

export function handOffClientSecret(orderId: number, clientSecret: string): void {
    handedOff.clear()
    handedOff.set(orderId, clientSecret)
}

export function handedOffClientSecret(orderId: number): string | null {
    return handedOff.get(orderId) ?? null
}

export function forgetClientSecret(orderId: number): void {
    handedOff.delete(orderId)
}
