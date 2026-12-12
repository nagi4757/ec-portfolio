import { loadPayments } from '@payjp/payments-js'
import type { PayjpPayments } from '@payjp/payments-js'

let loading: Promise<PayjpPayments> | null = null

/**
 * Loads PAY.JP's payments.js once per page. The official loader adds a script tag on
 * every call, so the promise is shared; a failed load may be tried again.
 *
 * Card details are entered only in the widgets payments.js renders, inside PAY.JP's
 * own frames: they never pass through this application's code or its API.
 */
export function payjpPayments(publicKey: string): Promise<PayjpPayments> {
    if (!loading) {
        loading = loadPayments(publicKey).catch((cause: unknown) => {
            loading = null
            throw cause
        })
    }
    return loading
}
