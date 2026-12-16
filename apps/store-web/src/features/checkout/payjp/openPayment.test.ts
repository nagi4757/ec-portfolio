import { describe, expect, it } from 'vitest'
import type { AttemptStorage } from '@/features/checkout/idempotency'
import {
    forgetClientSecret,
    forgetOpenPayment,
    handOffClientSecret,
    handedOffClientSecret,
    openPaymentOrderId,
    rememberOpenPayment,
} from '@/features/checkout/payjp/openPayment'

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
    it('is stored as the order id only, and forgotten once settled', () => {
        const storage = memoryStorage()
        rememberOpenPayment(42, storage)

        expect(openPaymentOrderId(storage)).toBe(42)
        expect(storage.dump()).toBe(JSON.stringify([['checkout.payjp.openOrder.v1', '42']]))

        forgetOpenPayment(storage)
        expect(openPaymentOrderId(storage)).toBeNull()
    })

    it('discards anything that is not an order id', () => {
        const storage = memoryStorage()
        storage.setItem('checkout.payjp.openOrder.v1', 'pfw_x')

        expect(openPaymentOrderId(storage)).toBeNull()
        expect(storage.getItem('checkout.payjp.openOrder.v1')).toBeNull()
    })
})

describe('the client secret handed to the payment page', () => {
    it('stays in memory for its own order only, and is never written to storage', () => {
        const storage = memoryStorage()
        rememberOpenPayment(42, storage)
        handOffClientSecret(42, 'pfw_1_secret_unit')

        expect(handedOffClientSecret(7)).toBeNull()
        expect(handedOffClientSecret(42)).toBe('pfw_1_secret_unit')
        expect(storage.dump()).not.toContain('secret')

        handOffClientSecret(43, 'pfw_2_secret_unit')
        expect(handedOffClientSecret(42)).toBeNull()
        forgetClientSecret(43)
        expect(handedOffClientSecret(43)).toBeNull()
    })
})
