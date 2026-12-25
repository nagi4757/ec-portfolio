import { useCallback, useEffect, useLayoutEffect, useMemo, useRef, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { Link, useNavigate, useParams } from 'react-router-dom'
import type { PayjpPaymentForm, PayjpWidgets } from '@payjp/payments-js'
import { CartAPI } from '@/features/cart/api'
import { CheckoutAPI } from '@/features/checkout/api'
import { payjpConfig } from '@/features/checkout/payjp/config'
import {
    isSettled,
    returnUrl,
    signInPath,
    viewFrom,
    widgetLocale,
} from '@/features/checkout/payjp/flow'
import type { PaymentView } from '@/features/checkout/payjp/flow'
import { handedOffClientSecret } from '@/features/checkout/payjp/openPayment'
import { actFor, checkWhileProcessing, confirmAndCheck, finishPaid, recordPaymentView } from '@/features/checkout/payjp/paymentAnswer'
import { payjpPayments } from '@/features/checkout/payjp/payments'
import { authStore, type AuthSession } from '@/lib/authStore'
import { cognitoSession } from '@/lib/cognitoAuth'
import { pageTitle, useTitle } from '@/lib/pageTitle'

const VIEW_MESSAGE_KEY: Record<Exclude<PaymentView['kind'], 'pay'>, string> = {
    awaiting: 'store.payjp.notCompleted',
    processing: 'store.payjp.processing',
    paid: 'store.payjp.paid',
    failed: 'store.payjp.failed',
    cancelled: 'store.payjp.cancelled',
    notFound: 'store.payjp.notFound',
    unknown: 'store.payjp.unknown',
}

/**
 * Pays a reserved order with PAY.JP (ADR-004), at `/checkout/payment/:orderId`, and
 * takes the browser back from PAY.JP at `/checkout/payment/:orderId/return`.
 *
 * The card is entered only in the PAY.JP widget. The client secret lives in memory
 * for as long as the page does; a reload or the return asks the server again. Only
 * the server's answers settle the payment: a confirm that returns, or a return from
 * 3-D Secure, is followed by a status check, never taken as the outcome.
 */
export default function PayjpPaymentPage({ returned = false }: { returned?: boolean }) {
    const { t, i18n } = useTranslation()
    useTitle(pageTitle(t('store.payjp.title')))
    const navigate = useNavigate()
    const params = useParams()
    const orderId = Number(params.orderId)
    const validOrder = Number.isSafeInteger(orderId) && orderId > 0
    const config = useMemo(() => payjpConfig(), [])

    const [view, setView] = useState<PaymentView | null>(null)
    const [noticeKey, setNoticeKey] = useState<string | null>(null)
    const [busy, setBusy] = useState(false)
    // The state above re-renders; this stops a second click within the same render.
    const busyRef = useRef(false)
    const widgetsRef = useRef<PayjpWidgets | null>(null)
    const formHostRef = useRef<HTMLDivElement | null>(null)
    // The session the payment on screen was opened for. Every click acts for it, never
    // for whoever is signed in at the click; once it has ended the page sends nothing
    // more, drops the widget and the payment, and says how to go on (#192).
    const openedSessionRef = useRef<AuthSession | null>(null)
    const [ended, setEnded] = useState(false)
    const end = useCallback(() => {
        setView(null)
        setEnded(true)
    }, [])

    // PAY.JP returns here with its own query. It is removed before anything else
    // runs, and this page sends no referrer while it is shown.
    useLayoutEffect(() => {
        if (!returned) return
        const meta = document.createElement('meta')
        meta.name = 'referrer'
        meta.content = 'no-referrer'
        document.head.appendChild(meta)
        if (window.location.search || window.location.hash) {
            window.history.replaceState(window.history.state, '', window.location.pathname)
        }
        return () => meta.remove()
    }, [returned])

    // Every answer is shown for the session that asked for it, which each call takes
    // before it starts: a late answer for an earlier sign-in changes nothing (#192).
    const show = useCallback((next: PaymentView, session: AuthSession | null) => {
        if (!recordPaymentView(orderId, next, session)) return
        openedSessionRef.current = session
        setView((current) =>
            // A status answer has no secret; keep the widget the customer is using.
            current?.kind === 'pay' && next.kind === 'awaiting' ? current : next)
        if (next.kind === 'paid') {
            void finishPaid(orderId, session, {
                cartQuantity: async () => (await CartAPI.get()).totalQuantity,
                navigate,
            })
        }
    }, [navigate, orderId])

    const checkStatus = useCallback(
        () => viewFrom(() => CheckoutAPI.paymentStatus(orderId)),
        [orderId],
    )

    // First look: the secret handed over by the checkout page, else the server.
    useEffect(() => {
        if (!config || !validOrder || !authStore.isLoggedIn()) return
        let active = true
        const session = authStore.session()
        const handedOver = returned ? null : handedOffClientSecret(orderId, session?.userId ?? null)
        void actFor(session, async () => {
            const first: PaymentView = handedOver
                ? { kind: 'pay', clientSecret: handedOver }
                : await viewFrom(() => (returned ? CheckoutAPI.paymentStatus(orderId) : CheckoutAPI.resume(orderId)))
            const view = first.kind === 'processing' ? await checkWhileProcessing(checkStatus, session, () => active) : first
            if (active) show(view, session)
        }, () => {
            if (active) end()
        })
        return () => {
            active = false
        }
    }, [config, validOrder, returned, orderId, checkStatus, show, end])

    // The PAY.JP widget, while the flow can be paid with the secret in memory.
    const clientSecret = view?.kind === 'pay' ? view.clientSecret : null
    useEffect(() => {
        if (!config || !clientSecret) return
        let active = true
        let form: PayjpPaymentForm | null = null
        payjpPayments(config.publicKey)
            .then((payments) => {
                const host = formHostRef.current
                if (!active || !host) return
                const widgets = payments.widgets({ clientSecret, locale: widgetLocale(i18n.language) })
                form = widgets.createForm('payment')
                form.mount(host)
                widgetsRef.current = widgets
            })
            .catch(() => {
                if (active) setNoticeKey('store.payjp.loadFailed')
            })
        return () => {
            active = false
            widgetsRef.current = null
            form?.unmount()
        }
    }, [config, clientSecret, i18n.language])

    async function guarded(action: () => Promise<void>) {
        if (busyRef.current) return
        busyRef.current = true
        setBusy(true)
        setNoticeKey(null)
        try {
            await action()
        } finally {
            busyRef.current = false
            setBusy(false)
        }
    }

    function pay() {
        const widgets = widgetsRef.current
        if (!widgets) return
        void guarded(() => actFor(openedSessionRef.current, (session) => confirmAndCheck(session, {
            confirm: () => widgets.confirmPayment({ return_url: returnUrl(window.location.origin, orderId) }),
            checkStatus,
            show,
            notice: setNoticeKey,
        }), end))
    }

    function payAgain() {
        // The same flow, handed out again; it takes another card.
        void guarded(() => actFor(openedSessionRef.current, async (session) => {
            show(await viewFrom(() => CheckoutAPI.resume(orderId)), session)
        }, end))
    }

    function recheck() {
        // One check per click: past the automatic checks, the customer decides.
        void guarded(() => actFor(openedSessionRef.current, async (session) => {
            show(await checkStatus(), session)
        }, end))
    }

    function cancelPayment() {
        if (!window.confirm(t('store.payjp.cancelConfirm'))) return
        void guarded(() => actFor(openedSessionRef.current, async (session) => {
            const next = await viewFrom(() => CheckoutAPI.cancel(orderId))
            if (!authStore.isCurrent(session)) return
            if (next.kind === 'awaiting' || next.kind === 'pay') {
                // The flow can still be paid, e.g. a confirm is under way.
                setNoticeKey('store.payjp.cancelNotDone')
                return
            }
            show(next, session)
        }, end))
    }

    if (!authStore.isLoggedIn()) {
        // A Cognito sign-in lives in memory only: a reload or the return from 3-D
        // Secure arrives here signed out. Signing in comes back to this payment. The
        // customer starts it, so a failed sign-in can never bounce back here in a loop.
        const resumable = cognitoSession !== null && validOrder
        return (
            <main style={pageStyle}>
                <p>{t(resumable ? 'store.payjp.signInToContinue' : 'store.checkout.loginRequired')}</p>
                <button type="button" onClick={() => navigate(resumable ? signInPath(orderId, returned) : '/login')}>
                    {t('actions.login')}
                </button>
            </main>
        )
    }
    if (!config || !validOrder || ended) {
        return (
            <main style={pageStyle}>
                <p role="alert">{t(ended ? 'store.payjp.sessionChanged' : 'store.payjp.unavailable')}</p>
                <Link to="/orders">{t('store.order.listTitle')}</Link>
            </main>
        )
    }

    const settled = view !== null && (isSettled(view) || view.kind === 'notFound')
    const canAct = view !== null && !settled

    return (
        <main style={pageStyle}>
            <h1 style={{ marginTop: 0 }}>{t('store.payjp.title')}</h1>
            <p style={testModeStyle}>{t('store.payjp.testModeNotice')}</p>

            {view === null && <p>{t('store.common.loading')}</p>}
            {view !== null && view.kind !== 'pay' && (
                <p role={view.kind === 'failed' || view.kind === 'unknown' ? 'alert' : 'status'}>
                    {t(VIEW_MESSAGE_KEY[view.kind])}
                </p>
            )}

            {/* PAY.JP renders the card input here, in its own frames. */}
            {view?.kind === 'pay' && <div style={formFrameStyle}><div ref={formHostRef} /></div>}

            {noticeKey && <p role="alert" style={{ color: 'crimson' }}>{t(noticeKey)}</p>}

            <div style={actionsStyle}>
                {view?.kind === 'pay' && (
                    <button type="button" onClick={pay} disabled={busy} style={primaryStyle}>
                        {busy ? t('store.payjp.paying') : t('store.payjp.pay')}
                    </button>
                )}
                {view?.kind === 'awaiting' && (
                    <button type="button" onClick={payAgain} disabled={busy} style={primaryStyle}>
                        {t('store.payjp.payAgain')}
                    </button>
                )}
                {(view?.kind === 'processing' || view?.kind === 'unknown') && (
                    <button type="button" onClick={recheck} disabled={busy} style={primaryStyle}>
                        {t('store.payjp.recheck')}
                    </button>
                )}
                {canAct && (
                    <button type="button" onClick={cancelPayment} disabled={busy} style={secondaryStyle}>
                        {t('store.payjp.cancel')}
                    </button>
                )}
                {settled && view?.kind !== 'paid' && (
                    <Link to={view?.kind === 'notFound' ? '/orders' : '/cart'}>
                        {view?.kind === 'notFound' ? t('store.order.listTitle') : t('store.checkout.backToCart')}
                    </Link>
                )}
            </div>
        </main>
    )
}

const pageStyle: React.CSSProperties = {
    padding: 'clamp(12px, 4vw, 24px)',
    maxWidth: 640,
    margin: '0 auto',
}

const testModeStyle: React.CSSProperties = {
    margin: '12px 0 16px',
    padding: 10,
    border: '1px dashed #f59e0b',
    borderRadius: 8,
    background: '#fffbeb',
    color: '#92400e',
    fontSize: 13,
}

// PAY.JP sets the height of the element it is mounted in to the height of its form, so
// that element has no padding or border of its own: they would cut the form's edges.
const formFrameStyle: React.CSSProperties = {
    minHeight: 120,
    padding: 12,
    border: '1px solid #e5e7eb',
    borderRadius: 10,
    background: '#fff',
}

const actionsStyle: React.CSSProperties = {
    display: 'flex',
    flexWrap: 'wrap',
    gap: 12,
    alignItems: 'center',
    marginTop: 16,
}

const primaryStyle: React.CSSProperties = {
    border: 'none',
    borderRadius: 6,
    padding: '10px 16px',
    background: '#2b6cb0',
    color: '#fff',
    cursor: 'pointer',
    fontWeight: 700,
}

const secondaryStyle: React.CSSProperties = {
    border: '1px solid #cbd5e1',
    borderRadius: 6,
    padding: '10px 16px',
    background: '#fff',
    color: '#334155',
    cursor: 'pointer',
}
