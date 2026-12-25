import { useEffect, useRef, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { DEFAULT_LOCALE, isSupportedLocale } from '@ec/i18n'
import { ReceiptAPI } from '@/features/receipt/api'
import { receiptFeedbackOf, type ReceiptFeedback } from '@/features/receipt/feedback'

/** Downloads the order's receipt in the language of the page. Shown only when the server offers one. */
export function ReceiptButton({ orderId }: { orderId: number }) {
    const { t, i18n } = useTranslation()
    const [issuing, setIssuing] = useState(false)
    const [feedback, setFeedback] = useState<ReceiptFeedback | null>(null)
    // A link that arrives after the page was left, also by signing out, is not opened.
    const shown = useRef(false)
    useEffect(() => {
        shown.current = true
        return () => {
            shown.current = false
        }
    }, [])

    async function download() {
        const language = isSupportedLocale(i18n.resolvedLanguage) ? i18n.resolvedLanguage : DEFAULT_LOCALE
        setIssuing(true)
        setFeedback(null)
        try {
            const link = await ReceiptAPI.issue(orderId, language)
            // An attachment: the browser saves it and stays on this page.
            if (shown.current) window.location.assign(link.url)
        } catch (cause) {
            setFeedback(receiptFeedbackOf(cause))
        } finally {
            setIssuing(false)
        }
    }

    return (
        <div style={{ marginTop: 20, textAlign: 'right' }}>
            <button
                type="button"
                disabled={issuing}
                onClick={download}
                style={{
                    border: '1px solid #2b6cb0',
                    borderRadius: 6,
                    padding: '9px 16px',
                    background: '#fff',
                    color: '#2b6cb0',
                    cursor: issuing ? 'not-allowed' : 'pointer',
                    fontWeight: 600,
                }}
            >
                {t(issuing ? 'store.order.receipt.issuing' : 'store.order.receipt.download')}
            </button>
            <div style={{ marginTop: 6, color: '#666', fontSize: 12 }}>{t('store.order.receipt.demoNotice')}</div>
            {feedback && (
                <div role="alert" style={{ marginTop: 8, color: '#c53030' }}>
                    {t(`store.order.receipt.${feedback}`)}
                </div>
            )}
        </div>
    )
}
