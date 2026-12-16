import { beforeEach, describe, expect, it, vi } from 'vitest'

const loadPayments = vi.fn()
vi.mock('@payjp/payments-js', () => ({ loadPayments }))

describe('payments.js', () => {
    beforeEach(() => {
        vi.resetModules()
        loadPayments.mockReset()
    })

    it('is loaded once per page', async () => {
        loadPayments.mockResolvedValue({ widgets: vi.fn() })
        const { payjpPayments } = await import('@/features/checkout/payjp/payments')

        const first = await payjpPayments('pk_' + 'test_a')
        const second = await payjpPayments('pk_' + 'test_a')

        expect(first).toBe(second)
        expect(loadPayments).toHaveBeenCalledTimes(1)
    })

    it('may be loaded again after a failed load', async () => {
        loadPayments.mockRejectedValueOnce(new Error('Failed to load script')).mockResolvedValue({ widgets: vi.fn() })
        const { payjpPayments } = await import('@/features/checkout/payjp/payments')

        await expect(payjpPayments('pk_' + 'test_a')).rejects.toThrow('Failed to load script')
        await expect(payjpPayments('pk_' + 'test_a')).resolves.toBeDefined()
        expect(loadPayments).toHaveBeenCalledTimes(2)
    })
})
