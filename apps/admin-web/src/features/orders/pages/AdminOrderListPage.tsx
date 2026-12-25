import { useCallback, useEffect, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { Link } from 'react-router-dom'
import { formatDateTime } from '@ec/i18n'
import { badge, listPage, listSummary, rowLink } from '@/components/adminStyles'
import { OrderAdminApi } from '@/features/orders/api'
import { isApiErrorCode } from '@/lib/api'
import { pageTitle, useTitle } from '@/lib/pageTitle'
import { ORDER_STATUS_TRANSITIONS, ORDER_STATUS_TRANSLATION_KEY } from '@/types/order'
import type { OrderListResponse, OrderStatus } from '@/types/order'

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

export default function AdminOrderListPage() {
    const { t } = useTranslation()
    useTitle(pageTitle(t('admin.order.listTitle')))
    const [data, setData] = useState<OrderListResponse | null>(null)
    const [page, setPage] = useState(1)
    const [loading, setLoading] = useState(true)
    const [error, setError] = useState<string | null>(null)
    const [updatingId, setUpdatingId] = useState<number | null>(null)

    const load = useCallback(() => {
        setLoading(true)
        setError(null)
        OrderAdminApi.list(page, 20)
            .then(setData)
            .catch(() => setError(t('admin.order.loadFailed')))
            .finally(() => setLoading(false))
    }, [page, t])

    useEffect(() => {
        load()
    }, [load])

    async function changeStatus(id: number, status: OrderStatus) {
        setUpdatingId(id)
        try {
            const updated = await OrderAdminApi.updateStatus(id, status)
            setData((prev) => {
                if (!prev) return prev
                return {
                    ...prev,
                    items: prev.items.map((o) =>
                        o.id === id ? { ...o, status: updated.status } : o
                    ),
                }
            })
        } catch (cause) {
            if (isApiErrorCode(cause, 'INVALID_ORDER_TRANSITION')) {
                alert(t('admin.errors.api.invalidOrderTransition'))
                load()
            } else if (isApiErrorCode(cause, 'ORDER_NOT_FOUND')) {
                alert(t('admin.errors.api.orderNotFound'))
                load()
            } else {
                alert(t('admin.order.transition.failed'))
            }
        } finally {
            setUpdatingId(null)
        }
    }

    if (loading) return <div style={{ padding: 24 }}>{t('admin.common.loading')}</div>
    if (error)   return <div style={{ padding: 24, color: 'crimson' }}>{t('admin.common.error', { message: error })}</div>

    const orders = data?.items ?? []

    return (
        <div style={listPage}>
            <h1 style={{ marginTop: 0 }}>{t('admin.order.listTitle')}</h1>
            <div style={listSummary}>
                {t('admin.common.summary', { total: data?.total ?? 0, page: data?.page ?? 1 })}
            </div>

            {orders.length === 0 ? (
                <div>{t('admin.order.empty')}</div>
            ) : (
                <div className="admin-table-scroll">
                    <table className="admin-table admin-list admin-orders">
                        <thead>
                            <tr>
                                <th>{t('admin.order.columns.number')}</th>
                                <th>{t('admin.order.columns.userId')}</th>
                                <th>{t('admin.order.columns.status')}</th>
                                <th>{t('admin.order.columns.total')}</th>
                                <th>{t('admin.order.columns.orderedAt')}</th>
                                <th>{t('admin.order.columns.changeStatus')}</th>
                            </tr>
                        </thead>
                        <tbody>
                            {orders.map((order) => {
                                const nextStatuses = ORDER_STATUS_TRANSITIONS[order.status]
                                return (
                                    <tr key={order.id}>
                                        <td className="cell-id">
                                            <Link to={`/orders/${order.id}`} style={rowLink}>
                                                #{order.id}
                                            </Link>
                                        </td>
                                        <td className="cell-user" data-label={t('admin.order.columns.userId')}>{order.userId}</td>
                                        <td className="cell-status">
                                            <span style={badge(statusColor[order.status] ?? '#555')}>
                                                {t(ORDER_STATUS_TRANSLATION_KEY[order.status])}
                                            </span>
                                        </td>
                                        <td className="cell-price is-strong" data-label={t('admin.order.columns.total')}>
                                            {t('money.JPY', { amount: order.totalAmount })}
                                        </td>
                                        <td className="cell-time" data-label={t('admin.order.columns.orderedAt')}>{formatDateTime(order.createdAt)}</td>
                                        <td className="cell-actions" data-label={t('admin.order.columns.changeStatus')}>
                                            {nextStatuses.length > 0 ? (
                                                <select
                                                    value=""
                                                    disabled={updatingId === order.id}
                                                    onChange={(e) => changeStatus(order.id, e.target.value as OrderStatus)}
                                                    className="admin-status-select"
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
                                        </td>
                                    </tr>
                                )
                            })}
                        </tbody>
                    </table>
                </div>
            )}

            <div style={{ display: 'flex', gap: 8, marginTop: 20 }}>
                <button onClick={() => setPage((p) => Math.max(1, p - 1))} disabled={(data?.page ?? 1) <= 1}>
                    {t('admin.common.previous')}
                </button>
                <span style={{ alignSelf: 'center', fontSize: 14 }}>
                    {data?.page ?? 1} / {Math.max(1, data?.totalPages ?? 1)}
                </span>
                <button
                    onClick={() => setPage((p) => p + 1)}
                    disabled={(data?.totalPages ?? 0) === 0 || (data?.page ?? 1) >= (data?.totalPages ?? 1)}
                >
                    {t('admin.common.next')}
                </button>
            </div>
        </div>
    )
}
