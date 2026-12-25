import { useCallback, useEffect, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { Link, useNavigate } from 'react-router-dom'
import { DANGER_COLOR, LINK_COLOR, badge, listHeading, listPage, listSummary, solidButton } from '@/components/adminStyles'
import { ProductApi } from '@/features/products/api'
import ProductImage from '@/features/products/components/ProductImage'
import type { Product } from '@/types/product'
import { ApiError } from '@/lib/api'
import { pageTitle, useTitle } from '@/lib/pageTitle'

type StatusAction = {
    productId: number
    kind: 'deactivate' | 'reactivate'
}

export default function AdminProductListPage() {
    const { t } = useTranslation()
    useTitle(pageTitle(t('admin.product.title')))
    const [items, setItems] = useState<Product[]>([])
    const [loading, setLoading] = useState(true)
    const [loadError, setLoadError] = useState<string | null>(null)
    const [actionError, setActionError] = useState<string | null>(null)
    const [statusAction, setStatusAction] = useState<StatusAction | null>(null)
    const navigate = useNavigate()

    const load = useCallback(async () => {
        setLoading(true)
        setLoadError(null)
        try {
            const data = await ProductApi.list()
            setItems(data)
        } catch (cause) {
            setLoadError(cause instanceof ApiError && cause.status === 403
                ? 'admin.feedback.forbidden' : 'admin.feedback.loadFailed')
        } finally {
            setLoading(false)
        }
    }, [])

    useEffect(() => {
        void load()
    }, [load])

    async function onStatusChange(product: Product) {
        if (statusAction) return
        const kind = product.active ? 'deactivate' : 'reactivate'
        if (kind === 'deactivate' && !window.confirm(t('admin.product.deactivateConfirm'))) return

        setStatusAction({ productId: product.id, kind })
        setActionError(null)
        try {
            if (kind === 'deactivate') {
                await ProductApi.remove(product.id)
            } else {
                await ProductApi.update(product.id, { active: true })
            }
            await load()
        } catch (cause) {
            setActionError(cause instanceof ApiError && cause.status === 403
                ? 'admin.feedback.forbidden' : 'admin.feedback.updateFailed')
        } finally {
            setStatusAction(null)
        }
    }

    return (
        <div style={listPage}>
            <div style={listHeading}>
                <h1>{t('admin.product.title')}</h1>
                <button onClick={() => navigate('/products/new')} style={solidButton(LINK_COLOR)}>+ {t('admin.product.new')}</button>
            </div>
            {!loading && !loadError && (
                <div style={listSummary}>{t('admin.common.count', { total: items.length })}</div>
            )}

            {actionError && <p role="alert" style={{ color: '#e53e3e' }}>{t(actionError)}</p>}

            {loading ? (
                <div>{t('admin.common.loading')}</div>
            ) : loadError ? (
                <div role="alert">
                    <p>{t(loadError)}</p>
                    <button type="button" onClick={() => void load()}>{t('admin.feedback.retry')}</button>
                </div>
            ) : (
                <div className="admin-table-scroll">
                    <table className="admin-table admin-list admin-products">
                        <thead>
                        <tr>
                            <th>ID</th>
                            <th>{t('admin.product.image')}</th>
                            <th>{t('admin.product.name')}</th>
                            <th>{t('admin.product.price')}</th>
                            <th>{t('admin.product.stockQuantity')}</th>
                            <th>{t('admin.product.status')}</th>
                            <th>{t('admin.product.description')}</th>
                            <th>{t('admin.common.actions')}</th>
                        </tr>
                        </thead>
                        <tbody>
                        {items.map(p => (
                            <tr key={p.id}>
                                <td className="cell-id" data-label="ID">{p.id}</td>
                                <td className="cell-image"><ProductImage src={p.imageUrl} size="small" /></td>
                                <td className="cell-name">{p.name}</td>
                                <td className="cell-price is-strong is-one-line">{t('money.JPY', { amount: p.price })}</td>
                                <td className="cell-stock is-one-line" data-label={t('admin.product.stockQuantity')}>
                                    {p.stockQuantity === 0
                                        ? <span style={badge(DANGER_COLOR)}>{t('admin.product.outOfStock')}</span>
                                        : `${p.stockQuantity} (${t('admin.product.inStock')})`}
                                </td>
                                <td className="cell-status is-one-line">
                                    <span style={badge(p.active ? '#276749' : '#64748b')}>
                                        {t(p.active ? 'admin.product.active' : 'admin.product.inactive')}
                                    </span>
                                </td>
                                <td className="cell-description">{p.description && <div className="admin-two-lines">{p.description}</div>}</td>
                                <td className="cell-actions">
                                    <div className="admin-row-actions">
                                        <Link to={`/products/${p.id}/edit`} className="admin-row-button">{t('admin.common.edit')}</Link>
                                        <button
                                            type="button"
                                            disabled={statusAction !== null}
                                            onClick={() => onStatusChange(p)}
                                            className={p.active ? 'admin-row-button is-danger' : 'admin-row-button'}
                                        >
                                            {statusAction?.productId === p.id
                                                ? t(statusAction.kind === 'deactivate'
                                                    ? 'admin.product.deactivating'
                                                    : 'admin.product.reactivating')
                                                : t(p.active
                                                    ? 'admin.product.deactivate'
                                                    : 'admin.product.reactivate')}
                                        </button>
                                    </div>
                                </td>
                            </tr>
                        ))}
                        {items.length === 0 && (
                            <tr><td colSpan={8}>{t('admin.common.noData')}</td></tr>
                        )}
                        </tbody>
                    </table>
                </div>
            )}
        </div>
    )
}
