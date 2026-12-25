import { readFileSync } from 'node:fs'
import { join } from 'node:path'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { ReceiptAPI } from '@/features/receipt/api'
import { receiptFeedbackOf } from '@/features/receipt/feedback'
import { storeJa } from '@/i18n/locales/ja'
import { storeKo } from '@/i18n/locales/ko'
import { ApiError } from '@/lib/api'

const source = (path: string) => readFileSync(join(process.cwd(), 'src', path), 'utf8')

afterEach(() => vi.unstubAllGlobals())

describe('receipt', () => {
    it('asks for the receipt of one order in the given language', async () => {
        const calls: { url: string; init: RequestInit }[] = []
        vi.stubGlobal('localStorage', { getItem: () => null })
        vi.stubGlobal('fetch', async (url: string, init: RequestInit) => {
            calls.push({ url, init })
            return new Response(JSON.stringify({ url: 'https://storage.test/x', expiresAt: '2026-12-24T01:05:00Z' }), {
                status: 200,
                headers: { 'Content-Type': 'application/json' },
            })
        })

        const link = await ReceiptAPI.issue(42, 'ko')

        expect(link.url).toBe('https://storage.test/x')
        expect(calls).toHaveLength(1)
        expect(calls[0].url).toMatch(/\/api\/user\/orders\/42\/receipt$/)
        expect(calls[0].init.method).toBe('POST')
        expect(JSON.parse(String(calls[0].init.body))).toEqual({ language: 'ko' })
    })

    it('tells a member to retry only when a retry can help', () => {
        const error = (status: number, code: string) => new ApiError(status, code, 'x')

        expect(receiptFeedbackOf(error(409, 'RECEIPT_NOT_AVAILABLE'))).toBe('notAvailable')
        expect(receiptFeedbackOf(error(503, 'RECEIPT_TEMPORARILY_UNAVAILABLE'))).toBe('temporarilyUnavailable')
        expect(receiptFeedbackOf(error(404, 'ORDER_NOT_FOUND'))).toBe('failed')
        expect(receiptFeedbackOf(new TypeError('Failed to fetch'))).toBe('failed')
    })

    it.each([['ja', storeJa], ['ko', storeKo]] as const)('has every text in %s', (_, bundle) => {
        const texts = bundle.store.order.receipt

        for (const key of ['download', 'issuing', 'demoNotice', 'notAvailable', 'temporarilyUnavailable', 'failed'] as const) {
            expect(texts[key].trim()).not.toBe('')
        }
    })

    it('shows the button only when the server offers a receipt, and never keeps the link', () => {
        expect(source('features/orders/pages/OrderDetailPage.tsx')).toContain('{order.receiptAvailable && <ReceiptButton')
        for (const file of ['features/receipt/ReceiptButton.tsx', 'features/receipt/api.ts']) {
            expect(source(file)).not.toMatch(/localStorage|sessionStorage|console\./)
        }
    })
})
