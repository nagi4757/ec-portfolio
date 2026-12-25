import { useEffect, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { useParams, Link } from 'react-router-dom';
import { ProductAPI } from '@/features/products/api';
import { CartAPI } from '@/features/cart/api';
import { authStore } from '@/lib/authStore';
import { cartStore } from '@/lib/cartStore';
import { isApiErrorCode } from '@/lib/api';
import { pageTitle, useTitle } from '@/lib/pageTitle';
import type { ProductResponse } from '@/types/product';

type AddFeedback = {
    kind: 'success' | 'error';
    messageKey?: string;
    fallback?: string;
};

export default function ProductDetailPage() {
    const { t } = useTranslation();
    const { id } = useParams();
    const [data, setData] = useState<ProductResponse | null>(null);
    const [err, setErr] = useState<Error | null>(null);
    const [loading, setLoading] = useState(true);
    const [adding, setAdding] = useState(false);
    const [feedback, setFeedback] = useState<AddFeedback | null>(null);
    // `data` still holds the product before this one while the next loads, and after that fails.
    useTitle(pageTitle(loading || err ? undefined : data?.name));

    useEffect(() => {
        if (!id) return;
        setLoading(true);
        setErr(null);
        ProductAPI.get(Number(id))
            .then(setData)
            .catch((e: unknown) => setErr(e instanceof Error ? e : new Error()))
            .finally(() => setLoading(false));
    }, [id]);

    if (loading) return <div style={{ padding: 24 }}>{t('store.common.loading')}</div>;
    if (err) return (
        <div role="alert" style={{ padding: 24, color: 'crimson' }}>
            {isApiErrorCode(err, 'PRODUCT_NOT_FOUND')
                ? t('store.errors.api.productNotFound')
                : t('store.common.error', { message: err.message || t('store.products.loadFailed') })}
        </div>
    );
    if (!data) return <div style={{ padding: 24 }}>{t('store.errors.api.productNotFound')}</div>;

    async function addToCart() {
        if (!data) return;
        if (!authStore.isLoggedIn()) {
            setFeedback({ kind: 'error', messageKey: 'store.cart.loginRequired' });
            return;
        }
        setAdding(true);
        setFeedback(null);
        try {
            const updated = await CartAPI.addItem(data.id, 1);
            cartStore.setTotalQuantity(updated.totalQuantity);
            setFeedback({ kind: 'success', messageKey: 'store.cart.added' });
        } catch (e) {
            setFeedback(isApiErrorCode(e, 'PRODUCT_NOT_AVAILABLE')
                ? { kind: 'error', messageKey: 'store.product.notAvailable' }
                : isApiErrorCode(e, 'INSUFFICIENT_STOCK')
                ? { kind: 'error', messageKey: 'store.stock.insufficient' }
                : isApiErrorCode(e, 'CART_UNAVAILABLE')
                ? { kind: 'error', messageKey: 'store.errors.api.cartUnavailable' }
                : {
                    kind: 'error',
                    fallback: e instanceof Error ? e.message : t('store.cart.addFailed'),
                });
        } finally {
            setAdding(false);
        }
    }

    return (
        <div style={{ padding: 'clamp(12px, 4vw, 24px)', maxWidth: 960, margin: '0 auto' }}>
            <Link to="/" style={{ display: 'inline-block', marginBottom: 16 }}>← {t('store.products.backToList')}</Link>
            <div style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fit, minmax(280px, 1fr))', gap: 20 }}>
                <div style={{ border: '1px solid #eee', borderRadius: 12, overflow: 'hidden', background: '#fff' }}>
                    {data.imageUrl ? (
                        <img src={data.imageUrl} alt={data.name} style={{ width: '100%', objectFit: 'cover' }} />
                    ) : (
                        <div style={{ height: 320, display: 'flex', alignItems: 'center', justifyContent: 'center', color: '#888' }}>{t('store.common.noImage')}</div>
                    )}
                </div>
                <div>
                    <h1 style={{ marginTop: 0 }}>{data.name}</h1>
                    <div style={{ fontSize: 20, fontWeight: 700, margin: '8px 0 16px' }}>
                        {t('money.JPY', { amount: data.price })}
                    </div>
                    <div style={{ marginBottom: 12, color: data.stockQuantity === 0 ? 'crimson' : '#2f855a' }}>
                        {data.stockQuantity === 0
                            ? t('store.stock.outOfStock')
                            : t('store.stock.remaining', { count: data.stockQuantity })}
                    </div>
                    <p style={{ lineHeight: 1.6, color: '#333' }}>{data.description ?? t('store.products.noDescription')}</p>
                    <div style={{ marginTop: 16, display: 'flex', gap: 8, flexWrap: 'wrap' }}>
                        <button onClick={addToCart} disabled={adding || data.stockQuantity === 0}>
                            {adding ? t('store.cart.adding') : t('store.cart.add')}
                        </button>
                        <Link to="/cart">{t('store.products.goToCart')}</Link>
                    </div>
                    {feedback && (
                        <div style={{ marginTop: 10, fontSize: 14, color: feedback.kind === 'success' ? '#2b6cb0' : 'crimson' }}>
                            {feedback.messageKey ? t(feedback.messageKey) : feedback.fallback}
                        </div>
                    )}
                </div>
            </div>
        </div>
    );
}
