import { describe, expect, it } from 'vitest'
import type { AttemptStorage } from '@/features/checkout/idempotency'
import {
    forgetCheckoutState,
    forgetClientSecret,
    forgetOpenPayment,
    handOffClientSecret,
    handedOffClientSecret,
    openPaymentOrderId,
    rememberOpenPayment,
} from '@/features/checkout/payjp/openPayment'

const OPEN_ORDER = 'checkout.payjp.openOrder.v1'
const CHECKOUT_KEY = 'checkout.idempotency.v1'
const ALICE = 7
const BOB = 8

function memoryStorage(): AttemptStorage & { dump(): string } {
    const values = new Map<string, string>()
    return {
        getItem: (key) => values.get(key) ?? null,
        setItem: (key, value) => void values.set(key, value),
        removeItem: (key) => void values.delete(key),
        dump: () => JSON.stringify([...values]),
    }
}

describe('the open PAY.JP payment of this tab', () => {
    it('is stored as its owner and order id only, and forgotten once settled', () => {
        const storage = memoryStorage()
        rememberOpenPayment(42, ALICE, storage)

        expect(openPaymentOrderId(ALICE, storage)).toBe(42)
        expect(storage.dump()).toBe(JSON.stringify([[OPEN_ORDER, '7:42']]))

        forgetOpenPayment(storage)
        expect(openPaymentOrderId(ALICE, storage)).toBeNull()
    })

    it('is not recorded without a signed-in customer', () => {
        const storage = memoryStorage()
        rememberOpenPayment(42, null, storage)

        expect(storage.dump()).toBe('[]')
    })

    it('waits for its owner while nobody is signed in', () => {
        const storage = memoryStorage()
        rememberOpenPayment(42, ALICE, storage)

        expect(openPaymentOrderId(null, storage)).toBeNull()
        expect(openPaymentOrderId(ALICE, storage)).toBe(42)
    })

    it('is never offered to another customer, and takes the checkout key with it', () => {
        const storage = memoryStorage()
        rememberOpenPayment(42, ALICE, storage)
        storage.setItem(CHECKOUT_KEY, '{"key":"k-alice","intent":"x"}')

        expect(openPaymentOrderId(BOB, storage)).toBeNull()
        expect(storage.dump()).toBe('[]')
        expect(openPaymentOrderId(ALICE, storage)).toBeNull()
    })

    it('discards a record written before owners were recorded, and anything unreadable', () => {
        for (const raw of ['42', 'pfw_x', '7:', ':42', '7:0', '7:42:1']) {
            const storage = memoryStorage()
            storage.setItem(OPEN_ORDER, raw)

            expect(openPaymentOrderId(ALICE, storage), raw).toBeNull()
            expect(storage.getItem(OPEN_ORDER), raw).toBeNull()
        }
    })
})

describe('the client secret handed to the payment page', () => {
    it('stays in memory for its own order and owner only, and is never written to storage', () => {
        const storage = memoryStorage()
        rememberOpenPayment(42, ALICE, storage)
        handOffClientSecret(42, ALICE, 'pfw_1_secret_unit')

        expect(handedOffClientSecret(7, ALICE)).toBeNull()
        expect(handedOffClientSecret(42, BOB)).toBeNull()
        expect(handedOffClientSecret(42, null)).toBeNull()
        expect(handedOffClientSecret(42, ALICE)).toBe('pfw_1_secret_unit')
        expect(storage.dump()).not.toContain('secret')

        handOffClientSecret(43, ALICE, 'pfw_2_secret_unit')
        expect(handedOffClientSecret(42, ALICE)).toBeNull()
        forgetClientSecret(43)
        expect(handedOffClientSecret(43, ALICE)).toBeNull()
    })

    it('is not kept for nobody', () => {
        handOffClientSecret(42, null, 'pfw_1_secret_unit')

        expect(handedOffClientSecret(42, ALICE)).toBeNull()
    })
})

describe('a tab that changes hands (#192)', () => {
    function aliceStartsPaying(storage: AttemptStorage): void {
        storage.setItem(CHECKOUT_KEY, '{"key":"k-alice","intent":"x"}')
        handOffClientSecret(42, ALICE, 'pfw_1_secret_unit')
        rememberOpenPayment(42, ALICE, storage)
    }

    it('signing out forgets the secret, the open order and the checkout key', () => {
        const storage = memoryStorage()
        aliceStartsPaying(storage)

        forgetCheckoutState(storage)

        expect(storage.dump()).toBe('[]')
        expect(handedOffClientSecret(42, ALICE)).toBeNull()
        expect(openPaymentOrderId(BOB, storage)).toBeNull()
    })

    it('without a sign-out (an expired session), the next customer still gets none of it', () => {
        const storage = memoryStorage()
        aliceStartsPaying(storage)

        expect(handedOffClientSecret(42, BOB)).toBeNull()
        expect(openPaymentOrderId(BOB, storage)).toBeNull()
        expect(storage.dump()).toBe('[]')
        // Finding Alice's record also dropped her secret from memory.
        expect(handedOffClientSecret(42, ALICE)).toBeNull()
    })

    it('the same customer signing in again continues the open payment', () => {
        const storage = memoryStorage()
        aliceStartsPaying(storage)

        expect(openPaymentOrderId(ALICE, storage)).toBe(42)
        expect(handedOffClientSecret(42, ALICE)).toBe('pfw_1_secret_unit')
    })
})
