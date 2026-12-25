import { isApiErrorCode } from '@/lib/api'

/** The keys below `store.order.receipt` that explain why there is no receipt. */
export type ReceiptFeedback = 'notAvailable' | 'temporarilyUnavailable' | 'failed'

export function receiptFeedbackOf(cause: unknown): ReceiptFeedback {
    // The order changed after the page was opened, e.g. a refund began in another tab.
    if (isApiErrorCode(cause, 'RECEIPT_NOT_AVAILABLE')) return 'notAvailable'
    if (isApiErrorCode(cause, 'RECEIPT_TEMPORARILY_UNAVAILABLE')) return 'temporarilyUnavailable'
    return 'failed'
}
