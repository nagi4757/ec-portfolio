import { useCallback, useEffect, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { Link, useNavigate } from 'react-router-dom'
import { LINK_COLOR, listHeading, listPage, listSummary, solidButton } from '@/components/adminStyles'
import { CategoryApi } from '@/features/categories/api'
import type { Category } from '@/types/category'
import { ApiError } from '@/lib/api'
import { pageTitle, useTitle } from '@/lib/pageTitle'

export default function AdminCategoryListPage() {
    const { t } = useTranslation()
    useTitle(pageTitle(t('admin.category.title')))
    const [items, setItems] = useState<Category[]>([])
    const [loading, setLoading] = useState(true)
    const [loadError, setLoadError] = useState<string | null>(null)
    const [actionError, setActionError] = useState<string | null>(null)
    const [deletingId, setDeletingId] = useState<number | null>(null)
    const navigate = useNavigate()

    const load = useCallback(async () => {
        setLoading(true)
        setLoadError(null)
        try {
            const data = await CategoryApi.list()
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

    async function onDelete(id: number) {
        if (deletingId !== null) return
        if (!confirm(t('admin.category.deleteConfirm', { id }))) return
        setDeletingId(id)
        setActionError(null)
        try {
            await CategoryApi.remove(id)
            await load()
        } catch (cause) {
            setActionError(cause instanceof ApiError && cause.status === 403
                ? 'admin.feedback.forbidden' : 'admin.feedback.deleteFailed')
        } finally {
            setDeletingId(null)
        }
    }

    return (
        <div style={listPage}>
            <div style={listHeading}>
                <h1>{t('admin.category.title')}</h1>
                <button onClick={() => navigate('/categories/new')} style={solidButton(LINK_COLOR)}>+ {t('admin.category.new')}</button>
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
                    <table className="admin-table admin-list admin-categories">
                        <thead>
                            <tr>
                                <th>ID</th>
                                <th>{t('admin.category.name')}</th>
                                <th>{t('admin.category.description')}</th>
                                <th>{t('admin.common.actions')}</th>
                            </tr>
                        </thead>
                        <tbody>
                            {items.map((c) => (
                                <tr key={c.id}>
                                    <td className="cell-id" data-label="ID">{c.id}</td>
                                    <td className="cell-name is-strong">{c.name}</td>
                                    <td className="cell-description">{c.description && <div className="admin-two-lines">{c.description}</div>}</td>
                                    <td className="cell-actions">
                                        <div className="admin-row-actions">
                                            <Link to={`/categories/${c.id}/edit`} className="admin-row-button">{t('admin.common.edit')}</Link>
                                            <button
                                                disabled={deletingId !== null}
                                                onClick={() => onDelete(c.id)}
                                                className="admin-row-button is-danger"
                                            >
                                                {t('admin.common.delete')}
                                            </button>
                                        </div>
                                    </td>
                                </tr>
                            ))}
                            {items.length === 0 && (
                                <tr><td colSpan={4}>{t('admin.common.noData')}</td></tr>
                            )}
                        </tbody>
                    </table>
                </div>
            )}
        </div>
    )
}
