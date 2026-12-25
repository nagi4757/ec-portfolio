import { useCallback, useEffect, useRef, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { Link, useNavigate, useParams } from 'react-router-dom'
import { formatDateTime } from '@ec/i18n'
import { OrderAdminApi } from '@/features/orders/api'
import { PaymentAdminApi } from '@/features/payment/api'
import {
    checkOfError,
    checkOfResponse,
    closeOfResponse,
    PAYMENT_CHECK_MESSAGE_KEY,
    type PaymentCheck,
} from '@/features/payment/recheck'
import { RefundAdminApi } from '@/features/refund/api'
import { clearRefundKey, resolveRefundKey } from '@/features/refund/idempotency'
import { isApiErrorCode } from '@/lib/api'
import { ORDER_STATUS_TRANSITIONS, ORDER_STATUS_TRANSLATION_KEY } from '@/types/order'
import type { Order, OrderStatus } from '@/types/order'
import { isRefundable } from '@/types/refund'

const statusColor: Record<OrderStatus, string> = {
    LEGACY_UNPAID: '#64748b',
    // Distinct from PENDING: the payment outcome is still unknown here.
    PAYMENT_PENDING: '#0369a1',
    PENDING: '#b7791f',
    PREPARING: '#2b6cb0',
    REFUND_PENDING: '#0369a1',
    SHIPPED: '#6b46c1',
    DELIVERED: '#276749',
    CANCELLED: '#c53030',
}

export default function AdminOrderDetailPage() {
    const { t } = useTranslation()
    const { id } = useParams()
    const navigate = useNavigate()
    const [order, setOrder] = useState<Order | null>(null)
    const [loading, setLoading] = useState(true)
    const [error, setError] = useState<string | null>(null)
    const [updating, setUpdating] = useState(false)
    const [refunding, setRefunding] = useState(false)
    const [checkingPayment, setCheckingPayment] = useState(false)
    const [paymentCheck, setPaymentCheck] = useState<PaymentCheck | null>(null)
    // The state above re-renders; this stops a second click within the same render.
    const checkingPaymentRef = useRef(false)

    const loadOrder = useCallback(async () => {
        if (!id) {
            setError(t('admin.order.missingId'))
            setLoading(false)
            return
        }

        setLoading(true)
        setError(null)
        try {
            setOrder(await OrderAdminApi.get(Number(id)))
        } catch (cause) {
            setError(
                isApiErrorCode(cause, 'ORDER_NOT_FOUND')
                    ? t('admin.errors.api.orderNotFound')
                    : t('admin.order.loadFailed')
            )
        } finally {
            setLoading(false)
        }
    }, [id, t])

    useEffect(() => {
        void loadOrder()
    }, [loadOrder])

    async function changeStatus(nextStatus: OrderStatus) {
        if (!id || !order) return
        setUpdating(true)
        try {
            const updated = await OrderAdminApi.updateStatus(Number(id), nextStatus)
            setOrder(updated)
        } catch (cause) {
            if (isApiErrorCode(cause, 'INVALID_ORDER_TRANSITION')) {
                alert(t('admin.errors.api.invalidOrderTransition'))
                await loadOrder()
            } else if (isApiErrorCode(cause, 'ORDER_NOT_FOUND')) {
                alert(t('admin.errors.api.orderNotFound'))
                await loadOrder()
            } else {
                alert(t('admin.order.transition.failed'))
            }
        } finally {
            setUpdating(false)
        }
    }

    async function refundOrder() {
        if (!id || !order) return
        // REFUND_PENDING is included: that is the re-check path for a refund whose
        // outcome was never confirmed, and it continues the same attempt.
        const resuming = order.status === 'REFUND_PENDING'
        if (!resuming && !isRefundable(order.status)) return
        if (!resuming && !confirm(t('admin.order.refund.confirm'))) return

        const orderId = Number(id)
        setRefunding(true)

        try {
            // Resuming goes through reconcile, which carries no key at all. Admin
            // storage is a different origin from the storefront's, so an operator
            // never holds the key a customer started the refund with; asking storage
            // for one here would mint a fresh key and the server would refuse it as a
            // second refund on the same order. The stored attempt's own key is what
            // the server resumes with.
            //
            // A first request still carries the key, and reuses it for every retry.
            // Disabling the button is a courtesy only; the server's order lock and
            // the attempt's idempotency are what prevent a second refund.
            //
            // resolveRefundKey never throws, so the in-flight flag below is always
            // cleared. It sits inside the try regardless, so that stays true even if
            // that contract is ever weakened.
            const result = resuming
                ? await RefundAdminApi.reconcile(orderId)
                : await RefundAdminApi.refund(orderId, resolveRefundKey(orderId))

            if (result.outcome === 'PENDING_CONFIRMATION') {
                // Not a success: the money may not have moved, so the order is not
                // cancelled and the key is kept for an explicit re-check.
                setOrder(result.order)
                alert(t('admin.order.refund.pendingNotice'))
                return
            }

            clearRefundKey(orderId)
            await loadOrder()
            alert(t('admin.order.refund.success'))
        } catch (cause) {
            if (isApiErrorCode(cause, 'REFUND_FAILED')) {
                // A known refusal is terminal: a further attempt is a new refund.
                clearRefundKey(orderId)
                alert(t('admin.order.refund.failed'))
                await loadOrder()
            } else if (isApiErrorCode(cause, 'REFUND_ATTEMPT_IN_PROGRESS')) {
                // Minting a new key here would be the double refund this stops.
                alert(t('admin.order.refund.inProgress'))
            } else if (isApiErrorCode(cause, 'REFUND_NOT_ELIGIBLE')) {
                alert(t('admin.order.refund.notEligible'))
                await loadOrder()
            } else {
                // Network and unknown failures keep the key: the refund may have
                // reached the server, so a retry must be the same attempt.
                alert(t('admin.order.refund.error'))
            }
        } finally {
            setRefunding(false)
        }
    }

    /**
     * Asks the server to look the payment up now. The operator never chooses the
     * outcome: the provider's answer decides, and only the server records it.
     */
    async function checkPayment() {
        await askPayment(async (orderId) => checkOfResponse(await PaymentAdminApi.reconcile(orderId)))
    }

    /**
     * Closes a payment the customer left open, so that a drain can finish (#193).
     * The server cancels it at PAY.JP and records what PAY.JP then says: a payment
     * completed first stays paid, and the operator chooses nothing.
     */
    async function closePayment() {
        if (!confirm(t('admin.order.paymentCheck.closeConfirm'))) return
        await askPayment(async (orderId) => closeOfResponse(await PaymentAdminApi.close(orderId)))
    }

    async function askPayment(ask: (orderId: number) => Promise<PaymentCheck>) {
        if (!id || !order || checkingPaymentRef.current) return
        checkingPaymentRef.current = true
        setCheckingPayment(true)
        try {
            const check = await ask(Number(id))
            setPaymentCheck(check)
            if (check.kind === 'paid' || check.kind === 'open' || check.kind === 'closed') setOrder(check.order)
        } catch (cause) {
            const check = checkOfError(cause)
            setPaymentCheck(check)
            // A failed payment cancelled the order on the server: show what it is now.
            if (check.kind === 'failed') await loadOrder()
        } finally {
            checkingPaymentRef.current = false
            setCheckingPayment(false)
        }
    }

    if (loading) return <div style={{ padding: 24 }}>{t('admin.common.loading')}</div>
    if (error) {
        return (
            <div style={{ padding: 24 }}>
                <div style={{ color: 'crimson', marginBottom: 12 }}>{t('admin.common.error', { message: error })}</div>
                <button onClick={() => navigate('/orders')}>{t('admin.order.backToListButton')}</button>
            </div>
        )
    }
    if (!order) return <div style={{ padding: 24 }}>{t('admin.errors.api.orderNotFound')}</div>

    const nextStatuses = ORDER_STATUS_TRANSITIONS[order.status]

    return (
        <div style={{ padding: 'clamp(12px, 4vw, 24px)', maxWidth: 980, margin: '0 auto' }}>
            <Link to="/orders" style={{ display: 'inline-block', marginBottom: 12 }}>
                ← {t('admin.order.backToList')}
            </Link>

            <h1 style={{ marginTop: 0 }}>{t('admin.order.detailTitle', { id: order.id })}</h1>
            <div style={summaryBox}>
                <div>
                    <div style={label}>{t('admin.order.columns.status')}</div>
                    <span style={{ ...badgeStyle, background: statusColor[order.status] ?? '#555' }}>
                        {t(ORDER_STATUS_TRANSLATION_KEY[order.status])}
                    </span>
                </div>
                <div>
                    <div style={label}>{t('admin.order.columns.orderedAt')}</div>
                    <div>{formatDateTime(order.createdAt)}</div>
                </div>
                <div>
                    <div style={label}>{t('admin.order.columns.totalAmount')}</div>
                    <div style={{ fontWeight: 700 }}>{t('money.JPY', { amount: order.totalAmount })}</div>
                </div>
                <div>
                    <div style={label}>{t('admin.order.columns.changeStatus')}</div>
                    {nextStatuses.length > 0 ? (
                        <select
                            value=""
                            disabled={updating}
                            onChange={(e) => changeStatus(e.target.value as OrderStatus)}
                            style={{ padding: '6px 10px', borderRadius: 6, border: '1px solid #ddd', fontSize: 13 }}
                        >
                            <option value="" disabled>
                                {t('admin.order.transition.select')}
                            </option>
                            {nextStatuses.map((status) => (
                                <option key={status} value={status}>
                                    {t(ORDER_STATUS_TRANSLATION_KEY[status])}
                                </option>
                            ))}
                        </select>
                    ) : (
                        <span style={{ color: '#777', fontSize: 13 }}>
                            {t('admin.order.transition.none')}
                        </span>
                    )}
                </div>

                {order.status === 'PAYMENT_PENDING' && (
                    <div>
                        <div style={label}>{t('admin.order.paymentCheck.title')}</div>
                        <div style={{ display: 'flex', flexWrap: 'wrap', gap: 8 }}>
                            <button
                                type="button"
                                disabled={checkingPayment || updating}
                                onClick={checkPayment}
                                style={{
                                    border: '1px solid #0369a1',
                                    borderRadius: 6,
                                    padding: '8px 14px',
                                    background: checkingPayment ? '#e2e8f0' : '#fff',
                                    color: '#0369a1',
                                    cursor: checkingPayment ? 'not-allowed' : 'pointer',
                                    fontWeight: 600,
                                }}
                            >
                                {checkingPayment ? t('admin.order.paymentCheck.checking') : t('admin.order.paymentCheck.action')}
                            </button>
                            <button
                                type="button"
                                disabled={checkingPayment || updating}
                                onClick={closePayment}
                                style={{
                                    border: '1px solid #c53030',
                                    borderRadius: 6,
                                    padding: '8px 14px',
                                    background: checkingPayment ? '#e2e8f0' : '#fff',
                                    color: '#c53030',
                                    cursor: checkingPayment ? 'not-allowed' : 'pointer',
                                    fontWeight: 600,
                                }}
                            >
                                {t('admin.order.paymentCheck.closeAction')}
                            </button>
                        </div>
                    </div>
                )}

                {(isRefundable(order.status) || order.status === 'REFUND_PENDING') && (
                    <div>
                        <div style={label}>{t('admin.order.refund.action')}</div>
                        <button
                            type="button"
                            disabled={refunding || updating}
                            onClick={refundOrder}
                            style={{
                                border: 'none',
                                borderRadius: 6,
                                padding: '8px 14px',
                                background: refunding ? '#a0aec0' : '#c53030',
                                color: '#fff',
                                cursor: refunding ? 'not-allowed' : 'pointer',
                                fontWeight: 600,
                            }}
                        >
                            {refunding
                                ? t('admin.order.refund.refunding')
                                : order.status === 'REFUND_PENDING'
                                    ? t('admin.order.refund.recheck')
                                    : t('admin.order.refund.action')}
                        </button>
                    </div>
                )}
            </div>

            {paymentCheck && (
                <p
                    role={paymentCheck.kind === 'error' || paymentCheck.kind === 'failed' ? 'alert' : 'status'}
                    style={{ margin: '12px 0 0', fontSize: 14 }}
                >
                    {t(PAYMENT_CHECK_MESSAGE_KEY[paymentCheck.kind])}
                </p>
            )}

            <section style={shippingBox}>
                <h2 style={{ marginTop: 0 }}>{t('admin.shipping.title')}</h2>
                {order.shippingAddress ? (
                    <address style={{ fontStyle: 'normal', lineHeight: 1.7 }}>
                        <div>{order.shippingAddress.recipientName}</div>
                        <div>{t('address.postalCode', { postalCode: order.shippingAddress.postalCode })}</div>
                        <div>{order.shippingAddress.prefecture} {order.shippingAddress.city}</div>
                        <div>{order.shippingAddress.addressLine1}</div>
                        {order.shippingAddress.addressLine2 && <div>{order.shippingAddress.addressLine2}</div>}
                        <div>{order.shippingAddress.phoneNumber}</div>
                    </address>
                ) : (
                    <div style={{ color: '#777' }}>{t('admin.shipping.legacyUnavailable')}</div>
                )}
            </section>

            <h2 style={{ margin: '20px 0 10px' }}>{t('admin.order.items')}</h2>
            <div style={{ overflowX: 'auto' }}>
                <table style={{ ...tableStyle, minWidth: 680 }}>
                    <thead>
                        <tr style={{ background: '#f7f8fa' }}>
                            <th style={th}>{t('admin.order.columns.productId')}</th>
                            <th style={th}>{t('admin.order.columns.productName')}</th>
                            <th style={th}>{t('admin.order.columns.unitPrice')}</th>
                            <th style={th}>{t('admin.order.columns.quantity')}</th>
                            <th style={th}>{t('admin.order.columns.total')}</th>
                        </tr>
                    </thead>
                    <tbody>
                        {order.items.map((item) => (
                            <tr key={item.productId} style={{ borderBottom: '1px solid #eee' }}>
                                <td style={td}>{item.productId}</td>
                                <td style={td}>{item.name}</td>
                                <td style={td}>{t('money.JPY', { amount: item.price })}</td>
                                <td style={td}>{item.quantity}</td>
                                <td style={{ ...td, fontWeight: 600 }}>{t('money.JPY', { amount: item.lineAmount })}</td>
                            </tr>
                        ))}
                    </tbody>
                </table>
            </div>
        </div>
    )
}

const summaryBox: React.CSSProperties = {
    border: '1px solid #eee',
    borderRadius: 10,
    background: '#fff',
    padding: 16,
    display: 'grid',
    gridTemplateColumns: 'repeat(auto-fit, minmax(140px, 1fr))',
    gap: 12,
}

const shippingBox: React.CSSProperties = {
    border: '1px solid #eee',
    borderRadius: 10,
    background: '#fff',
    padding: 16,
    marginTop: 20,
}

const label: React.CSSProperties = {
    fontSize: 12,
    color: '#666',
    marginBottom: 4,
}

const badgeStyle: React.CSSProperties = {
    display: 'inline-block',
    padding: '2px 10px',
    borderRadius: 9999,
    color: '#fff',
    fontSize: 12,
    fontWeight: 600,
}

const tableStyle: React.CSSProperties = {
    width: '100%',
    borderCollapse: 'collapse',
    background: '#fff',
    border: '1px solid #eee',
    borderRadius: 8,
    overflow: 'hidden',
}

const th: React.CSSProperties = {
    padding: '10px 14px',
    textAlign: 'left',
    fontSize: 13,
    fontWeight: 600,
    color: '#555',
    borderBottom: '1px solid #eee',
}

const td: React.CSSProperties = {
    padding: '12px 14px',
    fontSize: 14,
}
