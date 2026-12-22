import { clearIdempotencyKey, type AttemptStorage } from '@/features/checkout/idempotency'

/**
 * Which PAY.JP order this tab is paying, so a reload or a later visit to the checkout
 * continues it instead of starting a second payment. Only the order id and the id of
 * the customer who opened it are stored: never the client secret, the card, or the
 * address. A tab can change hands (a sign-out, an expired session, another sign-in),
 * so every read names the customer signed in now and another customer's record is
 * never offered: the server refuses their order anyway, but this tab must not show
 * it either.
 */

const STORAGE_KEY = 'checkout.payjp.openOrder.v1'
const RECORD = /^(\d+):(\d+)$/

/** The signed-in customer's id, or null when nobody is signed in. */
export type PaymentOwner = number | null

function defaultStorage(): AttemptStorage | null {
    try {
        return globalThis.sessionStorage ?? null
    } catch {
        return null
    }
}

function isId(value: number): boolean {
    return Number.isSafeInteger(value) && value > 0
}

export function rememberOpenPayment(
    orderId: number,
    owner: PaymentOwner,
    storage: AttemptStorage | null = defaultStorage(),
): void {
    if (owner === null || !isId(owner) || !isId(orderId)) return
    storage?.setItem(STORAGE_KEY, `${owner}:${orderId}`)
}

export function openPaymentOrderId(
    owner: PaymentOwner,
    storage: AttemptStorage | null = defaultStorage(),
): number | null {
    const raw = storage?.getItem(STORAGE_KEY)
    if (!raw || owner === null) return null
    const match = RECORD.exec(raw)
    if (match && Number(match[1]) === owner && isId(Number(match[2]))) return Number(match[2])
    // Unreadable, written before owners were recorded, or another customer's: what
    // that checkout left in this tab goes with it.
    forgetCheckoutState(storage)
    return null
}

/** Called once the payment is paid, failed or cancelled. */
export function forgetOpenPayment(storage: AttemptStorage | null = defaultStorage()): void {
    storage?.removeItem(STORAGE_KEY)
}

// The checkout answer carries the client secret; the payment page reads it from here,
// in memory, so the first visit needs no second call. It is read, not taken, because
// React may run the page's effects twice; it goes once the order is settled, another
// order is handed over or the customer signs out, and only its owner can read it. A
// reload finds nothing and asks the server again.
const handedOff = new Map<number, { owner: number; clientSecret: string }>()

export function handOffClientSecret(orderId: number, owner: PaymentOwner, clientSecret: string): void {
    handedOff.clear()
    if (owner !== null) handedOff.set(orderId, { owner, clientSecret })
}

export function handedOffClientSecret(orderId: number, owner: PaymentOwner): string | null {
    const entry = handedOff.get(orderId)
    return entry && owner !== null && entry.owner === owner ? entry.clientSecret : null
}

export function forgetClientSecret(orderId: number): void {
    handedOff.delete(orderId)
}

/**
 * Everything a checkout left in this tab: the client secret in memory, the open
 * order and the checkout key. Called on sign-out, before the next customer can use
 * the tab, and when a read finds another customer's record.
 */
export function forgetCheckoutState(storage: AttemptStorage | null = defaultStorage()): void {
    handedOff.clear()
    forgetOpenPayment(storage)
    clearIdempotencyKey(storage)
}
