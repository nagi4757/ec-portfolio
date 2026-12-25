import { api } from '@/lib/api'
import type { SupportedLocale } from '@ec/i18n'

/** A link that downloads the PDF without a sign-in until it expires: use it at once, never store it. */
export type ReceiptLink = {
    url: string
    expiresAt: string
}

export const ReceiptAPI = {
    issue: (orderId: number, language: SupportedLocale) =>
        api.post<ReceiptLink>(`/api/user/orders/${orderId}/receipt`, { language }),
}
