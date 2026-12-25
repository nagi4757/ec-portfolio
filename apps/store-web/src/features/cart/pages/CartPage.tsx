import { useCallback, useEffect, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { Link, useNavigate } from 'react-router-dom'
import { CartAPI } from '@/features/cart/api'
import { authStore } from '@/lib/authStore'
import { cartStore } from '@/lib/cartStore'
import { isApiErrorCode } from '@/lib/api'
import { pageTitle, useTitle } from '@/lib/pageTitle'
import type { CartResponse } from '@/types/cart'

type ActionError = {
    messageKey?: string
    fallback?: string
}

function toActionError(error: unknown, fallbackKey: string): ActionError {
    if (isApiErrorCode(error, 'PRODUCT_NOT_AVAILABLE')) {
        return { messageKey: 'store.errors.api.productNotAvailable' }
    }
    if (isApiErrorCode(error, 'INSUFFICIENT_STOCK')) {
        return { messageKey: 'store.stock.insufficient' }
    }
    if (isApiErrorCode(error, 'CART_UNAVAILABLE')) {
        return { messageKey: 'store.errors.api.cartUnavailable' }
    }
    return error instanceof Error ? { fallback: error.message } : { messageKey: fallbackKey }
}

export default function CartPage() {
    const { t } = useTranslation()
    useTitle(pageTitle(t('store.cart.title')))
    const navigate = useNavigate()
    const [cart, setCart] = useState<CartResponse | null>(null)
    const [loading, setLoading] = useState(true)
    const [error, setError] = useState<ActionError | null>(null)
    const [actionError, setActionError] = useState<ActionError | null>(null)

    const applyCart = useCallback((data: CartResponse) => {
        setCart(data)
        cartStore.setTotalQuantity(data.totalQuantity)
    }, [])

    const loadCart = useCallback(async () => {
        setLoading(true)
        setError(null)
        setActionError(null)
        try {
            const data = await CartAPI.get()
            applyCart(data)
        } catch (e) {
            setError(toActionError(e, 'store.checkout.loadFailed'))
        } finally {
            setLoading(false)
        }
    }, [applyCart])

    useEffect(() => {
        if (!authStore.isLoggedIn()) {
            cartStore.setTotalQuantity(0)
            setLoading(false)
            return
        }
        void loadCart()
    }, [loadCart])

    async function changeQty(productId: number, quantity: number) {
        const stockQuantity = cart?.items.find((item) => item.productId === productId)?.stockQuantity
        if (stockQuantity !== undefined && quantity > stockQuantity) {
            setActionError({ messageKey: 'store.stock.insufficient' })
            return
        }

        setActionError(null)
        try {
            const data = await CartAPI.updateItem(productId, quantity)
            applyCart(data)
        } catch (e) {
            setActionError(toActionError(e, 'store.cart.updateFailed'))
        }
    }

    async function removeItem(productId: number) {
        setActionError(null)
        try {
            const data = await CartAPI.removeItem(productId)
            applyCart(data)
        } catch (e) {
            setActionError(toActionError(e, 'store.cart.removeFailed'))
        }
    }

    async function clearCart() {
        setActionError(null)
        try {
            const data = await CartAPI.clear()
            applyCart(data)
        } catch (e) {
            setActionError(toActionError(e, 'store.cart.clearFailed'))
        }
    }

    if (!authStore.isLoggedIn()) {
        return (
            <div style={{ padding: 24 }}>
                <h1>{t('store.cart.title')}</h1>
                <p>{t('store.cart.loginRequired')}</p>
                <button onClick={() => navigate('/login')}>{t('store.common.goToLogin')}</button>
            </div>
        )
    }

    if (loading) return <div style={{ padding: 24 }}>{t('store.common.loading')}</div>
    if (error) {
        return (
            <div style={{ padding: 24, color: 'crimson' }}>
                {t('store.common.error', { message: error.messageKey ? t(error.messageKey) : error.fallback })}
            </div>
        )
    }

    const items = cart?.items ?? []
    const hasUnavailableItems = items.some((item) => !item.available)

    return (
        <div style={{ padding: 'clamp(12px, 4vw, 24px)', maxWidth: 980, margin: '0 auto' }}>
            <h1 style={{ marginTop: 0 }}>{t('store.cart.title')}</h1>
            <Link to="/" style={{ display: 'inline-block', marginBottom: 12 }}>← {t('store.common.continueShopping')}</Link>

            {actionError && (
                <div role="alert" style={{ marginBottom: 12, color: 'crimson' }}>
                    {actionError.messageKey ? t(actionError.messageKey) : actionError.fallback}
                </div>
            )}

            {items.length === 0 ? (
                <div>{t('store.checkout.emptyCart')}</div>
            ) : (
                <>
                    <div style={{ display: 'flex', flexDirection: 'column', gap: 12 }}>
                        {items.map((item) => (
                            <div key={item.productId} style={row}>
                                <div style={{ flex: 1 }}>
                                    <div style={{ fontWeight: 600 }}>{item.name}</div>
                                    <div style={{ color: '#555', fontSize: 14 }}>{t('money.JPY', { amount: item.price })}</div>
                                    {!item.available ? (
                                        <>
                                            <div style={{ color: 'crimson', fontSize: 13, fontWeight: 600 }}>
                                                {t('store.cart.notAvailable')}
                                            </div>
                                            <div style={{ color: 'crimson', fontSize: 13 }}>
                                                {t('store.cart.removeUnavailableItem')}
                                            </div>
                                        </>
                                    ) : (
                                        <div style={{ color: item.stockQuantity === 0 ? 'crimson' : '#2f855a', fontSize: 13 }}>
                                            {item.stockQuantity === 0
                                                ? t('store.stock.outOfStock')
                                                : t('store.stock.remaining', { count: item.stockQuantity })}
                                        </div>
                                    )}
                                </div>

                                <div style={{ display: 'flex', alignItems: 'center', gap: 8 }}>
                                    <button
                                        onClick={() => changeQty(item.productId, item.quantity - 1)}
                                        disabled={!item.available}
                                    >-</button>
                                    <span>{item.quantity}</span>
                                    <button
                                        onClick={() => changeQty(item.productId, item.quantity + 1)}
                                        disabled={!item.available
                                            || item.quantity >= item.stockQuantity}
                                    >+</button>
                                </div>

                                <div style={lineAmount}>
                                    {t('money.JPY', { amount: item.lineAmount })}
                                </div>

                                <button onClick={() => removeItem(item.productId)}>{t('store.cart.remove')}</button>
                            </div>
                        ))}
                    </div>

                    <div style={{ marginTop: 20, borderTop: '1px solid #eee', paddingTop: 14 }}>
                        <div>{t('store.cart.totalQuantity', { count: cart?.totalQuantity ?? 0 })}</div>
                        <div style={{ fontSize: 20, fontWeight: 700 }}>
                            {t('store.cart.totalAmount', { amount: t('money.JPY', { amount: cart?.totalAmount ?? 0 }) })}
                        </div>
                        <div style={{ marginTop: 10, display: 'flex', gap: 8, flexWrap: 'wrap' }}>
                            <button onClick={clearCart}>{t('store.cart.clear')}</button>
                            <button
                                onClick={() => navigate('/checkout')}
                                disabled={hasUnavailableItems}
                                style={{ background: '#2b6cb0', color: '#fff', border: 'none', borderRadius: 6, padding: '6px 16px', cursor: hasUnavailableItems ? 'not-allowed' : 'pointer', fontWeight: 600 }}
                            >
                                {t('store.checkout.proceed')}
                            </button>
                        </div>
                    </div>
                </>
            )}
        </div>
    )
}

const row: React.CSSProperties = {
    border: '1px solid #eee',
    borderRadius: 8,
    padding: 12,
    display: 'flex',
    alignItems: 'center',
    flexWrap: 'wrap',
    gap: 12,
    background: '#fff',
}

const lineAmount: React.CSSProperties = {
    marginLeft: 'auto',
    minWidth: 120,
    textAlign: 'right',
    fontWeight: 600,
}
