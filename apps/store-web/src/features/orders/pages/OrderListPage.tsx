import { useEffect, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { Link, useNavigate } from 'react-router-dom'
import { formatDateTime } from '@ec/i18n'
import { OrderAPI } from '@/features/orders/api'
import { authStore } from '@/lib/authStore'
import { pageTitle, useTitle } from '@/lib/pageTitle'
import { ORDER_STATUS_TRANSLATION_KEY } from '@/types/order'
import type { OrderStatus, OrderSummary } from '@/types/order'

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

export default function OrderListPage() {
    const { t } = useTranslation()
    useTitle(pageTitle(t('store.order.listTitle')))
    const navigate = useNavigate()
    const isLoggedIn = authStore.isLoggedIn()
    const [orders, setOrders] = useState<OrderSummary[]>([])
    const [loading, setLoading] = useState(isLoggedIn)
    const [error, setError] = useState<string | null>(null)

    useEffect(() => {
        if (!isLoggedIn) return
        OrderAPI.list()
            .then(setOrders)
            .catch((e) => setError(e.message))
            .finally(() => setLoading(false))
    }, [isLoggedIn])

    if (!isLoggedIn) {
        return (
            <div style={{ padding: 24 }}>
                <h1>{t('store.order.listTitle')}</h1>
                <p>{t('store.common.loginRequired')}</p>
                <button onClick={() => navigate('/login')}>{t('store.common.goToLogin')}</button>
            </div>
        )
    }

    if (loading) return <div style={{ padding: 24 }}>{t('store.common.loading')}</div>
    if (error)   return <div style={{ padding: 24, color: 'crimson' }}>{t('store.common.error', { message: error })}</div>

    return (
        <div style={{ padding: 'clamp(12px, 4vw, 24px)', maxWidth: 800, margin: '0 auto' }}>
            <h1 style={{ marginTop: 0 }}>{t('store.order.listTitle')}</h1>
            <Link to="/" style={{ display: 'inline-block', marginBottom: 16 }}>← {t('store.common.continueShopping')}</Link>

            {orders.length === 0 ? (
                <div>{t('store.order.empty')}</div>
            ) : (
                <div style={{ display: 'flex', flexDirection: 'column', gap: 12 }}>
                    {orders.map((order) => (
                        <Link
                            key={order.id}
                            to={`/orders/${order.id}`}
                            style={{ textDecoration: 'none', color: 'inherit' }}
                        >
                            <div style={cardStyle}>
                                <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', gap: 8, flexWrap: 'wrap' }}>
                                    <span style={{ fontWeight: 600 }}>{t('store.order.number', { id: order.id })}</span>
                                    <span style={{
                                        ...badgeStyle,
                                        background: statusColor[order.status] ?? '#555',
                                    }}>
                                        {t(ORDER_STATUS_TRANSLATION_KEY[order.status])}
                                    </span>
                                </div>
                                <div style={{ marginTop: 8, display: 'flex', justifyContent: 'space-between', fontSize: 14, color: '#555', gap: 8, flexWrap: 'wrap' }}>
                                    <span>{formatDateTime(order.createdAt)}</span>
                                    <span style={{ fontWeight: 700, color: '#111' }}>
                                        {t('money.JPY', { amount: order.totalAmount })}
                                    </span>
                                </div>
                            </div>
                        </Link>
                    ))}
                </div>
            )}
        </div>
    )
}

const cardStyle: React.CSSProperties = {
    border: '1px solid #eee',
    borderRadius: 10,
    padding: 16,
    background: '#fff',
    cursor: 'pointer',
    transition: 'box-shadow 0.15s',
}

const badgeStyle: React.CSSProperties = {
    display: 'inline-block',
    padding: '3px 10px',
    borderRadius: 9999,
    color: '#fff',
    fontSize: 12,
    fontWeight: 600,
}
